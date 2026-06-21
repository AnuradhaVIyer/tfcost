"""Rich terminal output renderer — sectioned, tabular, beautified."""

from decimal import Decimal

from rich import box
from rich.console import Console
from rich.rule import Rule
from rich.table import Table

from tfcost.compliance import COMPLIANCE_CHECKS
from tfcost.config import COPYRIGHT, DISCLAIMER
from tfcost.parser.resource_map import Resource
from tfcost.pricing.base import PriceResult
from tfcost.savings.reserved import get_savings_options
from tfcost.security.checks import Finding, Severity
from tfcost.suggestions.engine import Suggestion

console = Console()

# ── Colour maps ────────────────────────────────────────────────────────────

_ENV_COLOUR = {
    "production": "bold red",   "prod":        "bold red",
    "staging":    "yellow",     "stage":       "yellow",
    "dev":        "green",      "development": "green",
    "test":       "blue",       "qa":          "blue",
    "unknown":    "dim white",
}

_SEVERITY_COLOUR = {
    Severity.CRITICAL: "bold red",
    Severity.HIGH:     "red",
    Severity.MEDIUM:   "yellow",
    Severity.LOW:      "cyan",
    Severity.INFO:     "dim",
}

_SEVERITY_ICON = {
    Severity.CRITICAL: "!!",
    Severity.HIGH:     "!",
    Severity.MEDIUM:   "~",
    Severity.LOW:      "-",
    Severity.INFO:     "i",
}

_PRIORITY_COLOUR = {"HIGH": "red", "MEDIUM": "yellow", "LOW": "cyan"}

# Resource type → category label
_CATEGORY = {
    "aws_instance":                      "Compute",
    "aws_autoscaling_group":             "Compute",
    "aws_ecs_service":                   "Compute",
    "aws_eks_cluster":                   "Compute",
    "aws_eks_node_group":                "Compute",
    "aws_lambda_function":               "Compute",
    "aws_ecr_repository":                "Container",
    "aws_s3_bucket":                     "Storage",
    "aws_ebs_volume":                    "Storage",
    "aws_efs_file_system":               "Storage",
    "aws_nat_gateway":                   "Network",
    "aws_lb":                            "Network",
    "aws_alb":                           "Network",
    "aws_eip":                           "Network",
    "aws_cloudfront_distribution":       "Network",
    "aws_wafv2_web_acl":                 "Security",
    "aws_wafv2_web_acl_association":     "Security",
    "aws_wafv2_rule_group":              "Security",
    "aws_wafv2_ip_set":                  "Security",
    "aws_wafv2_regex_pattern_set":       "Security",
    "aws_waf_web_acl":                   "Security",
    "aws_wafregional_web_acl":           "Security",
    "aws_vpn_connection":                "Network",
    "aws_route53_zone":                  "Network",
    "aws_route53_record":                "Network",
    "aws_db_instance":                   "Database",
    "aws_rds_cluster":                   "Database",
    "aws_rds_cluster_instance":          "Database",
    "aws_dynamodb_table":                "Database",
    "aws_elasticache_cluster":           "Database",
    "aws_elasticache_replication_group": "Database",
    "aws_sqs_queue":                     "Messaging",
    "aws_sns_topic":                     "Messaging",
    "aws_kinesis_stream":                "Messaging",
    "aws_security_group":                "Security",
    "aws_kms_key":                       "Security",
    "aws_secretsmanager_secret":         "Security",
    "aws_cloudwatch_log_group":          "Monitoring",
    "aws_acm_certificate":               "Security",
    "aws_acm_certificate_validation":    "Security",
}

_CATEGORY_COLOUR = {
    "Compute":    "bright_blue",
    "Storage":    "bright_yellow",
    "Network":    "bright_cyan",
    "Database":   "bright_magenta",
    "Messaging":  "bright_green",
    "Container":  "bright_green",
    "Security":   "bright_red",
    "Monitoring": "white",
    "Other":      "dim",
}


# ── Main render ────────────────────────────────────────────────────────────

