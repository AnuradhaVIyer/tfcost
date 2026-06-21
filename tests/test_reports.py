from decimal import Decimal
from pathlib import Path

from rich.console import Console

from tfcost.output import html_renderer, terminal
from tfcost.parser.hcl_reader import read_tf_directory
from tfcost.parser.resource_map import Resource, build_resource_map
from tfcost.pricing.aws import price_resource
from tfcost.pricing.base import LineItem
from tfcost.pricing.base import PriceResult
from tfcost.security.checks import Finding, Severity


def test_provider_alias_regions_are_resolved(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        """
provider "aws" {
  region = "us-east-1"
}

resource "aws_s3_bucket" "assets_use1" {
  bucket = "company-dev-assets-use1"
}

provider "aws" {
  alias  = "euc1"
  region = "eu-central-1"
}

resource "aws_s3_bucket" "assets_euc1" {
  provider = aws.euc1
  bucket   = "company-dev-assets-euc1"
}
""",
        encoding="utf-8",
    )

    resources = build_resource_map(read_tf_directory(tmp_path))
    regions = {resource.id: resource.region for resource in resources}

    assert regions["aws_s3_bucket.assets_use1"] == "us-east-1"
    assert regions["aws_s3_bucket.assets_euc1"] == "eu-central-1"


def test_terminal_default_is_compact_and_hides_free_resources(monkeypatch, capsys) -> None:
    test_console = Console(force_terminal=False, color_system=None, width=120)
    monkeypatch.setattr(terminal, "console", test_console)

    resources = [
        Resource("aws_instance.web", "aws_instance", "web", "aws", "us-east-1"),
        Resource("aws_security_group.web", "aws_security_group", "web", "aws", "us-east-1"),
    ]
    results = {
        "aws_instance.web": PriceResult(
            resource_id="aws_instance.web",
            monthly_cost=Decimal("10"),
            annual_cost=Decimal("120"),
            region="us-east-1",
        ),
        "aws_security_group.web": PriceResult(
            resource_id="aws_security_group.web",
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region="us-east-1",
        ),
    }

    terminal.render(
        "fixture",
        resources,
        results,
        findings=[],
        suggestions=[],
        show_compliance=True,
        detailed=False,
        environment="dev",
    )

    output = capsys.readouterr().out
    assert "Cost Estimate by Resource" in output
    assert "Security Findings" in output
    assert "Compliance Failures" in output
    assert "Resource Line Items" not in output
    assert "Savings Opportunities" not in output
    assert "Assumptions" not in output
    assert "Free / $0 resources" not in output
    assert "aws_security_group.web" not in output


def test_terminal_compact_shows_database_storage_and_cache_configuration(
    monkeypatch,
    capsys,
) -> None:
    test_console = Console(force_terminal=False, color_system=None, width=160)
    monkeypatch.setattr(terminal, "console", test_console)

    resources = [
        Resource(
            "aws_db_instance.mysql",
            "aws_db_instance",
            "mysql",
            "aws",
            "eu-central-1",
            {
                "engine": "mysql",
                "instance_class": "db.t4g.micro",
                "allocated_storage": 100,
                "storage_type": "gp3",
            },
        ),
        Resource(
            "aws_elasticache_replication_group.redis",
            "aws_elasticache_replication_group",
            "redis",
            "aws",
            "eu-central-1",
            {
                "engine": "redis",
                "node_type": "cache.t3.small",
                "num_node_groups": 1,
                "replicas_per_node_group": 1,
            },
        ),
    ]
    results = {resource.id: price_resource(resource) for resource in resources}

    terminal.render(
        "fixture",
        resources,
        results,
        findings=[],
        suggestions=[],
        show_compliance=True,
        detailed=False,
        environment="dev",
    )

    output = capsys.readouterr().out
    assert "Configuration" in output
    assert terminal._configuration_label(resources[0]) == "mysql db.t4g.micro, 100 GB gp3"
    assert terminal._configuration_label(resources[1]) == "redis cache.t3.small x 2"


