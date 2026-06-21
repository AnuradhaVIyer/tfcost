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

    assert result.monthly_cost == Decimal("2.300")
    assert result.line_items[0].label == "S3 storage (assumed 100 GB, Standard)"
    assert result.line_items[0].quantity == Decimal("100")
    assert "S3 storage assumed at 100 GB (Standard class)" in result.assumptions
    assert "S3 request costs not included unless put_requests_k/get_requests_k are provided" in result.assumptions
    assert len(result.line_items) == 1


def test_s3_pricing_uses_storage_estimate_from_tags() -> None:
    resource = Resource(
        "aws_s3_bucket.assets",
        "aws_s3_bucket",
        "assets",
        "aws",
        "us-east-1",
        attributes={"tags": {"tfcost:storage_gb": "500"}},
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("11.500")
    assert result.line_items[0].label == "S3 storage (estimated 500 GB, Standard)"
    assert result.line_items[0].quantity == Decimal("500")
    assert "S3 storage estimated from tags.tfcost:storage_gb (Standard class)" in result.assumptions


def test_s3_pricing_uses_eu_central_1_storage_rate() -> None:
    resource = Resource(
        "aws_s3_bucket.moodle_assets",
        "aws_s3_bucket",
        "moodle_assets",
        "aws",
        "eu-central-1",
        attributes={"storage_gb": 200},
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("4.9000")
    assert result.line_items[0].unit_price == Decimal("0.0245")
    assert result.line_items[0].monthly_cost == Decimal("4.9000")


def test_s3_pricing_can_include_request_estimates() -> None:
    resource = Resource(
        "aws_s3_bucket.assets",
        "aws_s3_bucket",
        "assets",
        "aws",
        "us-east-1",
        attributes={
            "storage_gb": 100,
            "put_requests_k": 100,
            "get_requests_k": 1000,
        },
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("3.2000")
    assert result.line_items[1].label == "PUT/COPY/POST/LIST requests (estimated 100K/month)"
    assert result.line_items[2].label == "GET/SELECT requests (estimated 1000K/month)"
    assert "S3 request usage estimated from put_requests_k, get_requests_k" in result.assumptions


def test_efs_pricing_uses_default_usage_assumption() -> None:
    resource = Resource(
        "aws_efs_file_system.shared",
        "aws_efs_file_system",
        "shared",
        "aws",
        "us-east-1",
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("30.00")
    assert result.line_items[0].label == "EFS Standard storage (assumed 100 GB)"
    assert result.line_items[0].quantity == Decimal("100")
    assert "EFS storage assumed at 100 GB; actual billed on usage" in result.assumptions


def test_efs_pricing_uses_storage_estimate_from_tags() -> None:
    resource = Resource(
        "aws_efs_file_system.shared",
        "aws_efs_file_system",
        "shared",
        "aws",
        "us-east-1",
        attributes={"tags": {"tfcost:storage_gb": "250"}},
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("75.00")
    assert result.line_items[0].label == "EFS Standard storage (estimated 250 GB)"
    assert result.line_items[0].quantity == Decimal("250")
    assert "EFS storage estimated from tags.tfcost:storage_gb; actual billed on usage" in result.assumptions


def test_efs_pricing_uses_eu_central_1_rates() -> None:
    resource = Resource(
        "aws_efs_file_system.moodledata",
        "aws_efs_file_system",
        "moodledata",
        "aws",
        "eu-central-1",
        attributes={"storage_gb": 50},
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("18.00")
    assert result.line_items[0].label == "EFS Standard storage (estimated 50 GB)"
    assert result.line_items[0].unit_price == Decimal("0.36")
    assert result.line_items[0].monthly_cost == Decimal("18.00")


def test_efs_lifecycle_pricing_uses_eu_central_1_standard_and_ia_rates() -> None:
    resource = Resource(
        "aws_efs_file_system.moodledata",
        "aws_efs_file_system",
        "moodledata",
        "aws",
        "eu-central-1",
        attributes={
            "storage_gb": 100,
            "lifecycle_policy": [{"transition_to_ia": "AFTER_30_DAYS"}],
        },
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("29.3320")
    assert result.line_items[0].unit_price == Decimal("0.36")
    assert result.line_items[0].monthly_cost == Decimal("28.80")
    assert result.line_items[1].unit_price == Decimal("0.0266")
    assert result.line_items[1].monthly_cost == Decimal("0.5320")


def test_efs_pricing_can_include_cross_az_transfer_estimate() -> None:
    resource = Resource(
        "aws_efs_file_system.shared",
        "aws_efs_file_system",
        "shared",
        "aws",
        "us-east-1",
        attributes={"tags": {"tfcost:inter_az_transfer_gb": "50"}},
    )
    result = price_resource(resource)

    transfer = result.line_items[1]
    assert transfer.label == "EFS cross-AZ data transfer (estimated 50 GB)"
    assert transfer.quantity == Decimal("50")
    assert transfer.unit_price == Decimal("0.02")
    assert transfer.monthly_cost == Decimal("1.00")


def test_rds_t4g_micro_uses_t4g_fallback_not_t3_medium() -> None:
    result = _priced_fixture()["aws_db_instance.mysql"]

    assert result.monthly_cost == Decimal("13.980")
    assert result.line_items[0].unit_price == Decimal("0.016")
    assert "RDS db.t4g.micro not in fallback table" not in result.assumptions


def test_rds_m6g_large_multi_az_uses_eu_central_1_rate() -> None:
    resource = Resource(
        "aws_db_instance.moodle_db",
        "aws_db_instance",
        "moodle_db",
        "aws",
        "eu-central-1",
        attributes={
            "engine": "mysql",
            "instance_class": "db.m6g.large",
            "multi_az": True,
            "allocated_storage": 100,
            "storage_type": "gp3",
        },
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("309.180")
    assert result.line_items[0].label == "RDS db.m6g.large (mysql  Multi-AZ)"
    assert result.line_items[0].unit_price == Decimal("0.386")
    assert result.line_items[0].monthly_cost == Decimal("281.780")
    assert result.line_items[1].unit_price == Decimal("0.274")
    assert result.line_items[1].monthly_cost == Decimal("27.400")
    assert "RDS db.m6g.large not in fallback table" not in result.assumptions


def test_rds_gp3_storage_uses_eu_central_1_single_az_rate() -> None:
    resource = Resource(
        "aws_db_instance.mysql",
        "aws_db_instance",
        "mysql",
        "aws",
        "eu-central-1",
        attributes={
            "engine": "mysql",
            "instance_class": "db.t4g.micro",
            "allocated_storage": 100,
            "storage_type": "gp3",
        },
    )
    result = price_resource(resource)

    assert result.line_items[1].unit_price == Decimal("0.137")
    assert result.line_items[1].monthly_cost == Decimal("13.700")


def test_rds_multi_az_replication_transfer_is_free_by_default() -> None:
    resource = Resource(
        "aws_db_instance.moodle_db",
        "aws_db_instance",
        "moodle_db",
        "aws",
        "eu-central-1",
        attributes={
            "engine": "mysql",
            "instance_class": "db.m6g.large",
            "multi_az": True,
            "allocated_storage": 100,
            "storage_type": "gp3",
        },
    )
    result = price_resource(resource)

    assert len(result.line_items) == 2
    assert "RDS Multi-AZ replication data transfer is free" in result.assumptions


def test_rds_pricing_can_include_ec2_cross_az_transfer_estimate() -> None:
    resource = Resource(
        "aws_db_instance.moodle_db",
        "aws_db_instance",
        "moodle_db",
        "aws",
        "eu-central-1",
        attributes={
            "engine": "mysql",
            "instance_class": "db.m6g.large",
            "multi_az": True,
            "allocated_storage": 100,
            "storage_type": "gp3",
            "tags": {"tfcost:inter_az_transfer_gb": "200"},
        },
    )
    result = price_resource(resource)

    transfer = result.line_items[2]
    assert result.monthly_cost == Decimal("311.180")
    assert transfer.label == "EC2/RDS cross-AZ data transfer (estimated 200 GB)"
    assert transfer.quantity == Decimal("200")
    assert transfer.unit_price == Decimal("0.01")
    assert transfer.monthly_cost == Decimal("2.00")


def test_eks_control_plane_pricing_is_static() -> None:
    result = _priced_fixture()["aws_eks_cluster.main"]

    assert result.monthly_cost == Decimal("73.00")
    assert result.annual_cost == Decimal("876.00")


def test_ec2_root_ebs_pricing_scales_with_instance_count() -> None:
    resource = Resource(
        "aws_instance.web",
        "aws_instance",
        "web",
        "aws",
        "us-east-1",
        attributes={
            "instance_type": "t3.micro",
            "count": 2,
            "root_block_device": [{"volume_type": "gp3", "volume_size": 30}],
        },
    )
    result = price_resource(resource)
    root_ebs = next(item for item in result.line_items if item.label.startswith("Root EBS"))

    assert root_ebs.label == "Root EBS (gp3, 30 GB) × 2"
    assert root_ebs.quantity == Decimal("60")
    assert root_ebs.monthly_cost == Decimal("4.80")


def test_ec2_t4g_medium_and_root_ebs_use_eu_central_1_rates() -> None:
    resource = Resource(
        "aws_instance.web_node",
        "aws_instance",
        "web_node",
        "aws",
        "eu-central-1",
        attributes={
            "instance_type": "t4g.medium",
            "count": 2,
            "root_block_device": [{"volume_type": "gp3", "volume_size": 30}],
        },
    )
    result = price_resource(resource)

    assert result.line_items[0].label == "EC2 instance (t4g.medium × 2)"
    assert result.line_items[0].unit_price == Decimal("0.0384")
    assert result.line_items[0].monthly_cost == Decimal("56.0640")
    root_ebs = next(item for item in result.line_items if item.label.startswith("Root EBS"))
    assert root_ebs.unit_price == Decimal("0.0952")
    assert root_ebs.quantity == Decimal("60")
    assert root_ebs.monthly_cost == Decimal("5.7120")


def test_ec2_t4g_medium_and_root_ebs_use_il_central_1_rates() -> None:
    resource = Resource(
        "aws_instance.web_node",
        "aws_instance",
        "web_node",
        "aws",
        "il-central-1",
        attributes={
            "instance_type": "t4g.medium",
            "count": 2,
            "root_block_device": [{"volume_type": "gp3", "volume_size": 30}],
        },
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("62.6920")
    assert result.line_items[0].unit_price == Decimal("0.0386")
    assert result.line_items[0].monthly_cost == Decimal("56.3560")
    root_ebs = next(item for item in result.line_items if item.label.startswith("Root EBS"))
    assert root_ebs.unit_price == Decimal("0.1056")
    assert root_ebs.quantity == Decimal("60")
    assert root_ebs.monthly_cost == Decimal("6.3360")


def test_ec2_uses_default_region_for_instance_and_root_ebs_when_api_falls_back(monkeypatch) -> None:
    from tfcost.pricing.aws import compute

    monkeypatch.setattr(
        compute,
        "get_ec2_price",
        lambda *_args, **_kwargs: {
            "pricePerUnit": "0.0336",
            "priceRegion": "us-east-1",
            "requestedRegion": "il-central-1",
        },
    )

    resource = Resource(
        "aws_instance.web_node",
        "aws_instance",
        "web_node",
        "aws",
        "il-central-1",
        attributes={
            "instance_type": "t4g.medium",
            "count": 2,
            "root_block_device": [{"volume_type": "gp3", "volume_size": 30}],
        },
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("53.8560")
    assert result.line_items[0].monthly_cost == Decimal("49.0560")
    root_ebs = next(item for item in result.line_items if item.label.startswith("Root EBS"))
    assert root_ebs.monthly_cost == Decimal("4.80")
    assert "EC2 price not fetched for region il-central-1; showing us-east-1 pricing" in result.assumptions


def test_autoscaling_group_uses_desired_capacity_for_compute_and_root_ebs() -> None:
    resource = Resource(
        "aws_autoscaling_group.moodle_asg",
        "aws_autoscaling_group",
        "moodle_asg",
        "aws",
        "us-east-1",
        attributes={
            "instance_type": "t3.micro",
            "desired_capacity": 2,
            "root_block_device": [{"volume_type": "gp3", "volume_size": 30}],
        },
    )
    result = price_resource(resource)

    assert result.line_items[0].label == "EC2 instance (t3.micro × 2)"
    assert result.line_items[0].quantity == Decimal("1460")
    root_ebs = next(item for item in result.line_items if item.label.startswith("Root EBS"))
    assert root_ebs.quantity == Decimal("60")


def test_autoscaling_group_without_instance_details_is_not_invented() -> None:
    resource = Resource(
        "aws_autoscaling_group.moodle_asg",
        "aws_autoscaling_group",
        "moodle_asg",
        "aws",
        "eu-central-1",
        attributes={"desired_capacity": 2},
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("0")
    assert result.line_items == []
    assert "launch template instance details were not resolved" in result.assumptions[0]


def test_alb_pricing_uses_default_lcu_assumption() -> None:
    result = _priced_fixture()["aws_lb.app"]

    assert result.monthly_cost == Decimal("22.2650")
    assert len(result.line_items) == 2
    assert result.line_items[0].label == "APPLICATION load balancer"
    assert result.line_items[0].unit_price == Decimal("0.0225")
    assert "LCU usage assumed at 1 LCU/hr" in result.assumptions[0]


def test_alb_pricing_uses_eu_central_1_rates() -> None:
    resource = Resource(
        "aws_lb.app",
        "aws_lb",
        "app",
        "aws",
        "eu-central-1",
        attributes={"load_balancer_type": "application"},
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("25.550")
    assert result.line_items[0].unit_price == Decimal("0.027")
    assert result.line_items[1].unit_price == Decimal("0.008")


def test_nat_gateway_pricing_uses_default_data_assumption() -> None:
    result = _priced_fixture()["aws_nat_gateway.main"]

    assert result.monthly_cost == Decimal("37.350")
    assert len(result.line_items) == 2
    assert result.line_items[1].quantity == Decimal("100")
    assert "NAT Gateway data processing assumed at 100 GB/month per NAT Gateway" in result.assumptions


def test_nat_gateway_pricing_uses_eu_central_1_rates() -> None:
    resource = Resource(
        "aws_nat_gateway.main",
        "aws_nat_gateway",
        "main",
        "aws",
        "eu-central-1",
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("43.160")
    assert result.line_items[0].unit_price == Decimal("0.052")
    assert result.line_items[0].monthly_cost == Decimal("37.960")
    assert result.line_items[1].unit_price == Decimal("0.052")
    assert result.line_items[1].monthly_cost == Decimal("5.200")


def test_nat_gateway_pricing_can_disable_data_processing_estimate() -> None:
    resource = Resource(
        "aws_nat_gateway.main",
        "aws_nat_gateway",
        "main",
        "aws",
        "eu-central-1",
        attributes={"data_processing_gb": 0},
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("37.960")
    assert len(result.line_items) == 1
    assert "NAT Gateway data processing estimated from data_processing_gb" in result.assumptions


def test_idle_eip_pricing_uses_idle_hourly_rate() -> None:
    result = _priced_fixture()["aws_eip.idle"]

    assert result.monthly_cost == Decimal("3.650")
    assert len(result.line_items) == 1
    assert result.line_items[0].label == "EIP (idle, not attached to running instance)"


def test_cloudfront_pricing_uses_default_traffic_assumptions() -> None:
    result = _priced_fixture()["aws_cloudfront_distribution.cdn"]

    assert result.monthly_cost == Decimal("97.040")
    assert len(result.line_items) == 2
    assert result.line_items[0].quantity == Decimal("1024")
    assert result.line_items[0].unit_price == Decimal("0.085")
    assert "CloudFront data transfer assumed at 1 TB/month" in result.assumptions
    assert "CloudFront HTTP/S requests assumed at 10M/month" in result.assumptions


def test_cloudfront_pricing_uses_traffic_estimates() -> None:
    resource = Resource(
        "aws_cloudfront_distribution.cdn",
        "aws_cloudfront_distribution",
        "cdn",
        "aws",
        "us-east-1",
        attributes={
            "data_transfer_gb": 500,
            "requests_m": 25,
        },
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("67.500")
    assert result.line_items[0].label == "Data transfer out (estimated 500 GB/month)"
    assert result.line_items[0].monthly_cost == Decimal("42.500")
    assert result.line_items[1].label == "HTTP/S requests (estimated 25M/month)"
    assert result.line_items[1].monthly_cost == Decimal("25.00")


def test_vpn_pricing_uses_default_data_assumption() -> None:
    result = _priced_fixture()["aws_vpn_connection.main"]

    assert result.monthly_cost == Decimal("45.50")
    assert len(result.line_items) == 2
    assert result.line_items[0].unit_price == Decimal("0.05")


def test_route53_zone_pricing_uses_default_query_assumption() -> None:
    result = _priced_fixture()["aws_route53_zone.public"]

    assert result.monthly_cost == Decimal("0.50")
    assert len(result.line_items) == 1
    assert "Route53 query costs not included unless route53_queries_m/dns_queries_m is provided" in result.assumptions


def test_route53_zone_pricing_can_include_query_estimate() -> None:
    resource = Resource(
        "aws_route53_zone.public",
        "aws_route53_zone",
        "public",
        "aws",
        "eu-central-1",
        attributes={"route53_queries_m": 1},
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("0.90")
    assert len(result.line_items) == 2
    assert result.line_items[1].label == "DNS queries (estimated 1M/month)"
    assert "Route53 queries estimated from route53_queries_m" in result.assumptions


def test_fixture_waf_pricing_counts_rules() -> None:
    result = _priced_fixture()["aws_wafv2_web_acl.main"]

    assert result.monthly_cost == Decimal("5.00")
    assert len(result.line_items) == 1


def test_elasticache_memcached_cluster_pricing_counts_nodes() -> None:
    result = _priced_fixture()["aws_elasticache_cluster.memcached"]

    assert result.monthly_cost == Decimal("24.820")
    assert len(result.line_items) == 1
    assert result.line_items[0].label == "ElastiCache cache.t3.micro × 2"


def test_elasticache_t4g_small_uses_eu_central_1_redis_rate() -> None:
    resource = Resource(
        "aws_elasticache_cluster.moodle_cache",
        "aws_elasticache_cluster",
        "moodle_cache",
        "aws",
        "eu-central-1",
        attributes={
            "engine": "redis",
            "node_type": "cache.t4g.small",
            "num_cache_nodes": 1,
        },
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("26.280")
    assert result.line_items[0].label == "ElastiCache cache.t4g.small × 1"
    assert result.line_items[0].unit_price == Decimal("0.036")
    assert "ElastiCache cache.t4g.small not in fallback table" not in result.assumptions


def test_elasticache_redis_replication_group_pricing_counts_replicas() -> None:
    result = _priced_fixture()["aws_elasticache_replication_group.redis"]

    assert result.monthly_cost == Decimal("49.640")
    assert len(result.line_items) == 1
    assert result.line_items[0].label == "ElastiCache cache.t3.small × 2"


def test_route53_record_and_acm_are_tracked_as_free_resources() -> None:
    for resource_type in (
        "aws_route53_record",
        "aws_acm_certificate",
        "aws_acm_certificate_validation",
        "aws_wafv2_web_acl_association",
        "aws_wafv2_ip_set",
        "aws_wafv2_regex_pattern_set",
    ):
        resource = Resource(f"{resource_type}.example", resource_type, "example", "aws", "us-east-1")
        result = price_resource(resource)

        assert result.unsupported is False
        assert result.monthly_cost == Decimal("0")


def test_waf_web_acl_pricing_uses_default_request_assumptions() -> None:
    resource = Resource(
        "aws_wafv2_web_acl.main",
        "aws_wafv2_web_acl",
        "main",
        "aws",
        "us-east-1",
        attributes={
            "rule": [
                {"name": "AWSManagedRulesCommonRuleSet"},
                {"name": "rate-limit"},
            ],
        },
    )
    result = price_resource(resource)

    assert result.unsupported is False
    assert result.monthly_cost == Decimal("5.00")
    assert result.annual_cost == Decimal("60.00")
    assert len(result.line_items) == 1
    assert result.line_items[0].label == "Web ACL"
    assert "AWS WAF request charges not included unless waf_requests_m is provided" in result.assumptions


def test_waf_web_acl_pricing_can_include_paid_rules_and_requests() -> None:
    resource = Resource(
        "aws_wafv2_web_acl.main",
        "aws_wafv2_web_acl",
        "main",
        "aws",
        "us-east-1",
        attributes={
            "waf_rules": 2,
            "waf_requests_m": 10,
        },
    )
    result = price_resource(resource)

    assert result.monthly_cost == Decimal("13.00")
    assert result.annual_cost == Decimal("156.00")
    assert len(result.line_items) == 3
    assert result.line_items[1].label == "Rules (estimated 2)"
    assert result.line_items[1].quantity == Decimal("2")
    assert result.line_items[2].label == "Web requests (estimated 10M/month)"
    assert result.line_items[2].unit_price == Decimal("0.60")
    assert "AWS WAF paid rule count estimated from waf_rules" in result.assumptions
    assert "AWS WAF requests estimated from waf_requests_m" in result.assumptions


def test_waf_rule_group_pricing_counts_contained_rules() -> None:
    resource = Resource(
        "aws_wafv2_rule_group.custom",
        "aws_wafv2_rule_group",
        "custom",
        "aws",
        "us-east-1",
        attributes={
            "rule": [
                {"name": "allow-health-checks"},
                {"name": "block-bad-paths"},
                {"name": "rate-limit"},
            ],
        },
    )
    result = price_resource(resource)

    assert result.unsupported is False
    assert result.monthly_cost == Decimal("3.00")
    assert result.line_items[0].label == "Rules in rule group (3)"


def test_unknown_resource_type_returns_unsupported_price_result() -> None:
    resource = Resource("aws_unknown.example", "aws_unknown", "example", "aws", "us-east-1")
    result = price_resource(resource)

    assert result.unsupported is True
    assert result.monthly_cost == Decimal("0")
    assert "pricing not yet supported" in result.assumptions[0]