def render(
    path: str,
    resources: list[Resource],
    results: dict[str, PriceResult],
    findings: list[Finding],
    suggestions: list[Suggestion],
    show_savings: bool = True,
    show_compliance: bool = True,
    detailed: bool = False,
    environment: str = "unknown",
) -> None:

    env_col  = _ENV_COLOUR.get(environment.lower(), "cyan")
    env_tag  = f"[{env_col}]{environment.upper()}[/{env_col}]"
    total_mo = _total_monthly({k: v for k, v in results.items() if not v.unsupported})
    total_yr = _total_annual({k: v for k, v in results.items() if not v.unsupported})
    active_f = len([f for f in findings if not f.suppressed])
    unsupported = len([r for r in results.values() if r.unsupported])

    # ── Header ──────────────────────────────────────────────────────────────
    console.print()
    console.print(Rule(
        "[bold bright_cyan] tfcost [/bold bright_cyan]"
        "[dim] Terraform cost, security, and compliance report [/dim]",
        style="bright_cyan",
    ))
    findings_col = "red" if active_f else "green"
    unsup_col    = "yellow" if unsupported else "green"
    header = Table(box=box.SIMPLE_HEAVY, expand=True, pad_edge=False, show_header=False)
    header.add_column("Label", style="dim", width=14)
    header.add_column("Value")
    header.add_column("Label", style="dim", width=14)
    header.add_column("Value")
    header.add_row(
        "Path", f"[dim]{path}[/dim]",
        "Annual", f"[green]${total_yr:.2f}[/green]",
    )
    header.add_row(
        "Environment", env_tag,
        "Findings", f"[{findings_col}]{active_f}[/{findings_col}]",
    )
    header.add_row(
        "Monthly", f"[green]${total_mo:.2f}[/green]",
        "Unsupported", f"[{unsup_col}]{unsupported}[/{unsup_col}]",
    )
    console.print(header)

    section = 1

    # ── Section 1: Cost by resource ─────────────────────────────────────────
    _render_section(section, "Cost Estimate by Resource")
    section += 1
    _render_cost_table(resources, results)

    # ── Detailed cost sections ──────────────────────────────────────────────
    if detailed:
        _render_section(section, "Resource Line Items")
        section += 1
        _render_line_items(resources, results)

    if detailed and show_savings:
        _render_section(section, "Savings Opportunities")
        section += 1
        _render_savings(resources, results)

    # ── Section 4: Security ─────────────────────────────────────────────────
    _render_section(section, "Security Findings")
    section += 1
    _render_findings(findings, resources)

    # ── Section 5: Compliance ───────────────────────────────────────────────
    if show_compliance:
        title = "Compliance Failures" if not detailed else "Compliance Summary"
        _render_section(section, title)
        section += 1
        _render_compliance(findings, resources, failures_only=not detailed)

    if detailed:
        _render_section(section, "Optimisation Suggestions")
        section += 1
        _render_suggestions(suggestions)

        _render_section(section, "Assumptions")
        _render_assumptions(results)
    else:
        console.print("[dim]Run with --detailed to show line items, savings, suggestions, and assumptions.[/dim]")

    console.print()
    console.print(Rule(style="dim"))
    console.print(f"[dim]{DISCLAIMER}[/dim]")
    console.print(f"[dim]{COPYRIGHT}[/dim]")
    console.print()


# ── Section header ─────────────────────────────────────────────────────────

def _render_section(num: int, title: str) -> None:
    console.print()
    console.print(Rule(
        f"[bold white] {num}. {title} [/bold white]",
        style="bright_black",
    ))


def _empty(message: str, style: str = "dim") -> None:
    console.print(f"  [{style}]{message}[/{style}]")


# ── Section 1: Cost by resource ─────────────────────────────────────────────

