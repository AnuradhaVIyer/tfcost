"""Compliance control mappings."""

from tfcost.compliance.cis import CHECKS as CIS_CHECKS
from tfcost.compliance.gdpr import CHECKS as GDPR_CHECKS
from tfcost.compliance.soc2 import CHECKS as SOC2_CHECKS

COMPLIANCE_CHECKS = [
    *CIS_CHECKS,
    *SOC2_CHECKS,
    *GDPR_CHECKS,
]