def test_terminal_cost_table_shows_resource_totals_not_split_line_items() -> None:
    rds = Resource(
        "aws_db_instance.mysql",
        "aws_db_instance",
        "mysql",
        "aws",
        "eu-central-1",
        {
            "engine": "mysql",
            "instance_class": "db.t4g.micro",
            "allocated_storage": 100,
            "storage_type": "gp3",
        },
    )
    ec2 = Resource("aws_instance.web", "aws_instance", "web", "aws", "eu-central-1")
    results = {
        rds.id: price_resource(rds),
        ec2.id: PriceResult(
            resource_id=ec2.id,
            monthly_cost=Decimal("12"),
            annual_cost=Decimal("144"),
            region="eu-central-1",
            line_items=[
                LineItem(
                    "EC2 instance (t3.micro x 1)",
                    "hrs",
                    Decimal("730"),
                    Decimal("0.012"),
                    Decimal("8.76"),
                ),
                LineItem(
                    "Root EBS (gp3, 30 GB)",
                    "GB-mo",
                    Decimal("30"),
                    Decimal("0.08"),
                    Decimal("2.40"),
                ),
            ],
        ),
    }

    rows = terminal._cost_rows_by_category([rds, ec2], results)
    row_keys = {(category, resource_id, configuration) for category, resource_id, configuration, _, _ in rows}
    row_map = {
        (category, resource_id, configuration): monthly
        for category, resource_id, configuration, _, monthly in rows
    }

    assert row_keys == {
        ("Database", rds.id, "mysql db.t4g.micro, 100 GB gp3"),
        ("Compute", ec2.id, "aws_instance"),
    }
    assert row_map[("Database", rds.id, "mysql db.t4g.micro, 100 GB gp3")] == results[rds.id].monthly_cost
    assert row_map[("Compute", ec2.id, "aws_instance")] == Decimal("12")


def test_terminal_cost_table_rolls_rds_storage_and_transfer_into_resource_total() -> None:
    rds = Resource(
        "aws_db_instance.mysql",
        "aws_db_instance",
        "mysql",
        "aws",
        "eu-central-1",
        {
            "engine": "mysql",
            "instance_class": "db.m6g.large",
            "multi_az": True,
            "allocated_storage": 100,
            "storage_type": "gp3",
            "inter_az_transfer_gb": 50,
        },
    )
    result = price_resource(rds)

    rows = terminal._cost_rows_by_category([rds], {rds.id: result})
    row_map = {
        (category, resource_id, configuration): monthly
        for category, resource_id, configuration, _, monthly in rows
    }

    assert row_map == {
        ("Database", rds.id, "mysql db.m6g.large, Multi-AZ, 100 GB gp3"): Decimal("309.680")
    }


def test_terminal_cost_categories_keep_alb_lcu_with_network_total() -> None:
    alb = Resource(
        "aws_lb.app",
        "aws_lb",
        "app",
        "aws",
        "eu-central-1",
        {"load_balancer_type": "application"},
    )
    result = price_resource(alb)

    rows = terminal._cost_rows_by_category([alb], {alb.id: result})

    assert rows == [
        ("Network", alb.id, "application", "eu-central-1", Decimal("25.550"))
    ]


def test_terminal_detailed_shows_detail_sections(monkeypatch, capsys) -> None:
    test_console = Console(force_terminal=False, color_system=None, width=120)
    monkeypatch.setattr(terminal, "console", test_console)

    resource = Resource("aws_s3_bucket.assets", "aws_s3_bucket", "assets", "aws", "us-east-1")
    result = price_resource(resource)

    terminal.render(
        "fixture",
        [resource],
        {resource.id: result},
        findings=[],
        suggestions=[],
        show_compliance=True,
        detailed=True,
        environment="dev",
    )

    output = capsys.readouterr().out
    assert "Resource Line Items" in output
    assert "Savings Opportunities" in output
    assert "Compliance Summary" in output
    assert "Assumptions" in output