def _render_cost_table(resources: list[Resource], results: dict[str, PriceResult]) -> None:
    supported = {k: v for k, v in results.items() if not v.unsupported and v.monthly_cost > 0}
    if not supported:
        _empty("No billable resources found.")
        return

    rows = _cost_rows_by_category(resources, results)
    category_resources: dict[str, list[tuple[str, str, str, Decimal]]] = {}
    for category, resource_id, configuration, region, monthly in rows:
        category_resources.setdefault(category, []).append((resource_id, configuration, region, monthly))

    table = Table(box=box.ROUNDED, show_footer=True, expand=True, pad_edge=False)
    table.add_column("Category",   style="bold", width=12)
    table.add_column("Resource",   style="cyan", ratio=3, overflow="fold")
    table.add_column("Configuration", style="dim", ratio=2, overflow="fold")
    table.add_column("Region",     style="dim", width=12)
    table.add_column("Monthly",    justify="right",
                     footer=f"[bold green]${_total_monthly(supported):.2f}[/bold green]")
    table.add_column("Annual",     justify="right",
                     footer=f"[bold green]${_total_annual(supported):.2f}[/bold green]")

    for cat in sorted(category_resources.keys()):
        col   = _CATEGORY_COLOUR.get(cat, "white")
        items = category_resources[cat]
        first = True
        for rid, configuration, region, monthly in sorted(items, key=lambda x: x[3], reverse=True):
            table.add_row(
                f"[{col}]{cat}[/{col}]" if first else "",
                rid,
                configuration,
                region,
                f"[green]${monthly:.2f}[/green]",
                f"[dim]${monthly * 12:.2f}[/dim]",
            )
            first = False

    console.print(table)

    # Unsupported summary
    unsupported = [r.id for r in resources if results.get(r.id) and results[r.id].unsupported]
    if unsupported:
        console.print(f"[dim]Not yet priced ({len(unsupported)}): {', '.join(unsupported)}[/dim]")


# ── Section 2: Line items ──────────────────────────────────────────────────

def _render_line_items(resources: list[Resource], results: dict[str, PriceResult]) -> None:
    rendered = False
    for resource in resources:
        result = results.get(resource.id)
        if not result or result.unsupported or not result.line_items:
            continue
        if result.monthly_cost == 0:
            continue

        table = Table(
            title=f"[cyan]{resource.id}[/cyan]  [dim]{result.pricing_model}  {result.region}[/dim]",
            box=box.ROUNDED,
            title_justify="left",
            expand=True,
            show_footer=True,
            pad_edge=False,
        )
        table.add_column("Component",  style="dim")
        table.add_column("Qty",        justify="right", style="dim")
        table.add_column("Unit",       style="dim")
        table.add_column("Unit price", justify="right", style="dim")
        table.add_column("Source",     style="dim")
        table.add_column("Monthly",    justify="right",
                         footer=f"[bold]${result.monthly_cost:.2f}[/bold]")

        for item in result.line_items:
            table.add_row(
                item.label,
                f"{item.quantity:.2f}",
                item.unit,
                f"${item.unit_price:.6f}",
                _line_item_source(item),
                f"[green]${item.monthly_cost:.2f}[/green]",
            )
        console.print(table)
        rendered = True

    if not rendered:
        _empty("No priced line items to show.")


# ── Section 3: Savings ─────────────────────────────────────────────────────

def _render_savings(resources: list[Resource], results: dict[str, PriceResult]) -> None:
    rows = []
    for resource in resources:
        result = results.get(resource.id)
        if not result or result.unsupported:
            continue
        options = get_savings_options(resource.type, result)
        if options:
            rows.append((resource.id, result.monthly_cost, options))

    if not rows:
        _empty("No reserved-instance savings opportunities found.")
        return

    table = Table(box=box.ROUNDED, expand=True, pad_edge=False)
    table.add_column("Resource",   style="cyan")
    table.add_column("On-demand",  justify="right")
    table.add_column("Option",     style="dim")
    table.add_column("Monthly",    justify="right")
    table.add_column("Saving",     justify="right", style="green")
    table.add_column("Upfront",    justify="right")
    table.add_column("Break-even", justify="right")

    for resource_id, ondemand, options in rows:
        first = True
        for opt in options:
            be      = f"{opt.breakeven_months}mo" if opt.breakeven_months else "—"
            upfront = f"${opt.upfront_cost:.0f}"  if opt.upfront_cost     else "—"
            table.add_row(
                resource_id if first else "",
                f"${ondemand:.2f}" if first else "",
                opt.label,
                f"${opt.monthly_cost:.2f}",
                f"save {opt.savings_pct:.0f}%",
                upfront,
                be,
            )
            first = False

    console.print(table)


# ── Section 4: Security ────────────────────────────────────────────────────

