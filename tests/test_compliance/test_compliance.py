from pathlib import Path

from rich.console import Console

from tfcost.compliance import CIS_CHECKS, COMPLIANCE_CHECKS, GDPR_CHECKS, SOC2_CHECKS
from tfcost.output import terminal
from tfcost.parser.hcl_reader import read_tf_directory
from tfcost.parser.resource_map import build_resource_map
from tfcost.security.checks import run_security_checks


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "compliance"


def test_compliance_registry_combines_all_frameworks() -> None:
    assert COMPLIANCE_CHECKS[: len(CIS_CHECKS)] == CIS_CHECKS
    assert all(check in COMPLIANCE_CHECKS for check in SOC2_CHECKS)
    assert all(check in COMPLIANCE_CHECKS for check in GDPR_CHECKS)


def test_failure_only_compliance_reports_failed_controls(monkeypatch, capsys) -> None:
    test_console = Console(force_terminal=False, color_system=None, width=120)
    monkeypatch.setattr(terminal, "console", test_console)

    resources = build_resource_map(read_tf_directory(FIXTURES / "rds_fail"))
    findings = run_security_checks(resources)

    terminal._render_compliance(findings, resources, failures_only=True)

    output = capsys.readouterr().out
    assert "RDS encryption at rest" in output
    assert "RDS not publicly accessible" in output
    assert "No failed compliance controls detected" not in output


def test_full_compliance_reports_pass_and_fail(monkeypatch, capsys) -> None:
    test_console = Console(force_terminal=False, color_system=None, width=120)
    monkeypatch.setattr(terminal, "console", test_console)

    resources = build_resource_map(read_tf_directory(FIXTURES / "rds_fail"))
    findings = run_security_checks(resources)

    terminal._render_compliance(findings, resources, failures_only=False)

    output = capsys.readouterr().out
    assert "FAIL" in output
    assert "PASS = no violation found in Terraform" in output


def test_failure_only_compliance_handles_non_applicable_resources(monkeypatch, capsys) -> None:
    test_console = Console(force_terminal=False, color_system=None, width=120)
    monkeypatch.setattr(terminal, "console", test_console)

    resources = build_resource_map(read_tf_directory(FIXTURES / "not_applicable"))

    terminal._render_compliance([], resources, failures_only=True)

    output = capsys.readouterr().out
    assert "No applicable compliance checks" in output
