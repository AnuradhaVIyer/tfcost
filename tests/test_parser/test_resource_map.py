from pathlib import Path

from tfcost.parser.hcl_reader import read_tf_directory
from tfcost.parser.resource_map import build_resource_map


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "parser"


def test_provider_alias_regions_are_preserved() -> None:
    resources = build_resource_map(read_tf_directory(FIXTURES / "multi_region_s3"))
    regions = {resource.id: resource.region for resource in resources}

    assert regions == {
        "aws_s3_bucket.assets_use1": "us-east-1",
        "aws_s3_bucket.assets_euc1": "eu-central-1",
    }


def test_default_provider_resource_does_not_inherit_alias_region() -> None:
    resources = build_resource_map(read_tf_directory(FIXTURES / "multi_region_s3"))
    default_bucket = next(
        resource for resource in resources if resource.id == "aws_s3_bucket.assets_use1"
    )

    assert default_bucket.attributes.get("provider") is None
    assert default_bucket.region != "eu-central-1"


def test_local_module_inputs_are_resolved() -> None:
    resources = build_resource_map(read_tf_directory(FIXTURES / "module_app"))

    web = next(resource for resource in resources if resource.id == "aws_instance.web")
    assert web.attributes["instance_type"] == "t3.small"
    assert web.attributes["tags"]["Environment"] == "prod"


def test_unsupported_resource_types_are_skipped() -> None:
    resources = build_resource_map(read_tf_directory(FIXTURES / "unsupported"))
    ids = {resource.id for resource in resources}

    assert "aws_instance.web" in ids
    assert "random_password.master" not in ids


def test_waf_resources_are_supported() -> None:
    parsed = {
        "resources": {
            "aws_wafv2_web_acl.main": {
                "type": "aws_wafv2_web_acl",
                "name": "main",
                "attrs": {"name": "main", "scope": "REGIONAL"},
            },
            "aws_wafv2_web_acl_association.alb": {
                "type": "aws_wafv2_web_acl_association",
                "name": "alb",
                "attrs": {
                    "resource_arn": "aws_lb.app.arn",
                    "web_acl_arn": "aws_wafv2_web_acl.main.arn",
                },
            },
        }
    }
    resources = build_resource_map(parsed)
    ids = {resource.id for resource in resources}

    assert ids == {
        "aws_wafv2_web_acl.main",
        "aws_wafv2_web_acl_association.alb",
    }
