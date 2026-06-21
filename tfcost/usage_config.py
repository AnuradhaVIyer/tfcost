"""External usage estimates for elastic/runtime-priced resources."""

from pathlib import Path
from typing import Any

import yaml

from tfcost.parser.resource_map import Resource

DEFAULT_USAGE_CONFIG_NAMES = (
    "tfcost.yml",
    "tfcost.yaml",
    ".tfcost.yml",
    ".tfcost.yaml",
)


def discover_usage_config(path: Path) -> Path | None:
    for name in DEFAULT_USAGE_CONFIG_NAMES:
        candidate = path / name
        if candidate.exists() and candidate.is_file():
            return candidate
    return None


def load_usage_config(path: Path | None, environment: str) -> dict[str, dict[str, Any]]:
    if path is None or not path.exists():
        return {}

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        return {}

    usage = data.get("usage") or data.get("estimates") or {}
    if not isinstance(usage, dict):
        return {}

    # Also support a flat usage map for small projects:
    # usage:
    #   aws_s3_bucket.assets:
    #     storage_gb: 500
    flat_usage = {
        key: value
        for key, value in usage.items()
        if isinstance(key, str) and "." in key and isinstance(value, dict)
    }

    merged: dict[str, dict[str, Any]] = {}
    _merge_usage_section(merged, flat_usage)
    _merge_usage_section(merged, usage.get("default"))
    _merge_usage_section(merged, usage.get(environment))

    return merged


def apply_usage_config(resources: list[Resource], usage: dict[str, dict[str, Any]]) -> None:
    resource_counts = _resource_counts(resources)
    for resource in resources:
        values = {}
        type_values = usage.get(resource.type)
        if type_values:
            values.update(type_values)
        resource_values = usage.get(resource.id)
        if resource_values:
            values.update(resource_values)
        if not values:
            continue
        values = _normalise_aggregate_estimates(resource, values, resource_counts)
        resource.attributes.update(values)
        resource.assumptions.append("Usage estimates loaded from tfcost usage config")


def _merge_usage_section(target: dict[str, dict[str, Any]], section: Any) -> None:
    if not isinstance(section, dict):
        return
    for resource_key, values in section.items():
        if not isinstance(resource_key, str) or not isinstance(values, dict):
            continue
        target.setdefault(resource_key, {}).update(values)


def _resource_counts(resources: list[Resource]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for resource in resources:
        counts[resource.type] = counts.get(resource.type, 0) + 1
    return counts


def _normalise_aggregate_estimates(
    resource: Resource,
    values: dict[str, Any],
    resource_counts: dict[str, int],
) -> dict[str, Any]:
    normalised = dict(values)
    if resource.type == "aws_nat_gateway" and "data_processing_total_gb" in normalised:
        count = max(1, resource_counts.get(resource.type, 1))
        total_gb = normalised.pop("data_processing_total_gb")
        normalised["data_processing_gb"] = float(total_gb) / count
    return normalised
