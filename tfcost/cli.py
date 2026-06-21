"""tfcost CLI — entry point for all commands."""

from pathlib import Path
from typing import Optional

import typer
from rich.console import Console

from tfcost import __version__
from tfcost.licence.gate import LicenceError, current_tier, features, max_resources, require

app     = typer.Typer(help="Terraform cost estimator, security scanner and compliance checker.")
console = Console()
err     = Console(stderr=True)


# ── analyse ────────────────────────────────────────────────────────────────

@app.command()
def analyse(
    path: Path = typer.Argument(Path("."), help="Directory containing .tf files"),
    cloud: str = typer.Option("aws", help="Cloud provider: aws | azure | gcp"),
    output: str = typer.Option("terminal", "--output", "-o",
                               help="Output format: terminal | json | html"),
    export: Optional[str] = typer.Option(None, "--export", "-e",
                                         help="Export format: html | pdf  (paid)"),
    discount: Optional[float] = typer.Option(None, "--discount",
                                             help="Apply enterprise discount % e.g. 25"),
    pretty: bool = typer.Option(False, "--pretty", help="Pretty-print JSON output"),
    no_savings: bool = typer.Option(False, "--no-savings", help="Skip RI savings table"),
    detailed: bool = typer.Option(False, "--detailed", help="Show detailed line items, savings, suggestions, and assumptions"),
    env: Optional[str] = typer.Option(None, "--env",
                                      help="Environment label e.g. production, staging"),
    usage_config: Optional[Path] = typer.Option(None, "--usage-config",
                                                help="YAML file with runtime usage estimates"),
    strict_pricing: bool = typer.Option(False, "--strict-pricing",
                                        help="Fail if a required price uses fallback pricing"),
) -> None:
    """Analyse Terraform files and produce cost estimate + security report."""

    if not path.exists() or not path.is_dir():
        err.print(f"[red]✗ Path not found: {path}[/red]")
        raise typer.Exit(1)

    # Licence checks
    if cloud != "aws":
        try:
            require("clouds")
        except LicenceError as e:
            err.print(f"[red]✗ {e}[/red]")
            raise typer.Exit(1)

    if output == "html":
        export = "html"

    if export:
        try:
            require(f"export_{export}")
        except LicenceError as e:
            err.print(f"[red]✗ {e}[/red]")
            raise typer.Exit(1)

    if discount is not None:
        try:
            require("discount_flag")
        except LicenceError as e:
            err.print(f"[red]✗ {e}[/red]")
            raise typer.Exit(1)

    # Parse
    from tfcost.parser.hcl_reader import read_tf_directory
    from tfcost.parser.resource_map import build_resource_map

    err.print(f"[dim]  Parsing {path} ...[/dim]")
    parsed    = read_tf_directory(path)
    resources = build_resource_map(parsed)

    # Detect environment
    environment = env if env else _detect_env(parsed, path)

    # External usage estimates for elastic/runtime-priced services
    from tfcost.usage_config import apply_usage_config, discover_usage_config, load_usage_config
    usage_path = usage_config or discover_usage_config(path)
    apply_usage_config(resources, load_usage_config(usage_path, environment))

    if not resources:
        err.print("[yellow]  No supported resources found.[/yellow]")
        raise typer.Exit(0)

    # Resource limit (free tier)
    limit = max_resources()
    if limit and len(resources) > limit:
        err.print(
            f"[yellow]  Free tier limited to {limit} resources. "
            f"Found {len(resources)} — showing first {limit}. "
            f"Upgrade to SME for unlimited.[/yellow]"
        )
        resources = resources[:limit]

    # Price
    from tfcost.pricing.aws import price_resource
    err.print("[dim]  Fetching prices ...[/dim]")
    results = {r.id: price_resource(r) for r in resources}

    if strict_pricing:
        failures = _pricing_failures(results)
        if failures:
            err.print("[red]Pricing failed strict validation:[/red]")
            for failure in failures:
                err.print(f"[red]- {failure}[/red]")
            raise typer.Exit(2)

    # Apply discount multiplier
    if discount:
        from decimal import Decimal
        multiplier = Decimal(str(1 - discount / 100))
        for result in results.values():
            result.monthly_cost = result.monthly_cost * multiplier
            result.annual_cost  = result.annual_cost  * multiplier
            result.assumptions.append(f"Enterprise discount of {discount}% applied")

    # Security checks
    from tfcost.security.checks import run_security_checks
    findings = run_security_checks(resources)

    # Suggestions
    from tfcost.suggestions.engine import run_suggestions
    suggestions = run_suggestions(resources, results)

    # Render
    path_str = str(path)
    show_compliance = bool(features().get("compliance"))

    if output == "html":
        from tfcost.output.html_renderer import render as html_render
        out_path = html_render(
            path_str, resources, results, findings, suggestions,
            show_savings=not no_savings,
            show_compliance=show_compliance,
            detailed=detailed,
            environment=environment,
        )
        console.print(f"[green]✓ HTML report saved to {out_path}[/green]")
    elif output == "json" or not __import__("sys").stdout.isatty():
        from tfcost.output import json_renderer
        print(json_renderer.render(
            path_str, resources, results, findings, suggestions, pretty,
            environment=environment,
        ))
    else:
        from tfcost.output import terminal
        terminal.render(
            path_str, resources, results, findings, suggestions,
            show_savings=not no_savings,
            show_compliance=show_compliance,
            detailed=detailed,
            environment=environment,
        )

    # Export
    if export == "html" and output != "html":
        _export_html(
            path_str, resources, results, findings, suggestions,
            show_compliance=show_compliance,
            detailed=detailed,
            environment=environment,
        )
    elif export == "pdf":
        _export_pdf(path_str, resources, results, findings, suggestions)


