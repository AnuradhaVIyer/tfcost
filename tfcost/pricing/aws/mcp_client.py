"""AWS Pricing MCP client — stdio subprocess transport (FastMCP/JSON-RPC 2.0)."""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from rich.console import Console

from tfcost.db.cache import cache_get, cache_get_stale, cache_set

console = Console(stderr=True)

# EC2 filters that must be included for unambiguous OnDemand pricing
_EC2_BASE_FILTERS = [
    {"Field": "preInstalledSw",  "Type": "EQUALS", "Value": "NA"},
    {"Field": "capacitystatus",  "Type": "EQUALS", "Value": "Used"},
]


def _mcp_command(region: str) -> tuple[list[str], dict[str, str]]:
    """Return (cmd, env) — reads .mcp.json if present, else uses default uvx command."""
    mcp_json = Path.cwd() / ".mcp.json"
    if mcp_json.exists():
        try:
            cfg    = json.loads(mcp_json.read_text())
            server = cfg.get("mcpServers", {}).get("awslabs.aws-pricing-mcp-server", {})
            if server:
                cmd = [server["command"]] + server.get("args", [])
                env = {**os.environ, **server.get("env", {}), "AWS_REGION": region}
                return cmd, env
        except Exception:
            pass

    import sys as _sys
    python = _sys.executable
    cmd = [python, "-m", "awslabs.aws_pricing_mcp_server.server"]
    env = {**os.environ, "FASTMCP_LOG_LEVEL": "ERROR", "AWS_REGION": region}
    return cmd, env


def _call_tool(tool_name: str, arguments: dict[str, Any], region: str) -> dict[str, Any]:
    """
    Spawn MCP server subprocess, send one tool call, parse response.
    Raises RuntimeError on failure so caller can fall back to cache.
    """
    cmd, env = _mcp_command(region)

    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                    "clientInfo": {"name": "tfcost", "version": "0.1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": tool_name, "arguments": arguments}},
    ]
    stdin = "\n".join(json.dumps(m) for m in messages) + "\n"

    # Add shutdown after tool call so server flushes and exits
    shutdown_msg = {"jsonrpc": "2.0", "id": 3, "method": "shutdown", "params": {}}
    stdin += json.dumps(shutdown_msg) + "\n"

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=env)
    try:
        stdout, _ = proc.communicate(input=stdin, timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, _ = proc.communicate()

    # Scan all stdout lines for id=2 response
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue

        if msg.get("id") != 2:
            continue

        if "error" in msg:
            raise RuntimeError(f"MCP error: {msg['error']}")

        content = msg.get("result", {}).get("content", [])
        for block in content:
            if block.get("type") != "text":
                continue
            text = block["text"]
            if "Unable to locate credentials" in text or "Failed to retrieve" in text:
                raise RuntimeError(f"AWS credentials error: {text[:120]}")
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return {"raw": text}

    # Check notification messages for credential errors
    for line in stdout.splitlines():
        try:
            msg = json.loads(line)
            if msg.get("method") == "notifications/message":
                data = msg.get("params", {}).get("data", "")
                if "credentials" in data.lower() or "Failed" in data:
                    raise RuntimeError(f"MCP notification error: {data[:120]}")
        except (json.JSONDecodeError, RuntimeError):
            raise
        except Exception:
            pass

    raise RuntimeError("No tool response found in MCP output")


def _extract_hourly_price(raw: dict[str, Any]) -> float | None:
    """
    Parse hourly OnDemand price from MCP get_pricing response.
    Response structure: {status, data: [{product, terms, ...}], ...}
    """
    # MCP wraps results in "data" list
    items = raw.get("data") or raw.get("priceList") or []
    if isinstance(items, dict):
        items = [items]

    for item in items:
        if isinstance(item, str):
            try:
                item = json.loads(item)
            except Exception:
                continue
        terms = item.get("terms", {})
        on_demand = terms.get("OnDemand", {})
        for offer in on_demand.values():
            dims = offer.get("priceDimensions", {})
            for dim in dims.values():
                usd = dim.get("pricePerUnit", {}).get("USD", "0")
                try:
                    price = float(usd)
                    if price > 0:
                        return price
                except (ValueError, TypeError):
                    continue

    # Fallback: raw text
    raw_text = raw.get("raw", "")
    if raw_text:
        match = re.search(r'\$([0-9]+\.[0-9]+)\s*per\s*(?:hour|Hrs?)', raw_text, re.IGNORECASE)
        if match:
            return float(match.group(1))

    return None


# ── Main public interface ──────────────────────────────────────────────────

def query_aws_pricing(
    service: str,
    filters: dict[str, Any],
    region: str = "us-east-1",
) -> dict[str, Any]:
    """
    Fetch AWS pricing via MCP stdio server with SQLite cache.
    Never raises — returns {} as last resort so fallback rates are used.
    Stores and returns already-extracted {pricePerUnit: x} to keep
    pricers simple — they just do raw.get("pricePerUnit", "0").
    """
    cached = cache_get("aws", service, region, filters)
    if cached is not None:
        return cached

    mcp_filters = [
        {"Field": k, "Type": "EQUALS", "Value": str(v)}
        for k, v in filters.items()
        if k not in ("productFamily",)
    ]

    if service == "AmazonEC2" and "instanceType" in filters:
        existing_fields = {f["Field"] for f in mcp_filters}
        for f in _EC2_BASE_FILTERS:
            if f["Field"] not in existing_fields:
                mcp_filters.append(f)

    arguments = {
        "service_code": service,
        "region":       region,
        "filters":      mcp_filters,
        "output_options": {"pricing_terms": ["OnDemand"]},
        "max_results":  5,
    }

    try:
        raw    = _call_tool("get_pricing", arguments, region)
        price  = _extract_hourly_price(raw)
        result = {"pricePerUnit": str(price)} if price is not None else {}
        cache_set("aws", service, region, filters, result)
        return result
    except Exception as e:
        console.print(f"[yellow]⚠ AWS Pricing MCP unavailable ({e}). Using cached data.[/yellow]")

    stale = cache_get_stale("aws", service, region, filters)
    if stale:
        return stale

    console.print(f"[red]✗ No pricing data for {service}/{region}. Using fallback rates.[/red]")
    return {}


# ── Convenience helpers ────────────────────────────────────────────────────

def get_ec2_price(instance_type: str, os_name: str, region: str) -> dict[str, Any]:
    return query_aws_pricing(
        service="AmazonEC2",
        filters={"instanceType": instance_type, "operatingSystem": os_name,
                 "tenancy": "Shared"},
        region=region,
    )


def get_rds_price(instance_class: str, engine: str, multi_az: bool, region: str) -> dict[str, Any]:
    return query_aws_pricing(
        service="AmazonRDS",
        filters={"instanceClass": instance_class, "databaseEngine": engine,
                 "deploymentOption": "Multi-AZ" if multi_az else "Single-AZ"},
        region=region,
    )


def get_ebs_price(volume_type: str, region: str) -> dict[str, Any]:
    return query_aws_pricing(
        service="AmazonEC2",
        filters={"volumeApiName": volume_type, "productFamily": "Storage"},
        region=region,
    )


def get_nat_price(region: str) -> dict[str, Any]:
    return query_aws_pricing(
        service="AmazonVPC",
        filters={"productFamily": "NAT Gateway"},
        region=region,
    )


# Export the price extractor for use in pricers
extract_hourly_price = _extract_hourly_price