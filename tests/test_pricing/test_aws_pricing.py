from decimal import Decimal
from pathlib import Path

from tfcost.parser.hcl_reader import read_tf_directory
from tfcost.parser.resource_map import Resource, build_resource_map
from tfcost.pricing.aws import price_resource


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "pricing"


def _priced_fixture() -> dict[str, object]:
    resources = build_resource_map(read_tf_directory(FIXTURES / "basic"))
    return {resource.id: price_resource(resource) for resource in resources}


def test_s3_pricing_uses_default_usage_assumptions() -> None:
    result = _priced_fixture()["aws_s3_bucket.assets"]

    assert result.monthly_cost == Decimal("3.2000")
    assert "S3 storage assumed at 100 GB (Standard class)" in result.assumptions
    assert len(result.line_items) == 3


def test_rds_t4g_micro_uses_t4g_fallback_not_t3_medium() -> None:
    result = _priced_fixture()["aws_db_instance.mysql"]

    assert result.monthly_cost == Decimal("13.980")
    assert result.line_items[0].unit_price == Decimal("0.016")
    assert "RDS db.t4g.micro not in fallback table" not in result.assumptions


def test_eks_control_plane_pricing_is_static() -> None:
    result = _priced_fixture()["aws_eks_cluster.main"]

    assert result.monthly_cost == Decimal("73.00")
    assert result.annual_cost == Decimal("876.00")


def test_route53_record_and_acm_are_tracked_as_free_resources() -> None:
    for resource_type in (
        "aws_route53_record",
        "aws_acm_certificate",
        "aws_acm_certificate_validation",
    ):
        resource = Resource(f"{resource_type}.example", resource_type, "example", "aws", "us-east-1")
        result = price_resource(resource)

        assert result.unsupported is False
        assert result.monthly_cost == Decimal("0")


def test_unknown_resource_type_returns_unsupported_price_result() -> None:
    resource = Resource("aws_unknown.example", "aws_unknown", "example", "aws", "us-east-1")
    result = price_resource(resource)

    assert result.unsupported is True
    assert result.monthly_cost == Decimal("0")
    assert "pricing not yet supported" in result.assumptions[0]
