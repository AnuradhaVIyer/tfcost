from decimal import Decimal
from pathlib import Path

from rich.console import Console

from tfcost.output import html_renderer, terminal
from tfcost.parser.hcl_reader import read_tf_directory
from tfcost.parser.resource_map import Resource, build_resource_map
from tfcost.pricing.aws import price_resource
from tfcost.pricing.base import PriceResult
from tfcost.security.checks import Finding, Severity, run_security_checks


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
    assert "Cost Estimate by Category" in output
    assert "Security Findings" in output
    assert "Compliance Failures" in output
    assert "Resource Line Items" not in output
    assert "Savings Opportunities" not in output
    assert "Assumptions" not in output
    assert "Free / $0 resources" not in output
    assert "aws_security_group.web" not in output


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
