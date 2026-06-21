"""AWS Price List API client used by tfcost pricing providers."""

from __future__ import annotations

import json
import re
from typing import Any

import boto3
from rich.console import Console

from tfcost.config import DEFAULT_REGION
from tfcost.db.cache import cache_get, cache_get_stale, cache_set

console = Console(stderr=True)

MAX_PRICING_API_ATTEMPTS = 3

_EC2_BASE_FILTERS = [
    {"Field": "preInstalledSw", "Type": "TERM_MATCH", "Value": "NA"},
    {"Field": "capacitystatus", "Type": "TERM_MATCH", "Value": "Used"},
]

_GRAVITON_PREFIXES = ("t4g.", "m6g.", "m7g.", "c6g.", "c7g.", "r6g.", "r7g.", "x2g.")
_WARNED_NO_PRICING_DATA: set[tuple[str, str]] = set()


def query_aws_pricing(
    service: str,
    filters: dict[str, Any],
    region: str = "us-east-1",
) -> dict[str, Any]:
    """Return a simple price payload from AWS Price List API, cache, or {}."""
    cached = cache_get("aws", service, region, filters)
    if cached is not None:
        result = dict(cached)
        result.setdefault("pricingSource", "fresh-cache")
        return result

    pricing_filters = _to_pricing_filters(service, filters, region)

    try:
        price = _fetch_price_with_retries(service, pricing_filters, region)
        result = {
            "pricePerUnit": str(price),
            "priceRegion": region,
            "pricingSource": "aws-pricing-api",
        } if price is not None else {}
        cache_set("aws", service, region, filters, result)
        return result
    except Exception as exc:
        stale = cache_get_stale("aws", service, region, filters)
        if stale:
            result = dict(stale)
            result.setdefault("pricingSource", "stale-cache")
            return result

        default_result = _default_region_result(service, filters, region, exc)
        if default_result:
            cache_set("aws", service, region, filters, default_result)
            return default_result

        warning_key = (service, region)
        if warning_key not in _WARNED_NO_PRICING_DATA:
            _WARNED_NO_PRICING_DATA.add(warning_key)
            console.print(
                f"[yellow]⚠ AWS Pricing API unavailable for {service}/{region} "
                f"({exc}). Using static fallback rates.[/yellow]"
            )
        return {}


def _fetch_price_with_retries(
    service: str,
    pricing_filters: list[dict[str, str]],
    region: str,
) -> float:
    last_error: Exception | None = None
    for attempt in range(1, MAX_PRICING_API_ATTEMPTS + 1):
        try:
            raw = _query_pricing_api(service, pricing_filters, region)
            price = _extract_price(raw)
            if price is not None:
                return price
            last_error = RuntimeError("no usable price returned")
        except Exception as exc:
            last_error = exc

        if attempt < MAX_PRICING_API_ATTEMPTS:
            console.print(
                f"[yellow]⚠ AWS Pricing API attempt {attempt}/{MAX_PRICING_API_ATTEMPTS} "
                f"failed for {service}/{region}: {last_error}[/yellow]"
            )

    raise RuntimeError(str(last_error or "pricing lookup failed"))


def _default_region_result(
    service: str,
    filters: dict[str, Any],
    requested_region: str,
    original_error: Exception,
) -> dict[str, Any]:
    if requested_region == DEFAULT_REGION:
        return {}

    warning_key = (service, requested_region)
    if warning_key not in _WARNED_NO_PRICING_DATA:
        _WARNED_NO_PRICING_DATA.add(warning_key)
        console.print(
            f"[yellow]⚠ Price not fetched for region {requested_region} after "
            f"{MAX_PRICING_API_ATTEMPTS} attempts ({original_error}). "
            f"Showing {DEFAULT_REGION} pricing.[/yellow]"
        )

    default_filters = _to_pricing_filters(service, filters, DEFAULT_REGION)
    try:
        price = _fetch_price_with_retries(service, default_filters, DEFAULT_REGION)
        return {
            "pricePerUnit": str(price),
            "priceRegion": DEFAULT_REGION,
            "requestedRegion": requested_region,
            "pricingSource": "default-region-fallback",
        }
    except Exception:
        return {}


def _to_pricing_filters(
    service: str,
    filters: dict[str, Any],
    region: str,
) -> list[dict[str, str]]:
    pricing_filters = [
        {"Field": key, "Type": "TERM_MATCH", "Value": str(value)}
        for key, value in filters.items()
        if key != "productFamily"
    ]

    if "productFamily" in filters:
        pricing_filters.append(
            {"Field": "productFamily", "Type": "TERM_MATCH", "Value": str(filters["productFamily"])}
        )

    if service == "AmazonEC2" and "instanceType" in filters:
        existing = {item["Field"] for item in pricing_filters}
        pricing_filters.extend(item for item in _EC2_BASE_FILTERS if item["Field"] not in existing)

    if not any(item["Field"] == "regionCode" for item in pricing_filters):
        pricing_filters.append({"Field": "regionCode", "Type": "TERM_MATCH", "Value": region})

    return pricing_filters


def _query_pricing_api(
    service: str,
    pricing_filters: list[dict[str, str]],
    region: str,
) -> dict[str, Any]:
    client = boto3.client("pricing", region_name=_pricing_api_region(region))
    response = client.get_products(
        ServiceCode=service,
        Filters=pricing_filters,
        MaxResults=5,
    )
    return {"priceList": response.get("PriceList", [])}


def _pricing_api_region(region: str) -> str:
    if region.startswith(("eu-", "me-", "af-")):
        return "eu-central-1"
    if region.startswith("ap-"):
        return "ap-south-1"
    return "us-east-1"


def _extract_price(raw: dict[str, Any]) -> float | None:
    items = raw.get("priceList") or raw.get("data") or []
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
            for dim in offer.get("priceDimensions", {}).values():
                usd = dim.get("pricePerUnit", {}).get("USD", "0")
                try:
                    price = float(usd)
                    if price > 0:
                        return price
                except (TypeError, ValueError):
                    continue

    raw_text = raw.get("raw", "")
    if raw_text:
        match = re.search(r"\$([0-9]+\.[0-9]+)\s*per\s*(?:hour|Hrs?)", raw_text, re.IGNORECASE)
        if match:
            return float(match.group(1))
    return None


def get_ec2_price(instance_type: str, os_name: str, region: str) -> dict[str, Any]:
    filters: dict[str, Any] = {
        "instanceType": instance_type,
        "operatingSystem": os_name,
        "tenancy": "Shared",
        "licenseModel": "No License required",
    }
    if any(instance_type.startswith(prefix) for prefix in _GRAVITON_PREFIXES):
        filters["processorArchitecture"] = "ARM 64"
    return query_aws_pricing(service="AmazonEC2", filters=filters, region=region)


def get_rds_price(instance_class: str, engine: str, multi_az: bool, region: str) -> dict[str, Any]:
    return query_aws_pricing(
        service="AmazonRDS",
        filters={
            "instanceType": instance_class,
            "databaseEngine": engine,
            "deploymentOption": "Multi-AZ" if multi_az else "Single-AZ",
        },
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


extract_price = _extract_price
