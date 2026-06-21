"""AWS Pricing MCP client — stdio subprocess transport (FastMCP/JSON-RPC 2.0)."""

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import boto3
from rich.console import Console

from tfcost.db.cache import cache_get, cache_get_stale, cache_set

console = Console(stderr=True)

_EC2_BASE_FILTERS = [
    {"Field": "preInstalledSw", "Type": "EQUALS", "Value": "NA"},
    {"Field": "capacitystatus",  "Type": "EQUALS", "Value": "Used"},
]

_GRAVITON_PREFIXES = ("t4g.", "m6g.", "m7g.", "c6g.", "c7g.", "r6g.", "r7g.", "x2g.")
_MCP_FAILURE_REASON: str | None = None
_WARNED_NO_PRICING_DATA: set[tuple[str, str]] = set()


def _mcp_command(region: str) -> tuple[list[str], dict[str, str]]:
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
    cmd = [_sys.executable, "-m", "awslabs.aws_pricing_mcp_server.server"]
    env = {**os.environ, "FASTMCP_LOG_LEVEL": "ERROR", "AWS_REGION": region}
    return cmd, env


def _call_tool(tool_name: str, arguments: dict[str, Any], region: str) -> dict[str, Any]:
    cmd, env = _mcp_command(region)

    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                    "clientInfo": {"name": "tfcost", "version": "0.1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": tool_name, "arguments": arguments}},
        {"jsonrpc": "2.0", "id": 3, "method": "shutdown", "params": {}},
    ]
    stdin = "\n".join(json.dumps(m) for m in messages) + "\n"

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=env)
    try:
        stdout, _ = proc.communicate(input=stdin, timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, _ = proc.communicate()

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
    items = raw.get("data") or raw.get("priceList") or []
    if isinstance(items, dict):
        items = [items]

    for item in items:
        if isinstance(item, str):
            try:
                item = json.loads(item)
            except Exception:
                continue
        terms     = item.get("terms", {})
        on_demand = terms.get("OnDemand", {})
        for offer in on_demand.values():
            for dim in offer.get("priceDimensions", {}).values():
                usd = dim.get("pricePerUnit", {}).get("USD", "0")
                try:
                    price = float(usd)
                    if price > 0:
                        return price
                except (ValueError, TypeError):
                    continue

    raw_text = raw.get("raw", "")
    if raw_text:
        m = re.search(r'\$([0-9]+\.[0-9]+)\s*per\s*(?:hour|Hrs?)', raw_text, re.IGNORECASE)
        if m:
            return float(m.group(1))
    return None


def query_aws_pricing(
    service: str,
    filters: dict[str, Any],
    region: str = "us-east-1",
) -> dict[str, Any]:
    global _MCP_FAILURE_REASON

    cached = cache_get("aws", service, region, filters)
    if cached is not None:
        return cached

    mcp_filters = [
        {"Field": k, "Type": "EQUALS", "Value": str(v)}
        for k, v in filters.items()
        if k != "productFamily"
    ]

    if service == "AmazonEC2" and "instanceType" in filters:
        existing = {f["Field"] for f in mcp_filters}
        for f in _EC2_BASE_FILTERS:
            if f["Field"] not in existing:
                mcp_filters.append(f)

    arguments = {
        "service_code":   service,
        "region":         region,
        "filters":        mcp_filters,
        "output_options": {"pricing_terms": ["OnDemand"]},
        "max_results":    5,
    }

    if _MCP_FAILURE_REASON is None:
        try:
            raw    = _call_tool("get_pricing", arguments, region)
            price  = _extract_hourly_price(raw)
            result = {"pricePerUnit": str(price)} if price is not None else {}
            cache_set("aws", service, region, filters, result)
            return result
        except Exception as e:
            _MCP_FAILURE_REASON = str(e)
            console.print(
                f"[yellow]⚠ AWS Pricing MCP unavailable ({_MCP_FAILURE_REASON}). "
                "Trying AWS Pricing API directly.[/yellow]"
            )

    try:
        raw = _query_pricing_api(service, mcp_filters, region)
        price = _extract_hourly_price(raw)
        result = {"pricePerUnit": str(price)} if price is not None else {}
        cache_set("aws", service, region, filters, result)
        return result
    except Exception:
        pass

    stale = cache_get_stale("aws", service, region, filters)
    if stale:
        return stale

    warning_key = (service, region)
    if warning_key not in _WARNED_NO_PRICING_DATA:
        _WARNED_NO_PRICING_DATA.add(warning_key)
        console.print(
            f"[yellow]⚠ No cached pricing data for {service}/{region}. "
            "Using static fallback rates.[/yellow]"
        )
    return {}


def _query_pricing_api(
    service: str,
    pricing_filters: list[dict[str, str]],
    region: str,
) -> dict[str, Any]:
    client = boto3.client("pricing", region_name=_pricing_api_region(region))
    filters = list(pricing_filters)
    if not any(f["Field"] == "regionCode" for f in filters):
        filters.append({"Field": "regionCode", "Type": "TERM_MATCH", "Value": region})

    response = client.get_products(
        ServiceCode=service,
        Filters=[
            {
                "Field": item["Field"],
                "Type": "TERM_MATCH" if item.get("Type") == "EQUALS" else item.get("Type", "TERM_MATCH"),
                "Value": item["Value"],
            }
            for item in filters
        ],
        MaxResults=5,
    )
    return {"priceList": response.get("PriceList", [])}


def _pricing_api_region(region: str) -> str:
    if region.startswith(("eu-", "me-", "af-")):
        return "eu-central-1"
    if region.startswith("ap-"):
        return "ap-southeast-1"
    if region.startswith("cn-"):
        return "cn-northwest-1"
    return "us-east-1"


def get_ec2_price(instance_type: str, os_name: str, region: str) -> dict[str, Any]:
    filters: dict[str, Any] = {
        "instanceType":    instance_type,
        "operatingSystem": os_name,
        "tenancy":         "Shared",
        "licenseModel":    "No License required",
    }
    # Graviton/ARM instances need explicit architecture filter
    if any(instance_type.startswith(p) for p in _GRAVITON_PREFIXES):
        filters["processorArchitecture"] = "ARM 64"
    return query_aws_pricing(service="AmazonEC2", filters=filters, region=region)


def get_rds_price(instance_class: str, engine: str, multi_az: bool, region: str) -> dict[str, Any]:
    return query_aws_pricing(
        service="AmazonRDS",
        filters={"instanceType": instance_class, "databaseEngine": engine,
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


extract_hourly_price = _extract_hourly_price
