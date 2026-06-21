"""JSON output renderer."""

import json
import sys
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from tfcost.config import DISCLAIMER
from tfcost.parser.resource_map import Resource
from tfcost.pricing.base import PriceResult
from tfcost.savings.reserved import get_savings_options
from tfcost.security.checks import Finding
from tfcost.suggestions.engine import Suggestion


def render(
    path: str,
    resources: list[Resource],
    results: dict[str, PriceResult],
    findings: list[Finding],
    suggestions: list[Suggestion],
    pretty: bool = False,
    environment: str = "unknown",
) -> str:
    """Return analysis as a JSON string."""
    supported = {k: v for k, v in results.items() if not v.unsupported}

    output: dict[str, Any] = {
        "tfcost_version": "0.1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "path": path,
        "environment": environment,
        "cloud": "aws",
        "summary": {
            "total_monthly_usd": float(_total(supported, "monthly")),
            "total_annual_usd":  float(_total(supported, "annual")),
            "resource_count":    len(supported),
            "unsupported_count": len(results) - len(supported),
            "finding_count":     len([f for f in findings if not f.suppressed]),
            "suggestion_count":  len(suggestions),
        },
        "resources": [_serialise_result(r, results, resources) for r in resources],
        "findings":  [_serialise_finding(f) for f in findings if not f.suppressed],
        "suggestions": [_serialise_suggestion(s) for s in suggestions],
        "assumptions": _collect_assumptions(results),
        "disclaimer": DISCLAIMER,
    }

    indent = 2 if (pretty or sys.stdout.isatty()) else None
    return json.dumps(output, indent=indent, default=str)


# ── Serialisers ────────────────────────────────────────────────────────────

def _serialise_result(
    resource: Resource,
    results: dict[str, PriceResult],
    resources: list[Resource],
) -> dict[str, Any]:
    result = results.get(resource.id)
    if not result:
        return {"id": resource.id, "type": resource.type, "supported": False}

    savings = get_savings_options(resource.type, result)

    return {
        "id":            resource.id,
        "type":          resource.type,
        "region":        result.region,
        "supported":     not result.unsupported,
        "pricing_failed": result.pricing_failed,
        "pricing_model": result.pricing_model,
        "monthly_usd":   float(result.monthly_cost),
        "annual_usd":    float(result.annual_cost),
        "line_items": [
            {
                "label":       item.label,
                "unit":        item.unit,
                "quantity":    float(item.quantity),
                "unit_price":  float(item.unit_price),
                "monthly_usd": float(item.monthly_cost),
                "pricing_source": item.pricing_source,
                "price_region": item.price_region,
                "pricing_note": item.pricing_note,
            }
            for item in result.line_items
        ],
        "savings_options": [
            {
                "label":            opt.label,
                "monthly_usd":      float(opt.monthly_cost),
                "savings_pct":      float(opt.savings_pct),
                "upfront_usd":      float(opt.upfront_cost),
                "breakeven_months": opt.breakeven_months,
            }
            for opt in savings
        ],
        "assumptions": result.assumptions,
    }


def _serialise_finding(f: Finding) -> dict[str, Any]:
    return {
        "rule_id":       f.rule_id,
        "rule_name":     f.rule_name,
        "severity":      f.severity.value,
        "resource_id":   f.resource_id,
        "message":       f.message,
        "cis_reference": f.cis_reference,
    }


def _serialise_suggestion(s: Suggestion) -> dict[str, Any]:
    return {
        "resource_id":      s.resource_id,
        "category":         s.category,
        "priority":         s.priority,
        "title":            s.title,
        "description":      s.description,
        "estimated_saving": float(s.estimated_saving) if s.estimated_saving is not None else None,
    }


def _collect_assumptions(results: dict[str, PriceResult]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for r in results.values():
        for a in r.assumptions:
            if a not in seen:
                seen.add(a)
                out.append(a)
    return out


def _total(results: dict[str, PriceResult], field: str) -> Decimal:
    if field == "monthly":
        return sum(r.monthly_cost for r in results.values())
    return sum(r.annual_cost for r in results.values())
