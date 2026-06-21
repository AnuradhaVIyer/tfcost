"""AWS pricing dispatcher — routes each resource type to its pricer."""

from decimal import Decimal

from tfcost.parser.resource_map import Resource
from tfcost.pricing.aws.compute import EC2Pricer, ECSFargatePricer, EKSPricer, LambdaPricer
from tfcost.pricing.aws.database import AuroraPricer, DynamoDBPricer, ElastiCachePricer, RDSPricer
from tfcost.pricing.aws.network import (
    ALBPricer, CloudFrontPricer, EIPPricer,
    NATGatewayPricer, Route53Pricer, VPNPricer, WAFPricer, WAFRuleGroupPricer,
)
from tfcost.pricing.aws.storage import EBSPricer, ECRPricer, EFSPricer, S3Pricer
from tfcost.pricing.base import PriceResult, PricingProvider

_PRICERS: dict[str, PricingProvider] = {
    "aws_instance":                      EC2Pricer(),
    "aws_autoscaling_group":             EC2Pricer(),
    "aws_ecs_service":                   ECSFargatePricer(),
    "aws_eks_cluster":                   EKSPricer(),
    "aws_eks_node_group":                EC2Pricer(),
    "aws_lambda_function":               LambdaPricer(),
    "aws_lb":                            ALBPricer(),
    "aws_alb":                           ALBPricer(),
    "aws_s3_bucket":                     S3Pricer(),
    "aws_ebs_volume":                    EBSPricer(),
    "aws_efs_file_system":               EFSPricer(),
    "aws_ecr_repository":                ECRPricer(),
    "aws_nat_gateway":                   NATGatewayPricer(),
    "aws_eip":                           EIPPricer(),
    "aws_cloudfront_distribution":       CloudFrontPricer(),
    "aws_wafv2_web_acl":                 WAFPricer(),
    "aws_wafv2_rule_group":              WAFRuleGroupPricer(),
    "aws_waf_web_acl":                   WAFPricer(),
    "aws_wafregional_web_acl":           WAFPricer(),
    "aws_vpn_connection":                VPNPricer(),
    "aws_route53_zone":                  Route53Pricer(),
    "aws_db_instance":                   RDSPricer(),
    "aws_rds_cluster":                   AuroraPricer(),
    "aws_rds_cluster_instance":          RDSPricer(),
    "aws_dynamodb_table":                DynamoDBPricer(),
    "aws_elasticache_cluster":           ElastiCachePricer(),
    "aws_elasticache_replication_group": ElastiCachePricer(),
}


class _FreePricer(PricingProvider):
    """Zero-cost pricer for resources that are free but need security scanning."""
    def price(self, resource: Resource) -> PriceResult:
        return PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=resource.region,
    )


_PRICERS["aws_security_group"]      = _FreePricer()
_PRICERS["aws_security_group_rule"] = _FreePricer()
_PRICERS["aws_vpc_security_group_ingress_rule"] = _FreePricer()
_PRICERS["aws_vpc_security_group_egress_rule"]  = _FreePricer()
_PRICERS["aws_route53_record"] = _FreePricer()
_PRICERS["aws_acm_certificate"] = _FreePricer()
_PRICERS["aws_acm_certificate_validation"] = _FreePricer()
_PRICERS["aws_wafv2_web_acl_association"] = _FreePricer()
_PRICERS["aws_wafv2_ip_set"] = _FreePricer()
_PRICERS["aws_wafv2_regex_pattern_set"] = _FreePricer()


def price_resource(resource: Resource) -> PriceResult:
    """Route a resource to its pricer. Returns unsupported result if no pricer found."""
    pricer = _PRICERS.get(resource.type)
    if pricer is None:
        return PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=resource.region,
            unsupported=True,
            assumptions=[f"{resource.type} pricing not yet supported"],
        )
    return pricer.price(resource)
