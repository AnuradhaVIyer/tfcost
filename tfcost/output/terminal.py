"""Rich terminal output renderer — sectioned, tabular, beautified."""

from decimal import Decimal

from rich import box
from rich.columns import Columns
from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table
from rich.text import Text

from tfcost.config import DISCLAIMER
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
    Severity.CRITICAL: "🔴",
    Severity.HIGH:     "🟠",
    Severity.MEDIUM:   "🟡",
    Severity.LOW:      "🔵",
    Severity.INFO:     "⚪",
}

_PRIORITY_COLOUR  = {"HIGH": "red", "MEDIUM": "yellow", "LOW": "cyan"}
_PRIORITY_ICON    = {"HIGH": "⬆", "MEDIUM": "➡", "LOW": "⬇"}

# Resource type → category label
_CATEGORY = {
    "aws_instance":                      "Compute",
    "aws_autoscaling_group":             "Compute",
    "aws_ecs_service":                   "Compute",
    "aws_eks_cluster":                   "Compute",
    "aws_eks_node_group":                "Compute",
    "aws_lambda_function":               "Compute",
    "aws_s3_bucket":                     "Storage",
    "aws_ebs_volume":                    "Storage",
    "aws_efs_file_system":               "Storage",
    "aws_nat_gateway":                   "Network",
    "aws_lb":                            "Network",
    "aws_alb":                           "Network",
    "aws_eip":                           "Network",
    "aws_cloudfront_distribution":       "Network",
    "aws_vpn_connection":                "Network",
    "aws_route53_zone":                  "Network",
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
}

_CATEGORY_COLOUR = {
    "Compute":    "bright_blue",
    "Storage":    "bright_yellow",
    "Network":    "bright_cyan",
    "Database":   "bright_magenta",
    "Messaging":  "bright_green",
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
    environment: str = "unknown",
) -> None:

    env_col  = _ENV_COLOUR.get(environment.lower(), "cyan")
    env_tag  = f"[{env_col}]{environment.upper()}[/{env_col}]"
    total_mo = _total_monthly({k: v for k, v in results.items() if not v.unsupported})
    active_f = len([f for f in findings if not f.suppressed])

    # ── Header ──────────────────────────────────────────────────────────────
    console.print()
    console.print(Panel(
        f"  [bold white]tfcost[/bold white]   "
        f"[dim]path:[/dim] {path}   "
        f"[dim]cloud:[/dim] AWS   "
        f"[dim]env:[/dim] {env_tag}   "
        f"[dim]est. monthly:[/dim] [bold green]${total_mo:.2f}[/bold green]   "
        f"[dim]findings:[/dim] {'[red]' + str(active_f) + '[/red]' if active_f else '[green]0[/green]'}",
        box=box.DOUBLE_EDGE,
        style="bold",
        expand=True,
    ))

    # ── Section 1: Cost by category ─────────────────────────────────────────
    _render_section("1", "COST ESTIMATE BY CATEGORY")
    _render_cost_table(resources, results)

    # ── Section 2: Line item detail ─────────────────────────────────────────
    _render_section("2", "RESOURCE LINE ITEMS")
    _render_line_items(resources, results)

    # ── Section 3: Savings ──────────────────────────────────────────────────
    if show_savings:
        _render_section("3", "SAVINGS OPPORTUNITIES")
        _render_savings(resources, results)

    # ── Section 4: Security ─────────────────────────────────────────────────
    _render_section("4", "SECURITY FINDINGS")
    _render_findings(findings)

    # ── Section 5: Compliance ───────────────────────────────────────────────
    _render_section("5", "COMPLIANCE SUMMARY")
    _render_compliance(findings, resources)

    # ── Section 6: Suggestions ──────────────────────────────────────────────
    _render_section("6", "OPTIMISATION SUGGESTIONS")
    _render_suggestions(suggestions)

    # ── Section 7: Assumptions ──────────────────────────────────────────────
    _render_section("7", "ASSUMPTIONS")
    _render_assumptions(results)

    console.print()
    console.print(Rule(style="dim"))
    console.print(f"[dim]{DISCLAIMER}[/dim]")
    console.print()


# ── Section header ─────────────────────────────────────────────────────────

def _render_section(num: str, title: str) -> None:
    console.print()
    console.print(Rule(
        f"[bold white] {num}. {title} [/bold white]",
        style="bright_black",
    ))


# ── Section 1: Cost by category ────────────────────────────────────────────