def _render_findings(findings: list[Finding], resources: list[Resource]) -> None:
    active        = [f for f in findings if not f.suppressed]
    if not active:
        _empty("No active security findings.", "green")
        return

    table = Table(box=box.ROUNDED, expand=True, pad_edge=False)
    table.add_column("Status",   width=12)
    table.add_column("Rule",     style="dim", width=8)
    table.add_column("Resource", style="cyan")
    table.add_column("Check")
    table.add_column("CIS",      style="dim", width=8)

    # Show FAIL rows for active findings
    for f in active:
        col  = _SEVERITY_COLOUR[f.severity]
        icon = _SEVERITY_ICON[f.severity]
        table.add_row(
            f"{icon} [{col}]FAIL[/{col}]",
            f.rule_id,
            f.resource_id,
            f.message,
            f.cis_reference or "—",
        )

    console.print(table)

    suppressed = [f for f in findings if f.suppressed]
    if suppressed:
        console.print(f"[dim]{len(suppressed)} finding(s) suppressed via tfcost:ignore[/dim]")

# ── Section 5: Compliance ──────────────────────────────────────────────────

def _render_compliance(
    findings: list[Finding],
    resources: list[Resource] | None = None,
    failures_only: bool = False,
) -> None:
    fired_rules   = {f.rule_id for f in findings if not f.suppressed}
    present_types = {r.type for r in resources} if resources else set()

    table = Table(box=box.ROUNDED, expand=True, pad_edge=False)
    table.add_column("Framework", style="dim", width=10)
    table.add_column("Control")
    table.add_column("Status",    width=12)
    table.add_column("Note",      style="dim")

    for framework, control, rtype, rule_id in COMPLIANCE_CHECKS:
        if rtype not in present_types:
            continue  # skip — not applicable
        failed = bool(rule_id and rule_id in fired_rules)
        if failures_only and not failed:
            continue
        if failed:
            status = "[red]FAIL[/red]"
            note   = f"See {rule_id} in Security section"
        else:
            status = "[green]PASS[/green]"
            note   = "No violation detected in Terraform files"

        table.add_row(framework, control, status, note)

    # Only print if there are rows
    applicable = [c for c in COMPLIANCE_CHECKS if c[2] in present_types]
    if not applicable:
        _empty("No applicable compliance checks for resources in this file.")
        return
    if failures_only and not table.rows:
        _empty("No failed compliance controls detected.", "green")
        return
    console.print(table)
    if not failures_only:
        console.print("[dim]PASS = no violation found in Terraform. Runtime config may differ.[/dim]")


# ── Section 6: Suggestions ─────────────────────────────────────────────────

def _render_suggestions(suggestions: list[Suggestion]) -> None:
    if not suggestions:
        _empty("No optimisation suggestions.")
        return

    table = Table(box=box.ROUNDED, expand=True, pad_edge=False)
    table.add_column("Priority", width=10)
    table.add_column("Resource", style="cyan")
    table.add_column("Category", style="dim", width=14)
    table.add_column("Suggestion")
    table.add_column("Est. saving", justify="right", style="green")

    for s in suggestions:
        col    = _PRIORITY_COLOUR[s.priority]
        saving = f"${s.estimated_saving:.2f}/mo" if s.estimated_saving else "—"
        table.add_row(
            f"[{col}]{s.priority}[/{col}]",
            s.resource_id,
            s.category,
            s.title,
            saving,
        )

    console.print(table)


# ── Section 7: Assumptions ─────────────────────────────────────────────────

def _render_assumptions(results: dict[str, PriceResult]) -> None:
    rows_by_assumption: dict[str, list[str]] = {}
    for rid, result in results.items():
        for a in result.assumptions:
            rows_by_assumption.setdefault(a, []).append(rid)

    if not rows_by_assumption:
        _empty("No assumptions made.")
        return

    table = Table(box=box.ROUNDED, expand=True, pad_edge=False)
    table.add_column("Resource", style="cyan")
    table.add_column("Assumption", style="dim")

    for assumption, resource_ids in rows_by_assumption.items():
        table.add_row(", ".join(resource_ids), assumption)

    console.print(table)


# ── Helpers ────────────────────────────────────────────────────────────────

def _total_monthly(results: dict[str, PriceResult]) -> Decimal:
    return sum(r.monthly_cost for r in results.values())


