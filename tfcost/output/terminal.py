"""Rich terminal output renderer — sectioned, tabular, beautified."""

from decimal import Decimal

from rich import box
from rich.columns import Columns
from rich.console import Console
from rich.panel import Panel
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
    console.print(Panel.fit(
        "[bold bright_cyan]tfcost[/bold bright_cyan] "
        "[dim]Terraform cost, security, and compliance report[/dim]",
        box=box.ROUNDED,
        border_style="bright_cyan",
    ))
    console.print(Columns([
        _metric_panel("Path", path, "dim"),
        _metric_panel("Environment", env_tag, env_col),
        _metric_panel("Monthly", f"${total_mo:.2f}", "green"),
    ], equal=True, expand=True))
    console.print(Columns([
        _metric_panel("Annual", f"${total_yr:.2f}", "green"),
        _metric_panel("Findings", str(active_f), "red" if active_f else "green"),
        _metric_panel("Unsupported", str(unsupported), "yellow" if unsupported else "green"),
    ], equal=True, expand=True))

    section = 1

    # ── Section 1: Cost by category ─────────────────────────────────────────
    _render_section(section, "Cost Estimate by Category")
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
    console.print(Panel(
        f"[dim]{DISCLAIMER}[/dim]\n[dim]{COPYRIGHT}[/dim]",
        box=box.ROUNDED,
        border_style="dim",
        expand=True,
    ))
    console.print()


# ── Section header ─────────────────────────────────────────────────────────

def _render_section(num: int, title: str) -> None:
    console.print()
    console.print(Rule(
        f"[bold white] {num}. {title} [/bold white]",
        style="bright_black",
    ))


def _metric_panel(label: str, value: str, colour: str) -> Panel:
    return Panel(
        f"[dim]{label}[/dim]\n[{colour}]{value}[/{colour}]",
        box=box.ROUNDED,
        border_style="bright_black",
        padding=(0, 1),
    )


def _empty(message: str, style: str = "dim") -> None:
    console.print(Panel(
        f"[{style}]{message}[/{style}]",
        box=box.ROUNDED,
        border_style="bright_black",
        padding=(0, 1),
    ))


# ── Section 1: Cost by category ────────────────────────────────────────────

def _render_cost_table(resources: list[Resource], results: dict[str, PriceResult]) -> None:
    supported = {k: v for k, v in results.items() if not v.unsupported and v.monthly_cost > 0}
    if not supported:
        _empty("No billable resources found.")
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

    table = Table(box=box.ROUNDED, show_footer=True, expand=True, pad_edge=False)
    table.add_column("Category",   style="bold", width=12)
    table.add_column("Resource",   style="cyan", ratio=3, overflow="fold")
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
            table.add_row(
                f"[{col}]{cat}[/{col}]" if first else "",
                rid,
                result.region,
                f"[green]${result.monthly_cost:.2f}[/green]",
                f"[dim]${result.annual_cost:.2f}[/dim]",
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