def _render_cost_table(resources: list[Resource], results: dict[str, PriceResult]) -> None:
    supported = {k: v for k, v in results.items() if not v.unsupported and v.monthly_cost > 0}
    if not supported:
        console.print("[dim]  No billable resources found.[/dim]")
        return

    # Group by category
    category_totals: dict[str, Decimal] = {}
    category_resources: dict[str, list[tuple[str, PriceResult]]] = {}

    for resource in resources:
        result = results.get(resource.id)
        if not result or result.unsupported or result.monthly_cost == 0:
            continue
        cat = _CATEGORY.get(resource.type, "Other")
        category_totals[cat]    = category_totals.get(cat, Decimal("0")) + result.monthly_cost
        category_resources.setdefault(cat, []).append((resource.id, result))

    table = Table(box=box.SIMPLE_HEAVY, show_footer=True, expand=True)
    table.add_column("Category",   style="bold", width=14)
    table.add_column("Resource",   style="cyan")
    table.add_column("Type",       style="dim")
    table.add_column("Region",     style="dim", width=12)
    table.add_column("Monthly",    justify="right",
                     footer=f"[bold green]${_total_monthly(supported):.2f}[/bold green]")
    table.add_column("Annual",     justify="right",
                     footer=f"[bold green]${_total_annual(supported):.2f}[/bold green]")

    for cat in sorted(category_resources.keys()):
        col   = _CATEGORY_COLOUR.get(cat, "white")
        items = category_resources[cat]
        first = True
        for rid, result in sorted(items, key=lambda x: x[1].monthly_cost, reverse=True):
            rtype = rid.split(".")[0]
            table.add_row(
                f"[{col}]{cat}[/{col}]" if first else "",
                rid,
                f"[dim]{rtype}[/dim]",
                result.region,
                f"[green]${result.monthly_cost:.2f}[/green]",
                f"[dim]${result.annual_cost:.2f}[/dim]",
            )
            first = False

    console.print(table)

    # Free / unsupported summary
    free = [r.id for r in resources if results.get(r.id) and not results[r.id].unsupported and results[r.id].monthly_cost == 0]
    unsupported = [r.id for r in resources if results.get(r.id) and results[r.id].unsupported]
    if free:
        console.print(f"  [dim]Free / $0 resources ({len(free)}): {', '.join(free)}[/dim]")
    if unsupported:
        console.print(f"  [dim]Not yet priced ({len(unsupported)}): {', '.join(unsupported)}[/dim]")


# ── Section 2: Line items ──────────────────────────────────────────────────

def _render_line_items(resources: list[Resource], results: dict[str, PriceResult]) -> None:
    for resource in resources:
        result = results.get(resource.id)
        if not result or result.unsupported or not result.line_items:
            continue
        if result.monthly_cost == 0:
            continue

        table = Table(
            title=f"[cyan]{resource.id}[/cyan]  [dim]{result.pricing_model}  {result.region}[/dim]",
            box=box.MINIMAL_HEAVY_HEAD,
            title_justify="left",
            expand=False,
            show_footer=True,
        )
        table.add_column("Component",  style="dim")
        table.add_column("Qty",        justify="right", style="dim")
        table.add_column("Unit",       style="dim")
        table.add_column("Unit price", justify="right", style="dim")
        table.add_column("Monthly",    justify="right",
                         footer=f"[bold]${result.monthly_cost:.2f}[/bold]")

        for item in result.line_items:
            table.add_row(
                item.label,
                f"{item.quantity:.2f}",
                item.unit,
                f"${item.unit_price:.6f}",
                f"[green]${item.monthly_cost:.2f}[/green]",
            )
        console.print(table)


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
        console.print("[dim]  No RI-eligible resources found.[/dim]")
        return

    table = Table(box=box.SIMPLE_HEAVY, expand=True)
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
                f"▼ {opt.savings_pct:.0f}%",
                upfront,
                be,
            )
            first = False

    console.print(table)


# ── Section 4: Security ────────────────────────────────────────────────────

def _render_findings(findings: list[Finding]) -> None:
    active = [f for f in findings if not f.suppressed]

    if not active:
        console.print("  [green]✅  No security findings — all checks passed.[/green]")
        return

    table = Table(box=box.SIMPLE_HEAVY, expand=True)
    table.add_column("Sev",      width=10)
    table.add_column("Rule",     style="dim", width=8)
    table.add_column("Resource", style="cyan")
    table.add_column("Finding")
    table.add_column("CIS",      style="dim", width=8)

    for f in active:
        col  = _SEVERITY_COLOUR[f.severity]
        icon = _SEVERITY_ICON[f.severity]
        table.add_row(
            f"{icon} [{col}]{f.severity.value}[/{col}]",
            f.rule_id,
            f.resource_id,
            f.message,
            f.cis_reference or "—",
        )

    console.print(table)

    suppressed = [f for f in findings if f.suppressed]
    if suppressed:
        console.print(f"  [dim]{len(suppressed)} finding(s) suppressed via tfcost:ignore[/dim]")


