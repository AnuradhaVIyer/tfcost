from decimal import Decimal

from tfcost.cli import _pricing_failures
from tfcost.pricing.base import LineItem, PriceResult


def test_strict_pricing_flags_fallback_line_items() -> None:
    result = PriceResult(
        resource_id="aws_instance.web",
        monthly_cost=Decimal("10"),
        annual_cost=Decimal("120"),
        line_items=[
            LineItem(
                "EC2 instance",
                "hrs",
                Decimal("730"),
                Decimal("0.01"),
                Decimal("7.30"),
                pricing_source="default-region-fallback",
                price_region="us-east-1",
            )
        ],
        region="il-central-1",
    )

    assert _pricing_failures({"aws_instance.web": result}) == [
        "aws_instance.web: EC2 instance uses default-region-fallback (us-east-1)"
    ]


def test_strict_pricing_allows_api_and_cache_sources() -> None:
    result = PriceResult(
        resource_id="aws_instance.web",
        monthly_cost=Decimal("10"),
        annual_cost=Decimal("120"),
        line_items=[
            LineItem(
                "EC2 instance",
                "hrs",
                Decimal("730"),
                Decimal("0.01"),
                Decimal("7.30"),
                pricing_source="aws-pricing-api",
                price_region="il-central-1",
            ),
            LineItem(
                "Root EBS",
                "GB-mo",
                Decimal("30"),
                Decimal("0.10"),
                Decimal("3.00"),
                pricing_source="fresh-cache",
                price_region="il-central-1",
            ),
        ],
        region="il-central-1",
    )

    assert _pricing_failures({"aws_instance.web": result}) == []