# ── savings ────────────────────────────────────────────────────────────────

@app.command()
def savings(
    path: Path = typer.Argument(Path("."), help="Directory containing .tf files"),
) -> None:
    """Show Reserved Instance and Savings Plan comparison for all eligible resources."""
    from tfcost.parser.hcl_reader import read_tf_directory
    from tfcost.parser.resource_map import build_resource_map
    from tfcost.pricing.aws import price_resource
    from tfcost.savings.reserved import get_savings_options
    from rich.table import Table
    from rich import box

    parsed    = read_tf_directory(path)
    resources = build_resource_map(parsed)
    results   = {r.id: price_resource(r) for r in resources}

    table = Table(title="RESERVED INSTANCE SAVINGS", box=box.SIMPLE_HEAVY,
                  title_style="bold", title_justify="left")
    table.add_column("Resource",   style="cyan")
    table.add_column("On-demand",  justify="right")
    table.add_column("Option")
    table.add_column("Monthly",    justify="right")
    table.add_column("Saving",     justify="right", style="green")
    table.add_column("Break-even", justify="right")

    for resource in resources:
        result  = results.get(resource.id)
        if not result or result.unsupported:
            continue
        options = get_savings_options(resource.type, result)
        if not options:
            continue
        first = True
        for opt in options:
            be = f"{opt.breakeven_months}mo" if opt.breakeven_months else "—"
            table.add_row(
                resource.id if first else "",
                f"${result.monthly_cost:.2f}" if first else "",
                opt.label,
                f"${opt.monthly_cost:.2f}",
                f"▼ {opt.savings_pct:.0f}%",
                be,
            )
            first = False

    console.print(table)


# ── auth ───────────────────────────────────────────────────────────────────

@app.command()
def auth() -> None:
    """Check cloud provider credentials."""
    import boto3
    from botocore.exceptions import NoCredentialsError, ClientError
    try:
        sts      = boto3.client("sts")
        identity = sts.get_caller_identity()
        console.print(
            f"[green]✓ AWS authenticated[/green]  "
            f"Account: {identity['Account']}  ARN: {identity['Arn']}"
        )
    except NoCredentialsError:
        console.print("[red]✗ AWS credentials not found. Run 'aws configure'.[/red]")
    except ClientError as e:
        console.print(f"[red]✗ AWS error: {e}[/red]")


# ── version ────────────────────────────────────────────────────────────────

