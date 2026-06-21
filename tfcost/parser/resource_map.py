"""Maps raw parsed HCL blocks to internal Resource schema."""

from dataclasses import dataclass, field
from typing import Any

from tfcost.config import DEFAULT_REGION
from tfcost.parser.var_resolver import VarResolver


@dataclass
class Resource:
    """Normalised representation of a single Terraform resource."""
    id: str                            # "aws_instance.web"
    type: str                          # "aws_instance"
    name: str                          # "web"
    cloud: str                         # "aws"
    region: str                        # "us-east-1"
    attributes: dict[str, Any] = field(default_factory=dict)
    references: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)


# Supported resource types → cloud mapping
_CLOUD_PREFIX = {
    "aws_": "aws",
    "azurerm_": "azure",
    "google_": "gcp",
}

# AWS resources we price in Phase 1
SUPPORTED_RESOURCES: set[str] = {
    "aws_instance",
    "aws_autoscaling_group",
    "aws_eip",
    "aws_ecs_service",
    "aws_ecs_task_definition",
    "aws_eks_cluster",
    "aws_eks_node_group",
    "aws_lambda_function",
    "aws_lb", "aws_alb", "aws_elb",
    "aws_s3_bucket",
    "aws_ebs_volume",
    "aws_efs_file_system",
    "aws_ecr_repository",
    "aws_nat_gateway",
    "aws_cloudfront_distribution",
    "aws_wafv2_web_acl",
    "aws_wafv2_web_acl_association",
    "aws_wafv2_rule_group",
    "aws_wafv2_ip_set",
    "aws_wafv2_regex_pattern_set",
    "aws_waf_web_acl",
    "aws_wafregional_web_acl",
    "aws_vpn_connection",
    "aws_route53_zone",
    "aws_route53_record",
    "aws_acm_certificate",
    "aws_acm_certificate_validation",
    "aws_db_instance",
    "aws_rds_cluster",
    "aws_rds_cluster_instance",
    "aws_dynamodb_table",
    "aws_elasticache_cluster",
    "aws_elasticache_replication_group",
    "aws_redshift_cluster",
    "aws_sqs_queue",
    "aws_sns_topic",
    "aws_kinesis_stream",
    "aws_cloudwatch_log_group",
    "aws_kms_key",
    "aws_secretsmanager_secret",
    "aws_security_group",
    "aws_security_group_rule",
    "aws_vpc_security_group_ingress_rule",
    "aws_vpc_security_group_egress_rule",
}


def build_resource_map(
    parsed: dict[str, Any],
    region: str = DEFAULT_REGION,
) -> list[Resource]:
    """
    Convert parsed HCL dict into a list of Resource objects.
    Resolves variables. Skips unsupported resource types.
    """
    root_parsed = dict(parsed)
    root_parsed["variables"] = parsed.get("root_variables", parsed.get("variables", {}))
    root_resolver = VarResolver(root_parsed)
    provider_region = _provider_region(parsed, root_resolver) or region
    resources: list[Resource] = []
    module_resolvers = _module_resolvers(parsed, root_resolver)

    for resource_id, block in parsed.get("resources", {}).items():
        rtype: str = block["type"]
        rname: str = block["name"]
        attrs: dict[str, Any] = block.get("attrs", {})

        if rtype not in SUPPORTED_RESOURCES:
            continue

        cloud = _detect_cloud(rtype)
        resolver = module_resolvers.get(block.get("module"), root_resolver)
        resolved_attrs = resolver.resolve(attrs, resource_id)

        # Region: check provider block or attribute, fall back to default
        res_region = (
            resolved_attrs.get("region")
            or resolved_attrs.get("availability_zone", "")[:9]  # e.g. us-east-1a → us-east-1
            or _provider_alias_region(parsed, resolved_attrs.get("provider"), resolver)
            or provider_region
        )

        # Collect cross-resource references (e.g. task_definition = aws_ecs_task_definition.x.arn)
        refs = _extract_references(attrs)

        resources.append(Resource(
            id=resource_id,
            type=rtype,
            name=rname,
            cloud=cloud,
            region=res_region,
            attributes=resolved_attrs,
            references=refs,
            assumptions=list(resolver.assumptions),
        ))
        resolver.assumptions.clear()

    for resource_id, block in parsed.get("state_resources", {}).items():
        rtype = block.get("type")
        if rtype not in SUPPORTED_RESOURCES or resource_id in parsed.get("resources", {}):
            continue

        attrs = block.get("attrs", {})
        resolved_attrs = root_resolver.resolve(attrs, resource_id)
        res_region = (
            resolved_attrs.get("region")
            or resolved_attrs.get("availability_zone", "")[:9]
            or _provider_alias_region(parsed, resolved_attrs.get("provider"), root_resolver)
            or provider_region
        )
        resources.append(Resource(
            id=resource_id,
            type=rtype,
            name=block.get("name", ""),
            cloud=_detect_cloud(rtype),
            region=res_region,
            attributes=resolved_attrs,
            references=_extract_references(attrs),
            assumptions=list(root_resolver.assumptions),
        ))
        root_resolver.assumptions.clear()

    return resources