def _total_annual(results: dict[str, PriceResult]) -> Decimal:
    return sum(r.annual_cost for r in results.values())


def _line_item_source(item) -> str:
    source = getattr(item, "pricing_source", "unknown")
    region = getattr(item, "price_region", None)
    note = getattr(item, "pricing_note", None)
    parts = [source]
    if region:
        parts.append(region)
    if note:
        parts.append(note)
    return " / ".join(parts)


def _cost_rows_by_category(
    resources: list[Resource],
    results: dict[str, PriceResult],
) -> list[tuple[str, str, str, str, Decimal]]:
    rows: list[tuple[str, str, str, str, Decimal]] = []
    for resource in resources:
        result = results.get(resource.id)
        if not result or result.unsupported or result.monthly_cost == 0:
            continue

        rows.append((
            _CATEGORY.get(resource.type, "Other"),
            resource.id,
            _configuration_label(resource),
            result.region,
            result.monthly_cost,
        ))
    return rows


def _line_item_category(resource: Resource, label: str) -> str:
    normalized = label.lower()
    if "data transfer" in normalized or "cross-az" in normalized:
        return "Network"
    if (
        "storage" in normalized
        or "ebs" in normalized
        or resource.type in ("aws_s3_bucket", "aws_ebs_volume", "aws_efs_file_system")
    ):
        return "Storage"
    if "monitoring" in normalized or resource.type == "aws_cloudwatch_log_group":
        return "Monitoring"
    return _CATEGORY.get(resource.type, "Other")


def _native_configuration_label(resource: Resource, result: PriceResult) -> str:
    if resource.type != "aws_db_instance":
        return _configuration_label(resource)

    has_split_storage = any(
        _line_item_category(resource, item.label) == "Storage"
        for item in result.line_items
    )
    if not has_split_storage:
        return _configuration_label(resource)

    attrs = resource.attributes
    instance_class = _clean_label(attrs.get("instance_class"))
    engine = _clean_label(attrs.get("engine"))
    label = f"{engine} {instance_class}" if engine and instance_class else instance_class or engine or "RDS instance"
    if attrs.get("multi_az"):
        label = f"{label}, Multi-AZ"
    return label