# ── Section 5: Compliance ──────────────────────────────────────────────────

# Default compliance checks shown regardless of findings
_COMPLIANCE_CHECKS = [
    ("CIS 2.1.1", "S3 Block Public Access",       "aws_s3_bucket",    "SEC004"),
    ("CIS 2.2.1", "EBS encryption at rest",        "aws_ebs_volume",   "SEC005"),
    ("CIS 2.3.1", "RDS encryption at rest",        "aws_db_instance",  "SEC006"),
    ("CIS 2.3.2", "RDS not publicly accessible",   "aws_db_instance",  "SEC007"),
    ("CIS 4.1",   "No unrestricted SG ingress",    "aws_security_group","SEC001"),
    ("CIS 4.2",   "SSH not open to internet",      "aws_security_group","SEC002"),
    ("CIS 4.3",   "RDP not open to internet",      "aws_security_group","SEC003"),
    ("CIS 3.7",   "KMS key rotation enabled",      "aws_kms_key",      "SEC015"),
    ("SOC2",      "DynamoDB PITR enabled",          "aws_dynamodb_table","SEC009"),
    ("SOC2",      "CloudWatch log retention set",   "aws_cloudwatch_log_group","SEC016"),
    ("GDPR",      "EFS encryption at rest",         "aws_efs_file_system","SEC012"),
    ("GDPR",      "Secrets Manager in use",         "aws_secretsmanager_secret", None),
]


def _render_compliance(findings: list[Finding], resources: list[Resource] | None = None) -> None:
    fired_rules   = {f.rule_id for f in findings if not f.suppressed}
    present_types = {r.type for r in resources} if resources else set()

    table = Table(box=box.SIMPLE_HEAVY, expand=True)
    table.add_column("Framework", style="dim", width=10)
    table.add_column("Control")
    table.add_column("Status",    width=12)
    table.add_column("Note",      style="dim")

    for framework, control, rtype, rule_id in _COMPLIANCE_CHECKS:
        if rtype not in present_types:
            continue  # skip — not applicable
        if rule_id and rule_id in fired_rules:
            status = "[red]✗  FAIL[/red]"
            note   = f"See {rule_id} in Security section"
        else:
            status = "[green]✓  PASS[/green]"
            note   = "No violation detected in Terraform files"

        table.add_row(framework, control, status, note)

    # Only print if there are rows
    applicable = [c for c in _COMPLIANCE_CHECKS if c[2] in present_types]
    if not applicable:
        console.print("  [dim]No applicable compliance checks for resources in this file.[/dim]")
        return
    console.print(table)
    console.print("  [dim]PASS = no violation found in Terraform. Runtime config may differ.[/dim]")


# ── Section 6: Suggestions ─────────────────────────────────────────────────

def _render_suggestions(suggestions: list[Suggestion]) -> None:
    if not suggestions:
        console.print("  [dim]No optimisation suggestions.[/dim]")
        return

    table = Table(box=box.SIMPLE_HEAVY, expand=True)
    table.add_column("Priority", width=10)
    table.add_column("Resource", style="cyan")
    table.add_column("Category", style="dim", width=14)
    table.add_column("Suggestion")
    table.add_column("Est. saving", justify="right", style="green")

    for s in suggestions:
        col    = _PRIORITY_COLOUR[s.priority]
        icon   = _PRIORITY_ICON[s.priority]
        saving = f"${s.estimated_saving:.2f}/mo" if s.estimated_saving else "—"
        table.add_row(
            f"{icon} [{col}]{s.priority}[/{col}]",
            s.resource_id,
            s.category,
            s.title,
            saving,
        )

    console.print(table)


# ── Section 7: Assumptions ─────────────────────────────────────────────────

def _render_assumptions(results: dict[str, PriceResult]) -> None:
    seen: set[str] = set()
    rows: list[tuple[str, str]] = []
    for rid, result in results.items():
        for a in result.assumptions:
            if a not in seen:
                seen.add(a)
                rows.append((rid, a))

    if not rows:
        console.print("  [dim]No assumptions made.[/dim]")
        return

    table = Table(box=box.SIMPLE_HEAVY, expand=True)
    table.add_column("Resource", style="cyan")
    table.add_column("Assumption", style="dim")

    for rid, assumption in rows:
        table.add_row(rid, assumption)

    console.print(table)


# ── Helpers ────────────────────────────────────────────────────────────────

def _total_monthly(results: dict[str, PriceResult]) -> Decimal:
    return sum(r.monthly_cost for r in results.values())


def _total_annual(results: dict[str, PriceResult]) -> Decimal:
    return sum(r.annual_cost for r in results.values())