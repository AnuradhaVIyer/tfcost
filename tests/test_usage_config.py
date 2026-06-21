from decimal import Decimal

from tfcost.parser.resource_map import Resource
from tfcost.pricing.aws import price_resource
from tfcost.usage_config import apply_usage_config, discover_usage_config, load_usage_config


def test_discovers_usage_config_in_terraform_directory(tmp_path) -> None:
    config_path = tmp_path / "tfcost.yml"
    config_path.write_text("usage: {}\n", encoding="utf-8")

    assert discover_usage_config(tmp_path) == config_path


def test_usage_config_applies_flat_resource_estimates(tmp_path) -> None:
    config_path = tmp_path / "tfcost.yml"
    config_path.write_text(
        """
usage:
  aws_s3_bucket.assets:
    storage_gb: 500
""",
        encoding="utf-8",
    )
    resource = Resource("aws_s3_bucket.assets", "aws_s3_bucket", "assets", "aws", "us-east-1")

    usage = load_usage_config(config_path, "prod")
    apply_usage_config([resource], usage)
    result = price_resource(resource)

    assert result.line_items[0].label == "S3 storage (estimated 500 GB, Standard)"
    assert result.line_items[0].quantity == Decimal("500")
    assert "Usage estimates loaded from tfcost usage config" in result.assumptions


def test_usage_config_environment_values_override_default(tmp_path) -> None:
    config_path = tmp_path / "tfcost.yml"
    config_path.write_text(
        """
usage:
  default:
    aws_s3_bucket.assets:
      storage_gb: 100
  prod:
    aws_s3_bucket.assets:
      storage_gb: 750
""",
        encoding="utf-8",
    )
    resource = Resource("aws_s3_bucket.assets", "aws_s3_bucket", "assets", "aws", "us-east-1")

    usage = load_usage_config(config_path, "prod")
    apply_usage_config([resource], usage)
    result = price_resource(resource)

    assert result.line_items[0].label == "S3 storage (estimated 750 GB, Standard)"
    assert result.line_items[0].quantity == Decimal("750")


def test_usage_config_uses_default_when_environment_is_missing(tmp_path) -> None:
    config_path = tmp_path / "tfcost.yml"
    config_path.write_text(
        """
usage:
  default:
    aws_s3_bucket:
      storage_gb: 100
""",
        encoding="utf-8",
    )
    resource = Resource("aws_s3_bucket.assets", "aws_s3_bucket", "assets", "aws", "us-east-1")

    usage = load_usage_config(config_path, "unknown")
    apply_usage_config([resource], usage)
    result = price_resource(resource)

    assert result.line_items[0].label == "S3 storage (estimated 100 GB, Standard)"
    assert result.line_items[0].quantity == Decimal("100")


def test_usage_config_can_apply_estimates_by_resource_type(tmp_path) -> None:
    config_path = tmp_path / "tfcost.yml"
    config_path.write_text(
        """
usage:
  prod:
    aws_s3_bucket:
      storage_gb: 500
""",
        encoding="utf-8",
    )
    resource = Resource("aws_s3_bucket.assets", "aws_s3_bucket", "assets", "aws", "us-east-1")

    usage = load_usage_config(config_path, "prod")
    apply_usage_config([resource], usage)
    result = price_resource(resource)

    assert result.line_items[0].label == "S3 storage (estimated 500 GB, Standard)"
    assert result.line_items[0].quantity == Decimal("500")


def test_usage_config_resource_id_overrides_resource_type(tmp_path) -> None:
    config_path = tmp_path / "tfcost.yml"
    config_path.write_text(
        """
usage:
  prod:
    aws_s3_bucket:
      storage_gb: 500
    aws_s3_bucket.assets:
      storage_gb: 750
""",
        encoding="utf-8",
    )
    resource = Resource("aws_s3_bucket.assets", "aws_s3_bucket", "assets", "aws", "us-east-1")

    usage = load_usage_config(config_path, "prod")
    apply_usage_config([resource], usage)
    result = price_resource(resource)

    assert result.line_items[0].label == "S3 storage (estimated 750 GB, Standard)"
    assert result.line_items[0].quantity == Decimal("750")


def test_usage_config_can_split_nat_gateway_total_data_across_resources(tmp_path) -> None:
    config_path = tmp_path / "tfcost.yml"
    config_path.write_text(
        """
usage:
  prod:
    aws_nat_gateway:
      data_processing_total_gb: 5
""",
        encoding="utf-8",
    )
    resources = [
        Resource("aws_nat_gateway.nat_a", "aws_nat_gateway", "nat_a", "aws", "eu-central-1"),
        Resource("aws_nat_gateway.nat_b", "aws_nat_gateway", "nat_b", "aws", "eu-central-1"),
    ]

    usage = load_usage_config(config_path, "prod")
    apply_usage_config(resources, usage)
    results = [price_resource(resource) for resource in resources]

    assert resources[0].attributes["data_processing_gb"] == 2.5
    assert results[0].monthly_cost == Decimal("38.090")
    assert results[1].monthly_cost == Decimal("38.090")
    assert sum(result.monthly_cost for result in results) == Decimal("76.180")