def _configuration_label(resource: Resource) -> str:
    attrs = resource.attributes

    if resource.type == "aws_db_instance":
        instance_class = _clean_label(attrs.get("instance_class"))
        engine = _clean_label(attrs.get("engine"))
        storage = _clean_label(attrs.get("allocated_storage"))
        storage_type = _clean_label(attrs.get("storage_type"))
        parts = [engine or instance_class or "RDS instance"]
        if engine and instance_class:
            parts[0] = f"{engine} {instance_class}"
        if attrs.get("multi_az"):
            parts.append("Multi-AZ")
        if storage and storage_type:
            parts.append(f"{storage} GB {storage_type}")
        elif storage:
            parts.append(f"{storage} GB storage")
        return ", ".join(parts)

    if resource.type in ("aws_elasticache_cluster", "aws_elasticache_replication_group"):
        engine = _clean_label(attrs.get("engine")) or "cache"
        node_type = _clean_label(attrs.get("node_type")) or "cache.t3.micro"
        nodes = _elasticache_node_count(attrs)
        return f"{engine} {node_type} x {nodes}"

    if resource.type in ("aws_instance", "aws_eks_node_group", "aws_autoscaling_group"):
        instance_type = _first_label(attrs.get("instance_types")) or _clean_label(attrs.get("instance_type"))
        count = _node_count(attrs)
        root_ebs = _root_ebs_label(attrs)
        parts = []
        if instance_type and count:
            parts.append(f"{instance_type} x {count}")
        elif instance_type:
            parts.append(instance_type)
        else:
            parts.append(resource.type)
        if root_ebs:
            parts.append(root_ebs)
        return ", ".join(parts)

    if resource.type == "aws_s3_bucket":
        storage = _usage_value(attrs, "storage_gb", "100")
        source = "estimated" if "storage_gb" in attrs else "assumed"
        requests = []
        if "put_requests_k" in attrs:
            requests.append(f"{_clean_label(attrs.get('put_requests_k'))}K PUT")
        if "get_requests_k" in attrs:
            requests.append(f"{_clean_label(attrs.get('get_requests_k'))}K GET")
        suffix = f", {', '.join(requests)}" if requests else ", requests not included"
        return f"{storage} GB Standard {source}{suffix}"

    if resource.type == "aws_efs_file_system":
        storage = _usage_value(attrs, "storage_gb", "100")
        source = "estimated" if "storage_gb" in attrs else "assumed"
        return f"EFS Standard, {storage} GB {source}"

    if resource.type == "aws_nat_gateway":
        data_gb = _first_present(attrs, ("data_processing_gb", "nat_data_processing_gb", "tfcost_data_processing_gb"))
        if data_gb is not None:
            return f"NAT gateway, {data_gb} GB data processing"
        return "NAT gateway, 100 GB data processing assumed"

    if resource.type == "aws_cloudfront_distribution":
        transfer = _first_present(attrs, ("data_transfer_gb", "transfer_gb", "cloudfront_data_transfer_gb", "tfcost_data_transfer_gb"))
        requests = _first_present(attrs, ("requests_m", "requests_millions", "cloudfront_requests_m", "tfcost_requests_m"))
        transfer_label = f"{transfer} GB" if transfer is not None else "1 TB assumed"
        requests_label = f"{requests}M requests" if requests is not None else "10M requests assumed"
        return f"CloudFront, {transfer_label}, {requests_label}"

    if resource.type in ("aws_wafv2_web_acl", "aws_waf_web_acl", "aws_wafregional_web_acl"):
        paid_rules = _first_present(attrs, ("waf_rules", "paid_rules", "tfcost_waf_rules"))
        requests = _first_present(attrs, ("waf_requests_m", "requests_m", "tfcost_waf_requests_m"))
        if paid_rules is not None or requests is not None:
            return f"web ACL, {paid_rules or 0} paid rules, {requests or 0}M requests"
        rules = attrs.get("rule")
        if isinstance(rules, (list, dict)):
            return f"web ACL, {len(rules)} Terraform rules, paid rules not assumed"
        return "web ACL, ACL fee only"

    if resource.type in ("aws_lb", "aws_alb"):
        return _clean_label(attrs.get("load_balancer_type")) or "load balancer"

    return resource.type


def _clean_label(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, list):
        return _first_label(value)
    text = str(value).strip('"').strip("'")
    if not text or "${" in text or text.startswith("local.") or text.startswith("var."):
        return None
    return text


def _usage_value(attrs: dict, key: str, default: str) -> str:
    value = attrs.get(key)
    return str(value) if value not in (None, "") else default


def _first_present(attrs: dict, keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = attrs.get(key)
        if value not in (None, ""):
            return str(value)
    return None


def _first_label(value: object) -> str | None:
    if isinstance(value, list) and value:
        return _clean_label(value[0])
    return _clean_label(value)


def _node_count(attrs: dict) -> int | None:
    scaling = attrs.get("scaling_config")
    if isinstance(scaling, list) and scaling and isinstance(scaling[0], dict):
        desired = scaling[0].get("desired_size")
    elif isinstance(scaling, dict):
        desired = scaling.get("desired_size")
    else:
        desired = attrs.get("count")

    try:
        return int(desired) if desired is not None else None
    except (TypeError, ValueError):
        return None


def _root_ebs_label(attrs: dict) -> str | None:
    root_block = attrs.get("root_block_device")
    if isinstance(root_block, list) and root_block:
        root_block = root_block[0]
    if not isinstance(root_block, dict):
        return None

    size = _clean_label(root_block.get("volume_size"))
    volume_type = _clean_label(root_block.get("volume_type")) or "gp3"
    if size:
        return f"root EBS {size} GB {volume_type}"
    return f"root EBS {volume_type}"


def _elasticache_node_count(attrs: dict) -> int:
    try:
        num_nodes = int(attrs.get("num_cache_nodes", 1) or 1)
        num_groups = int(attrs.get("num_node_groups", 1) or 1)
        replicas = int(attrs.get("replicas_per_node_group", 0) or 0)
    except (TypeError, ValueError):
        return 1
    if num_groups > 1 or replicas > 0:
        return max(1, num_groups * (1 + replicas))
    return num_nodes