@app.command()
def version() -> None:
    """Show tfcost version and database info."""
    from tfcost.db.models import get_engine
    from sqlalchemy import text
    engine = get_engine()
    with engine.connect() as conn:
        count = conn.execute(text("SELECT COUNT(*) FROM price_cache")).scalar() or 0
    console.print(
        f"tfcost [bold]{__version__}[/bold]  "
        f"[dim]·  tier: {current_tier()}  ·  cache entries: {count}[/dim]"
    )


# ── licence ────────────────────────────────────────────────────────────────

@app.command()
def licence() -> None:
    """Show current licence tier and feature availability."""
    from tfcost.licence.gate import features
    tier = current_tier()
    f    = features()
    console.print(f"\n[bold]Tier:[/bold] {tier.upper()}\n")
    for feature, value in f.items():
        icon = "[green]✓[/green]" if value and value is not False else "[red]✗[/red]"
        console.print(f"  {icon}  {feature}: {value}")
    if tier == "free":
        console.print("\n  [dim]Upgrade at tfcost.io[/dim]")


# ── update-db ──────────────────────────────────────────────────────────────

@app.command(name="update-db")
def update_db() -> None:
    """Clear stale price cache to force fresh pricing fetches on next run."""
    from tfcost.db.models import get_session, PriceCache
    with get_session() as session:
        deleted = session.query(PriceCache).delete()
        session.commit()
    console.print(
        f"[green]Cache cleared ({deleted} entries). "
        "Prices will refresh on next analyse run.[/green]"
    )


# ── Environment detection ──────────────────────────────────────────────────

def _detect_env(parsed: dict, path: Path) -> str:
    """
    Detect environment label in order:
    1. var_values["environment"] from tfvars
    2. var_values["env"] from tfvars
    3. Directory name hint (prod, staging, dev, etc.)
    4. "unknown"
    """
    var_values = parsed.get("var_values", {})

    for key in ("environment", "env", "stage", "workspace"):
        val = var_values.get(key)
        if val and isinstance(val, str):
            return val.strip('"').strip("'")

    # Scan path parts for environment hints
    env_hints = {"prod", "production", "staging", "stage",
                 "dev", "development", "test", "qa", "uat", "sandbox"}
    for part in reversed(path.parts):
        if part.lower() in env_hints:
            return part.lower()

    return "unknown"


def _pricing_failures(results: dict) -> list[str]:
    bad_sources = {"default-region-fallback", "static-fallback"}
    failures: list[str] = []
    for resource_id, result in results.items():
        if getattr(result, "unsupported", False):
            continue
        if getattr(result, "pricing_failed", False):
            failures.append(f"{resource_id}: pricing failed")
        for item in getattr(result, "line_items", []):
            source = getattr(item, "pricing_source", "unknown")
            if source in bad_sources:
                region = getattr(item, "price_region", None) or getattr(result, "region", "unknown")
                failures.append(f"{resource_id}: {item.label} uses {source} ({region})")
    return failures


# ── Export helpers ─────────────────────────────────────────────────────────

def _export_html(
    path_str, resources, results, findings, suggestions,
    show_compliance: bool = True,
    detailed: bool = False,
    environment: str = "unknown",
) -> None:
    from tfcost.output.html_renderer import render as html_render
    out_path = html_render(
        path_str, resources, results, findings, suggestions,
        show_compliance=show_compliance,
        detailed=detailed,
        environment=environment,
        output_dir=Path("."),
    )
    console.print(f"[green]✓ HTML report saved to {out_path}[/green]")


def _export_pdf(path_str, resources, results, findings, suggestions) -> None:
    from tfcost.output.html_renderer import render as html_render
    from tfcost.output.pdf_renderer import render as pdf_render
    out_path = Path("tfcost-report.pdf")
    html_path = html_render(
        path_str, resources, results, findings, suggestions,
        output_dir=Path("."),
    )
    html = html_path.read_text(encoding="utf-8")
    pdf_render(html, out_path)
    console.print(f"[green]✓ PDF report saved to {out_path}[/green]")


if __name__ == "__main__":
    app()
