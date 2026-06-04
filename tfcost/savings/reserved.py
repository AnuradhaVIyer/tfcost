"""Reserved Instance savings calculator using published AWS discount rates."""

from decimal import Decimal

from tfcost.pricing.base import PriceResult, SavingsOption
from tfcost.savings.breakeven import breakeven_months

# Published RI discount rates vs on-demand (us-east-1 averages)
# Structure: resource_family -> term -> payment -> (discount_pct, upfront_multiplier)
# upfront_multiplier = fraction of annual cost paid upfront
_RI_DISCOUNTS: dict[str, dict[str, dict[str, tuple[Decimal, Decimal]]]] = {
    "ec2": {
        "1yr": {
            "No Upfront":      (Decimal("0.37"), Decimal("0")),
            "Partial Upfront": (Decimal("0.40"), Decimal("0.5")),
            "All Upfront":     (Decimal("0.42"), Decimal("1.0")),
        },
        "3yr": {
            "No Upfront":      (Decimal("0.56"), Decimal("0")),
            "Partial Upfront": (Decimal("0.59"), Decimal("0.5")),
            "All Upfront":     (Decimal("0.62"), Decimal("1.0")),
        },
    },
    "rds": {
        "1yr": {
            "No Upfront":      (Decimal("0.36"), Decimal("0")),
            "Partial Upfront": (Decimal("0.39"), Decimal("0.5")),
            "All Upfront":     (Decimal("0.41"), Decimal("1.0")),
        },
        "3yr": {
            "No Upfront":      (Decimal("0.52"), Decimal("0")),
            "Partial Upfront": (Decimal("0.55"), Decimal("0.5")),
            "All Upfront":     (Decimal("0.58"), Decimal("1.0")),
        },
    },
    "elasticache": {
        "1yr": {
            "No Upfront":      (Decimal("0.33"), Decimal("0")),
            "All Upfront":     (Decimal("0.40"), Decimal("1.0")),
        },
        "3yr": {
            "No Upfront":      (Decimal("0.50"), Decimal("0")),
            "All Upfront":     (Decimal("0.57"), Decimal("1.0")),
        },
    },
    "redshift": {
        "1yr": {
            "No Upfront":      (Decimal("0.33"), Decimal("0")),
            "All Upfront":     (Decimal("0.42"), Decimal("1.0")),
        },
        "3yr": {
            "All Upfront":     (Decimal("0.60"), Decimal("1.0")),
        },
    },
}

# Map Terraform resource types to RI family
_RESOURCE_TO_FAMILY: dict[str, str] = {
    "aws_instance":                      "ec2",
    "aws_autoscaling_group":             "ec2",
    "aws_eks_node_group":                "ec2",
    "aws_db_instance":                   "rds",
    "aws_rds_cluster_instance":          "rds",
    "aws_elasticache_cluster":           "elasticache",
    "aws_elasticache_replication_group": "elasticache",
    "aws_redshift_cluster":              "redshift",
}


def get_savings_options(
    resource_type: str,
    result: PriceResult,
) -> list[SavingsOption]:
    """
    Generate RI savings options for a priced resource.
    Returns empty list if resource type is not RI-eligible.
    """
    family = _RESOURCE_TO_FAMILY.get(resource_type)
    if not family:
        return []

    discounts = _RI_DISCOUNTS.get(family, {})
    options: list[SavingsOption] = []
    ondemand_monthly = result.monthly_cost

    for term, payments in discounts.items():
        for payment, (discount_pct, upfront_mult) in payments.items():
            reserved_monthly = ondemand_monthly * (1 - discount_pct)
            # Upfront = fraction of annual on-demand cost paid upfront
            upfront = ondemand_monthly * 12 * upfront_mult * (1 - discount_pct)
            be = breakeven_months(upfront, ondemand_monthly, reserved_monthly)

            options.append(SavingsOption(
                label=f"{term} Reserved ({payment})",
                monthly_cost=reserved_monthly,
                savings_pct=discount_pct * 100,
                upfront_cost=upfront,
                breakeven_months=be,
            ))

    return options