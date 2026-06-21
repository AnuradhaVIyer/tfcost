"""Suggestion engine — right-sizing, instance swap, architecture tips."""

from dataclasses import dataclass
from decimal import Decimal

from tfcost.parser.resource_map import Resource
from tfcost.pricing.base import PriceResult

HOURS_PER_MONTH = Decimal("730")


@dataclass
class Suggestion:
    resource_id: str
    category: str        # right-sizing | instance-swap | architecture | cost
    priority: str        # HIGH | MEDIUM | LOW
    title: str
    description: str
    estimated_saving: Decimal | None = None  # monthly USD


def run_suggestions(
    resources: list[Resource],
    results: dict[str, PriceResult],
) -> list[Suggestion]:
    """
    Run all suggestion rules against resources + their price results.
    Returns suggestions sorted HIGH → LOW priority.
    """
    suggestions: list[Suggestion] = []
    by_type: dict[str, list[Resource]] = {}
    for r in resources:
        by_type.setdefault(r.type, []).append(r)

    for resource in resources:
        result = results.get(resource.id)
        for fn in _RULES:
            s = fn(resource, result, by_type)
            if s:
                suggestions.append(s)

    suggestions.sort(key=lambda s: {"HIGH": 0, "MEDIUM": 1, "LOW": 2}[s.priority])
    return suggestions


# ── Suggestion rules ───────────────────────────────────────────────────────

def _t2_to_t3(resource: Resource, result: PriceResult | None, _by_type: dict) -> Suggestion | None:
    if resource.type not in ("aws_instance", "aws_autoscaling_group"):
        return None
    itype = resource.attributes.get("instance_type", "")
    if not itype.startswith("t2."):
        return None
    new_type = itype.replace("t2.", "t3.")
    return Suggestion(
        resource_id=resource.id,
        category="instance-swap",
        priority="HIGH",
        title=f"Upgrade {itype} → {new_type}",
        description=(
            f"t3 instances offer the same price as t2 with better baseline CPU "
            f"and burstable performance. Drop-in replacement — change instance_type to '{new_type}'."
        ),
        estimated_saving=Decimal("0"),  # same price, better performance
    )


def _gp2_to_gp3(resource: Resource, result: PriceResult | None, _by_type: dict) -> Suggestion | None:
    if resource.type != "aws_ebs_volume":
        return None
    vol_type = resource.attributes.get("type", "gp2")
    if vol_type != "gp2":
        return None
    size_gb = Decimal(str(resource.attributes.get("size", 20) or 20))
    saving = size_gb * Decimal("0.02")  # gp3 is $0.02/GB cheaper
    return Suggestion(
        resource_id=resource.id,
        category="instance-swap",
        priority="HIGH",
        title="Migrate EBS gp2 → gp3",
        description=(
            "gp3 is $0.08/GB vs gp2 at $0.10/GB — 20% cheaper with better baseline "
            "performance (3000 IOPS, 125 MB/s included). Change volume type to 'gp3'."
        ),
        estimated_saving=saving,
    )


def _nat_vpc_endpoint(resource: Resource, result: PriceResult | None, _by_type: dict) -> Suggestion | None:
    if resource.type != "aws_nat_gateway":
        return None
    has_s3     = bool(_by_type.get("aws_s3_bucket"))
    has_dynamo = bool(_by_type.get("aws_dynamodb_table"))
    if not has_s3 and not has_dynamo:
        return None
    services = []
    if has_s3:
        services.append("S3")
    if has_dynamo:
        services.append("DynamoDB")
    saving = Decimal("4.50")  # rough estimate: 100 GB × $0.045 in us-east-1
    return Suggestion(
        resource_id=resource.id,
        category="architecture",
        priority="HIGH",
        title=f"Add VPC Endpoints for {', '.join(services)} to bypass NAT Gateway",
        description=(
            f"Traffic to {', '.join(services)} is currently routed through your NAT Gateway "
            f"and is charged as NAT Gateway data processing. VPC Gateway Endpoints are free "
            f"and eliminate this charge for supported services. "
            f"Add aws_vpc_endpoint resources for com.amazonaws.<region>.s3 and/or dynamodb."
        ),
        estimated_saving=saving,
    )


def _cloudfront_for_s3(resource: Resource, result: PriceResult | None, _by_type: dict) -> Suggestion | None:
    if resource.type != "aws_s3_bucket":
        return None
    has_cf = bool(_by_type.get("aws_cloudfront_distribution"))
    if has_cf:
        return None
    saving = Decimal("0.50")  # rough US/EU first-tier difference for 100 GB after free tier
    return Suggestion(
        resource_id=resource.id,
        category="architecture",
        priority="MEDIUM",
        title="Add CloudFront in front of S3 to reduce egress costs",
        description=(
            "S3 direct internet egress is commonly around $0.09/GB after the free tier. "
            "CloudFront US/Europe first-tier data transfer is around $0.085/GB, and may "
            "also improve caching and latency. Add an aws_cloudfront_distribution with "
            "this bucket as origin when that fits the workload."
        ),
        estimated_saving=saving,
    )