def _detect_cloud(rtype: str) -> str:
    for prefix, cloud in _CLOUD_PREFIX.items():
        if rtype.startswith(prefix):
            return cloud
    return "unknown"


def _module_resolvers(
    parsed: dict[str, Any],
    root_resolver: VarResolver,
) -> dict[str, VarResolver]:
    resolvers: dict[str, VarResolver] = {}
    for module_name, values in parsed.get("module_var_values", {}).items():
        module = parsed.get("modules", {}).get(module_name, {})
        caller_dir = str(module.get("caller_dir", ""))
        caller_parsed = dict(parsed)
        caller_parsed["variables"] = parsed.get("variables_by_dir", {}).get(
            caller_dir,
            parsed.get("root_variables", parsed.get("variables", {})),
        )
        caller_parsed["var_values"] = parsed.get("var_values_by_dir", {}).get(
            caller_dir,
            parsed.get("var_values", {}),
        )
        caller_resolver = VarResolver(caller_parsed)

        module_parsed = dict(parsed)
        module_parsed["variables"] = parsed.get("module_variables", {}).get(
            module_name,
            parsed.get("variables", {}),
        )
        module_parsed["var_values"] = caller_resolver.resolve(values, f"module.{module_name}")
        resolvers[module_name] = VarResolver(module_parsed)
    root_resolver.assumptions.clear()
    return resolvers


def _provider_region(parsed: dict[str, Any], resolver: VarResolver) -> str | None:
    provider = parsed.get("providers", {}).get("aws", {})
    if not isinstance(provider, dict):
        return None
    region = provider.get("region")
    if not region:
        return None
    resolved = resolver.resolve(region, "provider.aws")
    return resolved if isinstance(resolved, str) else None


def _provider_alias_region(
    parsed: dict[str, Any],
    provider_ref: Any,
    resolver: VarResolver,
) -> str | None:
    if not isinstance(provider_ref, str):
        return None

    ref = provider_ref.strip('"').strip("'")
    if ref.startswith("${") and ref.endswith("}"):
        ref = ref[2:-1]

    provider = parsed.get("providers", {}).get(ref)
    if not isinstance(provider, dict):
        return None

    region = provider.get("region")
    if not region:
        return None

    resolved = resolver.resolve(region, f"provider.{ref}")
    return resolved if isinstance(resolved, str) else None


def _extract_references(attrs: dict[str, Any]) -> list[str]:
    """Find values that look like Terraform resource references."""
    refs: list[str] = []
    for value in attrs.values():
        if isinstance(value, str) and "." in value:
            # e.g. aws_ecs_task_definition.api.arn
            parts = value.split(".")
            if len(parts) >= 2 and parts[0] in SUPPORTED_RESOURCES:
                refs.append(f"{parts[0]}.{parts[1]}")
    return refs
