"""Security scanner — runs rules.yaml checks against parsed resources."""

from dataclasses import dataclass
from enum import Enum
from importlib import resources
from typing import Any

import yaml

from tfcost.parser.resource_map import Resource

_SUPPRESS_PREFIX = "tfcost:ignore:"


class Severity(str, Enum):
    CRITICAL = "CRITICAL"
    HIGH     = "HIGH"
    MEDIUM   = "MEDIUM"
    LOW      = "LOW"
    INFO     = "INFO"


_SEVERITY_ORDER = {
    Severity.CRITICAL: 0,
    Severity.HIGH:     1,
    Severity.MEDIUM:   2,
    Severity.LOW:      3,
    Severity.INFO:     4,
}


@dataclass
class Finding:
    rule_id:       str
    rule_name:     str
    severity:      Severity
    resource_id:   str
    message:       str
    cis_reference: str | None
    suppressed:    bool = False


def run_security_checks(resources: list[Resource]) -> list[Finding]:
    """
    Run all rules against the resource list.
    Returns findings sorted CRITICAL → INFO, suppressed findings last.
    """
    rules = _load_rules()
    findings: list[Finding] = []

    # Build lookup by type
    by_type: dict[str, list[Resource]] = {}
    for r in resources:
        by_type.setdefault(r.type, []).append(r)

    for rule in rules:
        rtype     = rule["resource"]
        check_fn  = _CHECKS.get(rule["check"])
        if not check_fn:
            continue

        for resource in by_type.get(rtype, []):
            suppressed = _is_suppressed(resource, rule["id"])
            fired      = check_fn(resource, rule.get("attribute"), by_type)
            if fired:
                findings.append(Finding(
                    rule_id=rule["id"],
                    rule_name=rule["name"],
                    severity=Severity(rule["severity"]),
                    resource_id=resource.id,
                    message=rule["message"],
                    cis_reference=rule.get("cis"),
                    suppressed=suppressed,
                ))

    findings.sort(key=lambda f: (_SEVERITY_ORDER[f.severity], f.suppressed))
    return findings


# ── Check functions ────────────────────────────────────────────────────────

def _normalise_cidrs(cidrs: list) -> list[str]:
    """Strip surrounding quotes that HCL2 leaves on string values."""
    return [c.strip('"').strip("'") for c in cidrs if isinstance(c, str)]


def _check_open_cidr_all_ports(
    resource: Resource, attr: str | None, _by_type: dict
) -> bool:
    ingress_rules = resource.attributes.get("ingress", [])
    if isinstance(ingress_rules, dict):
        ingress_rules = [ingress_rules]
    for rule in ingress_rules:
        if not isinstance(rule, dict):
            continue
        cidrs = _normalise_cidrs(rule.get("cidr_blocks", []) or [])
        if "0.0.0.0/0" in cidrs:
            fp = int(rule.get("from_port", -1) or -1)
            tp = int(rule.get("to_port", -1) or -1)
            if fp == 0 and tp == 0:
                return True
    return False


def _check_open_port(port: int):
    def _check(resource: Resource, attr: str | None, _by_type: dict) -> bool:
        ingress_rules = resource.attributes.get("ingress", [])
        if isinstance(ingress_rules, dict):
            ingress_rules = [ingress_rules]
        for rule in ingress_rules:
            if not isinstance(rule, dict):
                continue
            cidrs = _normalise_cidrs(rule.get("cidr_blocks", []) or [])
            if "0.0.0.0/0" not in cidrs:
                continue
            fp = int(rule.get("from_port", -1) or -1)
            tp = int(rule.get("to_port", -1) or -1)
            if fp <= port <= tp:
                return True
        return False
    return _check


def _check_public_acl(resource: Resource, attr: str | None, _by_type: dict) -> bool:
    acl = resource.attributes.get("acl", "private")
    return acl in ("public-read", "public-read-write")


def _is_truthy(val: Any) -> bool:
    """Handle bool True, string 'true', and HCL2 quoted '"true"'."""
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip('"').strip("'").lower() == "true"
    return False


def _check_not_true(resource: Resource, attr: str | None, _by_type: dict) -> bool:
    if attr is None:
        return False
    return not _is_truthy(resource.attributes.get(attr))


def _check_is_true(resource: Resource, attr: str | None, _by_type: dict) -> bool:
    if attr is None:
        return False
    return _is_truthy(resource.attributes.get(attr))


def _check_pitr_disabled(resource: Resource, attr: str | None, _by_type: dict) -> bool:
    pitr = resource.attributes.get("point_in_time_recovery")
    if isinstance(pitr, list):
        pitr = pitr[0] if pitr else {}
    if isinstance(pitr, dict):
        return pitr.get("enabled") is not True
    return True  # missing = disabled


def _check_eip_unattached(resource: Resource, attr: str | None, _by_type: dict) -> bool:
    return (
        not resource.attributes.get("instance")
        and not resource.attributes.get("network_interface")
    )


def _check_cloudfront_no_https(resource: Resource, attr: str | None, _by_type: dict) -> bool:
    dcb = resource.attributes.get("default_cache_behavior")
    if isinstance(dcb, list):
        dcb = dcb[0] if dcb else {}
    if isinstance(dcb, dict):
        policy = dcb.get("viewer_protocol_policy", "allow-all")
        return policy == "allow-all"
    return False


def _check_single_nat(resource: Resource, attr: str | None, by_type: dict) -> bool:
    return len(by_type.get("aws_nat_gateway", [])) == 1


def _check_no_retention(resource: Resource, attr: str | None, _by_type: dict) -> bool:
    val = resource.attributes.get("retention_in_days")
    return val is None or val == 0


# ── Helpers ────────────────────────────────────────────────────────────────

def _load_rules() -> list[dict[str, Any]]:
    rules_text = resources.files("tfcost.security").joinpath("rules.yaml").read_text(
        encoding="utf-8",
    )
    return yaml.safe_load(rules_text)["rules"]


def _is_suppressed(resource: Resource, rule_id: str) -> bool:
    """Check if resource has a # tfcost:ignore:RULE_ID comment in its attributes."""
    raw = resource.attributes.get("_raw_comments", "")
    return f"{_SUPPRESS_PREFIX}{rule_id}" in str(raw)


# ── Check registry ─────────────────────────────────────────────────────────

_CHECKS = {
    "open_cidr_all_ports": _check_open_cidr_all_ports,
    "open_port_22":        _check_open_port(22),
    "open_port_3389":      _check_open_port(3389),
    "public_acl":          _check_public_acl,
    "not_true":            _check_not_true,
    "is_true":             _check_is_true,
    "pitr_disabled":       _check_pitr_disabled,
    "eip_unattached":      _check_eip_unattached,
    "cloudfront_no_https": _check_cloudfront_no_https,
    "single_nat_gateway":  _check_single_nat,
    "no_retention":        _check_no_retention,
}