def _rds_multi_az_dev(resource: Resource, result: PriceResult | None, _by_type: dict) -> Suggestion | None:
    if resource.type != "aws_db_instance":
        return None
    multi_az = resource.attributes.get("multi_az", False)
    iclass   = resource.attributes.get("instance_class", "")
    if not multi_az:
        return None
    # Suggest disabling Multi-AZ for small/dev instance types
    if any(iclass.startswith(p) for p in ("db.t3.", "db.t2.")):
        saving = (result.monthly_cost / 2) if result else Decimal("0")
        return Suggestion(
            resource_id=resource.id,
            category="right-sizing",
            priority="MEDIUM",
            title=f"Disable Multi-AZ on {iclass} (likely a dev/test instance)",
            description=(
                "Multi-AZ doubles instance cost. Small instance classes like t3/t2 "
                "are rarely used in production Multi-AZ setups. Disable if this is "
                "a dev/staging environment."
            ),
            estimated_saving=saving,
        )
    return None


def _dynamodb_on_demand_low_capacity(
    resource: Resource, result: PriceResult | None, _by_type: dict
) -> Suggestion | None:
    if resource.type != "aws_dynamodb_table":
        return None
    mode = resource.attributes.get("billing_mode", "PROVISIONED")
    if mode != "PROVISIONED":
        return None
    wcu = int(resource.attributes.get("write_capacity", 5) or 5)
    rcu = int(resource.attributes.get("read_capacity", 5) or 5)
    if wcu <= 10 and rcu <= 25:
        return Suggestion(
            resource_id=resource.id,
            category="cost",
            priority="LOW",
            title="Consider PAY_PER_REQUEST for low-traffic DynamoDB table",
            description=(
                f"Table is provisioned at {wcu} WCU / {rcu} RCU. "
                "For unpredictable or low traffic, PAY_PER_REQUEST can be cheaper "
                "and removes the need to manage capacity. Switch billing_mode to PAY_PER_REQUEST."
            ),
            estimated_saving=None,
        )
    return None


def _ecs_fargate_spot(resource: Resource, result: PriceResult | None, _by_type: dict) -> Suggestion | None:
    if resource.type != "aws_ecs_service":
        return None
    launch_type = resource.attributes.get("launch_type", "")
    strategy    = resource.attributes.get("capacity_provider_strategy", [])
    is_spot     = any(
        s.get("capacity_provider") == "FARGATE_SPOT"
        for s in (strategy if isinstance(strategy, list) else [])
        if isinstance(s, dict)
    )
    if launch_type != "FARGATE" and not strategy:
        return None
    if is_spot:
        return None
    saving = (result.monthly_cost * Decimal("0.70")) if result else None
    return Suggestion(
        resource_id=resource.id,
        category="cost",
        priority="MEDIUM",
        title="Use FARGATE_SPOT for ~70% saving on fault-tolerant tasks",
        description=(
            "FARGATE_SPOT runs tasks on spare Fargate capacity at up to 70% discount. "
            "Suitable for batch jobs, workers, or services with multiple replicas. "
            "Add a capacity_provider_strategy block with FARGATE_SPOT."
        ),
        estimated_saving=saving,
    )


def _single_nat_multiple_az(
    resource: Resource, result: PriceResult | None, by_type: dict
) -> Suggestion | None:
    if resource.type != "aws_nat_gateway":
        return None
    nat_count = len(by_type.get("aws_nat_gateway", []))
    if nat_count != 1:
        return None
    # Only flag if there are multiple subnets suggesting multi-AZ setup
    subnet_count = len(by_type.get("aws_subnet", []))
    if subnet_count < 2:
        return None
    return Suggestion(
        resource_id=resource.id,
        category="architecture",
        priority="LOW",
        title="Single NAT Gateway — adds AZ dependency",
        description=(
            "One NAT Gateway means all outbound traffic routes through a single AZ. "
            "If that AZ has an outage, private subnets lose internet access. "
            "For production, add one NAT Gateway per AZ; monthly cost depends on region "
            "and data processed."
        ),
        estimated_saving=None,
    )


def _reserved_instance_reminder(
    resource: Resource, result: PriceResult | None, _by_type: dict
) -> Suggestion | None:
    """Flag high-cost on-demand instances that are strong RI candidates."""
    if resource.type not in ("aws_instance", "aws_db_instance", "aws_rds_cluster_instance"):
        return None
    if result is None or result.monthly_cost < Decimal("50"):
        return None
    saving = result.monthly_cost * Decimal("0.37")  # approximate 1yr RI saving
    return Suggestion(
        resource_id=resource.id,
        category="cost",
        priority="MEDIUM",
        title="Reserved Instance could save ~37% on this resource",
        description=(
            f"This resource costs ~${result.monthly_cost:.2f}/month on-demand. "
            f"A 1yr No-Upfront Reserved Instance saves ~37% (${saving:.2f}/month). "
            "See the Savings section above for full breakdown and break-even months."
        ),
        estimated_saving=saving,
    )


# ── Rule registry ──────────────────────────────────────────────────────────

_RULES = [
    _t2_to_t3,
    _gp2_to_gp3,
    _nat_vpc_endpoint,
    _cloudfront_for_s3,
    _rds_multi_az_dev,
    _dynamodb_on_demand_low_capacity,
    _ecs_fargate_spot,
    _single_nat_multiple_az,
    _reserved_instance_reminder,
]