def test_html_default_hides_detail_sections_and_free_notes(tmp_path: Path) -> None:
    resources = [
        Resource("aws_instance.web", "aws_instance", "web", "aws", "us-east-1"),
        Resource("aws_security_group.web", "aws_security_group", "web", "aws", "us-east-1"),
    ]
    results = {
        "aws_instance.web": PriceResult(
            resource_id="aws_instance.web",
            monthly_cost=Decimal("10"),
            annual_cost=Decimal("120"),
            region="us-east-1",
        ),
        "aws_security_group.web": PriceResult(
            resource_id="aws_security_group.web",
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region="us-east-1",
        ),
    }

    out_file = html_renderer.render(
        "fixture",
        resources,
        results,
        findings=[],
        suggestions=[],
        show_compliance=True,
        detailed=False,
        output_dir=tmp_path,
    )
    html = out_file.read_text(encoding="utf-8")

    assert "Cost Estimate" in html
    assert "Compliance Summary" in html
    assert "Savings Opportunities" not in html
    assert "Assumptions Made" not in html
    assert "free resource" not in html
    assert "aws_security_group.web" not in html


def test_html_detailed_shows_database_storage_and_cache_line_items(tmp_path: Path) -> None:
    resources = [
        Resource(
            "aws_db_instance.mysql",
            "aws_db_instance",
            "mysql",
            "aws",
            "eu-central-1",
            {
                "engine": "mysql",
                "instance_class": "db.t4g.micro",
                "allocated_storage": 100,
                "storage_type": "gp3",
            },
        ),
        Resource(
            "aws_elasticache_cluster.memcached",
            "aws_elasticache_cluster",
            "memcached",
            "aws",
            "eu-central-1",
            {
                "engine": "memcached",
                "node_type": "cache.t3.micro",
                "num_cache_nodes": 2,
            },
        ),
    ]
    results = {resource.id: price_resource(resource) for resource in resources}

    out_file = html_renderer.render(
        "fixture",
        resources,
        results,
        findings=[],
        suggestions=[],
        show_compliance=True,
        detailed=True,
        output_dir=tmp_path,
    )
    html = out_file.read_text(encoding="utf-8")

    assert "Resource Line Items" in html
    assert "Storage (gp3, 100 GB)" in html
    assert "ElastiCache cache.t3.micro × 2" in html


def test_html_configuration_labels_are_billable_configuration() -> None:
    assert (
        html_renderer._configuration_label(
            Resource(
                "aws_eks_cluster.main",
                "aws_eks_cluster",
                "main",
                "aws",
                "eu-central-1",
                {"name": "${local.name_prefix}", "version": "1.30"},
            )
        )
        == "control plane v1.30"
    )
    assert (
        html_renderer._configuration_label(
            Resource(
                "aws_db_instance.mysql",
                "aws_db_instance",
                "mysql",
                "aws",
                "eu-central-1",
                {
                    "engine": "mysql",
                    "instance_class": "db.t4g.micro",
                    "allocated_storage": 20,
                    "storage_type": "gp2",
                },
            )
        )
        == "mysql db.t4g.micro, 20 GB gp2"
    )
    assert (
        html_renderer._configuration_label(
            Resource(
                "aws_elasticache_replication_group.redis",
                "aws_elasticache_replication_group",
                "redis",
                "aws",
                "eu-central-1",
                {
                    "engine": "redis",
                    "node_type": "cache.t3.small",
                    "num_node_groups": 1,
                    "replicas_per_node_group": 1,
                },
            )
        )
        == "redis cache.t3.small x 2"
    )


def test_compliance_failure_only_mode_shows_only_failed_controls(monkeypatch, capsys) -> None:
    test_console = Console(force_terminal=False, color_system=None, width=120)
    monkeypatch.setattr(terminal, "console", test_console)

    resources = [
        Resource("aws_db_instance.mysql", "aws_db_instance", "mysql", "aws", "us-east-1")
    ]
    finding = Finding(
        rule_id="SEC007",
        rule_name="RDS publicly accessible",
        severity=Severity.CRITICAL,
        resource_id="aws_db_instance.mysql",
        message="RDS instance is publicly accessible.",
        cis_reference="2.3.2",
    )

    terminal._render_compliance([finding], resources, failures_only=True)

    output = capsys.readouterr().out
    assert "RDS not publicly accessible" in output
    assert "RDS encryption at rest" not in output
