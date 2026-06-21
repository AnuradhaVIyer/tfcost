from pathlib import Path

from tfcost.parser.hcl_reader import read_tf_directory
from tfcost.parser.resource_map import Resource, build_resource_map
from tfcost.security.checks import Severity, run_security_checks


FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "security"


def test_security_checks_detect_insecure_security_group_and_rds() -> None:
    resources = build_resource_map(read_tf_directory(FIXTURES / "insecure"))
    findings = run_security_checks(resources)
    by_rule = {finding.rule_id: finding for finding in findings}

    assert by_rule["SEC002"].resource_id == "aws_security_group.web"
    assert by_rule["SEC002"].severity == Severity.HIGH
    assert by_rule["SEC006"].resource_id == "aws_db_instance.mysql"
    assert by_rule["SEC007"].severity == Severity.CRITICAL
    assert by_rule["SEC008"].resource_id == "aws_db_instance.mysql"


def test_security_findings_are_sorted_by_severity() -> None:
    resources = build_resource_map(read_tf_directory(FIXTURES / "insecure"))
    findings = run_security_checks(resources)

    severities = [finding.severity for finding in findings if not finding.suppressed]
    assert severities[0] == Severity.CRITICAL
    assert severities[-1] == Severity.MEDIUM


def test_secure_resources_do_not_emit_findings() -> None:
    resources = build_resource_map(read_tf_directory(FIXTURES / "secure"))
    findings = run_security_checks(resources)

    assert findings == []


def test_security_rule_messages_load_as_utf8() -> None:
    resources = [
        Resource(
            id="aws_eip.idle",
            type="aws_eip",
            name="idle",
            cloud="aws",
            region="us-east-1",
            attributes={},
        )
    ]

    finding = run_security_checks(resources)[0]

    assert finding.rule_id == "SEC010"
    assert finding.message == "Elastic IP is not attached to any resource — incurring charges ($3.65/month)."
    assert "â" not in finding.message
