"""HTML report renderer — generates a self-contained report file."""

from __future__ import annotations

import http.server
import threading
import webbrowser
from decimal import Decimal
from pathlib import Path

from tfcost.parser.resource_map import Resource
from tfcost.pricing.base import PriceResult
from tfcost.savings.reserved import get_savings_options
from tfcost.security.checks import Finding, Severity
from tfcost.suggestions.engine import Suggestion

# Resource types that are free — hidden from cost table
_FREE_RESOURCE_TYPES: set[str] = {
    "aws_security_group",
    "aws_security_group_rule",
    "aws_vpc_security_group_ingress_rule",
    "aws_vpc_security_group_egress_rule",
}

_SEVERITY_COLOUR = {
    Severity.CRITICAL: "#ef4444",
    Severity.HIGH:     "#f97316",
    Severity.MEDIUM:   "#eab308",
    Severity.LOW:      "#3b82f6",
    Severity.INFO:     "#94a3b8",
}

_PRIORITY_COLOUR = {
    "HIGH":   "#ef4444",
    "MEDIUM": "#eab308",
    "LOW":    "#3b82f6",
}


# ── Public entry point ─────────────────────────────────────────────────────

def render(
    path: str,
    resources: list[Resource],
    results: dict[str, PriceResult],
    findings: list[Finding],
    suggestions: list[Suggestion],
    show_savings: bool = True,
    environment: str | None = None,
    output_dir: Path | None = None,
    serve: bool = False,
    open_browser: bool = False,
) -> Path:
    """
    Render the full analysis report as a self-contained HTML file.
    Returns the path to the written file.
    """
    from tfcost.output.rich import _detect_environment, _size_label

    env = environment or _detect_environment(resources) or "unknown"
    resource_map = {r.id: r for r in resources}

    html = _build_html(path, env, resources, resource_map, results,
                       findings, suggestions, show_savings)

    # Resolve output dir
    if output_dir is None:
        output_dir = Path(path).resolve().parent / "reports"
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    stem = Path(path).stem or "tfcost"
    out_file = output_dir / f"{stem}_report.html"
    out_file.write_text(html, encoding="utf-8")

    if serve or open_browser:
        _serve_and_open(out_file, serve=serve, open_browser=open_browser)

    return out_file


# ── HTML builder ───────────────────────────────────────────────────────────

def _build_html(
    path: str,
    env: str,
    resources: list[Resource],
    resource_map: dict[str, Resource],
    results: dict[str, PriceResult],
    findings: list[Finding],
    suggestions: list[Suggestion],
    show_savings: bool,
) -> str:
    from tfcost.output.rich import _size_label

    supported = {
        k: v for k, v in results.items()
        if not v.unsupported
        and resource_map.get(k) is not None
        and resource_map[k].type not in _FREE_RESOURCE_TYPES
    }
    total_monthly = sum(v.monthly_cost for v in supported.values())
    total_annual  = total_monthly * 12

    active_findings = [f for f in findings if not f.suppressed]
    finding_counts  = {s: sum(1 for f in active_findings if f.severity == s) for s in Severity}

    env_badge_colour = {
        "prod": "#ef4444", "production": "#ef4444",
        "staging": "#f97316", "stage": "#f97316",
        "dev": "#22c55e", "development": "#22c55e",
        "test": "#3b82f6",
    }.get(env.lower(), "#94a3b8")

    # ── Cost rows ──────────────────────────────────────────────────────────
    cost_rows = ""
    for rid, result in sorted(supported.items()):
        resource = resource_map[rid]
        size     = _size_label(resource)
        cost_rows += f"""
        <tr>
          <td class="resource-id">{_esc(rid)}</td>
          <td class="dim">{_esc(size)}</td>
          <td class="dim">{_esc(result.region)}</td>
          <td class="dim">{_esc(result.pricing_model)}</td>
          <td class="num">${result.monthly_cost:,.2f}</td>
          <td class="num">${result.annual_cost:,.2f}</td>
        </tr>"""

    free_resources  = [k for k, v in results.items()
                       if not v.unsupported and resource_map.get(k)
                       and resource_map[k].type in _FREE_RESOURCE_TYPES]
    unsupported_ids = [k for k, v in results.items() if v.unsupported]

    free_note = ""
    if free_resources:
        free_note += f'<p class="note">ℹ {len(free_resources)} free resource(s) hidden: {", ".join(free_resources)}</p>'
    if unsupported_ids:
        free_note += f'<p class="note warn">⚠ {len(unsupported_ids)} resource(s) not yet priced: {", ".join(unsupported_ids)}</p>'

    # ── Savings rows ───────────────────────────────────────────────────────
    savings_section = ""
    if show_savings:
        savings_rows = ""
        for resource in resources:
            result = results.get(resource.id)
            if not result or result.unsupported:
                continue
            options = get_savings_options(resource.type, result)
            if not options:
                continue
            first = True
            for opt in options:
                be      = f"{opt.breakeven_months}mo" if opt.breakeven_months else "—"
                upfront = f"${opt.upfront_cost:,.0f}" if opt.upfront_cost else "—"
                rid_cell = f'<td class="resource-id" rowspan="1">{_esc(resource.id)}</td>' if first else '<td></td>'
                savings_rows += f"""
            <tr>
              {rid_cell}
              <td class="dim">{_esc(opt.label)}</td>
              <td class="num">${opt.monthly_cost:,.2f}</td>
              <td class="num saving">▼ {opt.savings_pct:.0f}%</td>
              <td class="num">{upfront}</td>
              <td class="num">{be}</td>
            </tr>"""
                first = False

        if savings_rows:
            savings_section = f"""
      <section>
        <h2>💰 Savings Opportunities <span class="subtitle">Reserved Instances</span></h2>
        <div class="table-wrap">
          <table>
            <thead><tr>
              <th>Resource</th><th>Option</th><th>Monthly</th>
              <th>Saving</th><th>Upfront</th><th>Break-even</th>
            </tr></thead>
            <tbody>{savings_rows}</tbody>
          </table>
        </div>
      </section>"""

    # ── Findings ───────────────────────────────────────────────────────────
    if active_findings:
        sev_pills = " ".join(
            f'<span class="pill" style="background:{_SEVERITY_COLOUR[s]}">{finding_counts[s]} {s.value}</span>'
            for s in Severity if finding_counts[s]
        )
        finding_rows = ""
        for f in active_findings:
            col = _SEVERITY_COLOUR[f.severity]
            cis = f'<span class="dim">CIS {_esc(f.cis_reference)}</span>' if f.cis_reference else ""
            finding_rows += f"""
            <tr>
              <td><span class="sev-dot" style="background:{col}"></span>
                  <span style="color:{col};font-weight:600">{f.severity.value}</span></td>
              <td class="dim">{_esc(f.rule_id)}</td>
              <td class="resource-id">{_esc(f.resource_id)}</td>
              <td>{_esc(f.message)}</td>
              <td>{cis}</td>
            </tr>"""
        suppressed_note = ""
        suppressed = [f for f in findings if f.suppressed]
        if suppressed:
            suppressed_note = f'<p class="note">{len(suppressed)} finding(s) suppressed via tfcost:ignore</p>'

        findings_section = f"""
      <section>
        <h2>🔒 Security Findings {sev_pills}</h2>
        <div class="table-wrap">
          <table>
            <thead><tr>
              <th>Severity</th><th>Rule</th><th>Resource</th><th>Message</th><th>CIS</th>
            </tr></thead>
            <tbody>{finding_rows}</tbody>
          </table>
        </div>
        {suppressed_note}
      </section>"""
    else:
        findings_section = """
      <section>
        <h2>🔒 Security Findings</h2>
        <p class="ok">✓ No security findings.</p>
      </section>"""

    # ── Suggestions ────────────────────────────────────────────────────────
    suggestions_section = ""
    if suggestions:
        sug_rows = ""
        for s in suggestions:
            col    = _PRIORITY_COLOUR.get(s.priority, "#94a3b8")
            saving = f"<span class='saving'>save ~${s.estimated_saving:,.2f}/mo</span>" \
                     if s.estimated_saving is not None else ""
            sug_rows += f"""
            <tr>
              <td><span class="pill" style="background:{col}">{s.priority}</span></td>
              <td class="resource-id">{_esc(s.resource_id)}</td>
              <td><strong>{_esc(s.title)}</strong><br>
                  <span class="dim">{_esc(s.description)}</span></td>
              <td>{saving}</td>
            </tr>"""
        suggestions_section = f"""
      <section>
        <h2>💡 Suggestions <span class="subtitle">({len(suggestions)})</span></h2>
        <div class="table-wrap">
          <table>
            <thead><tr>
              <th>Priority</th><th>Resource</th><th>Recommendation</th><th>Est. Saving</th>
            </tr></thead>
            <tbody>{sug_rows}</tbody>
          </table>
        </div>
      </section>"""

    # ── Assumptions ────────────────────────────────────────────────────────
    all_assumptions = [a for r in results.values() for a in r.assumptions]
    assumptions_section = ""
    if all_assumptions:
        items = "".join(f"<li>{_esc(a)}</li>" for a in all_assumptions)
        assumptions_section = f"""
      <section>
        <h2>📋 Assumptions Made</h2>
        <ul class="assumptions">{items}</ul>
      </section>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>tfcost — {_esc(path)}</title>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;600&family=IBM+Plex+Sans:wght@300;400;600&display=swap" rel="stylesheet">
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}

    :root {{
      --bg:       #0d1117;
      --surface:  #161b22;
      --border:   #21262d;
      --text:     #e6edf3;
      --dim:      #7d8590;
      --accent:   #58a6ff;
      --green:    #3fb950;
      --mono:     'IBM Plex Mono', monospace;
      --sans:     'IBM Plex Sans', sans-serif;
    }}

    body {{
      background: var(--bg);
      color: var(--text);
      font-family: var(--sans);
      font-size: 14px;
      line-height: 1.6;
      min-height: 100vh;
    }}

    /* ── Header ── */
    header {{
      border-bottom: 1px solid var(--border);
      padding: 24px 40px;
      display: flex;
      align-items: center;
      gap: 20px;
      background: var(--surface);
    }}
    .logo {{
      font-family: var(--mono);
      font-size: 20px;
      font-weight: 600;
      color: var(--accent);
      letter-spacing: -0.5px;
    }}
    .logo span {{ color: var(--dim); font-weight: 400; }}
    .header-meta {{
      display: flex;
      align-items: center;
      gap: 12px;
      margin-left: auto;
      font-family: var(--mono);
      font-size: 12px;
      color: var(--dim);
    }}
    .env-badge {{
      padding: 3px 10px;
      border-radius: 4px;
      font-weight: 600;
      font-size: 11px;
      letter-spacing: 0.5px;
      color: #fff;
      background: {env_badge_colour};
    }}

    /* ── Summary cards ── */
    .summary {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
      gap: 1px;
      background: var(--border);
      border-bottom: 1px solid var(--border);
    }}
    .card {{
      background: var(--surface);
      padding: 24px 32px;
    }}
    .card-label {{
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 1px;
      color: var(--dim);
      margin-bottom: 6px;
    }}
    .card-value {{
      font-family: var(--mono);
      font-size: 28px;
      font-weight: 600;
      color: var(--text);
    }}
    .card-value.accent {{ color: var(--accent); }}
    .card-sub {{
      font-size: 12px;
      color: var(--dim);
      margin-top: 2px;
    }}

    /* ── Main content ── */
    main {{
      max-width: 1200px;
      margin: 0 auto;
      padding: 40px;
    }}

    section {{
      margin-bottom: 48px;
    }}

    h2 {{
      font-family: var(--mono);
      font-size: 13px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 1px;
      color: var(--dim);
      padding-bottom: 12px;
      border-bottom: 1px solid var(--border);
      margin-bottom: 20px;
    }}
    .subtitle {{
      font-weight: 400;
      color: var(--dim);
      text-transform: none;
      letter-spacing: 0;
    }}

    /* ── Tables ── */
    .table-wrap {{ overflow-x: auto; }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
    }}
    thead tr {{
      border-bottom: 2px solid var(--border);
    }}
    th {{
      font-family: var(--mono);
      font-size: 11px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.5px;
      color: var(--dim);
      padding: 8px 16px;
      text-align: left;
    }}
    td {{
      padding: 10px 16px;
      border-bottom: 1px solid var(--border);
      vertical-align: top;
    }}
    tr:last-child td {{ border-bottom: none; }}
    tr:hover td {{ background: rgba(88,166,255,0.04); }}

    .resource-id {{
      font-family: var(--mono);
      font-size: 12px;
      color: var(--accent);
    }}
    .num {{
      font-family: var(--mono);
      text-align: right;
    }}
    .dim {{ color: var(--dim); }}
    .saving {{ color: var(--green); font-family: var(--mono); font-weight: 600; }}

    /* Footer total row */
    .total-row td {{
      border-top: 2px solid var(--border);
      border-bottom: none;
      font-family: var(--mono);
      font-weight: 600;
      color: var(--text);
    }}

    /* ── Pills & badges ── */
    .pill {{
      display: inline-block;
      padding: 2px 8px;
      border-radius: 3px;
      font-size: 11px;
      font-weight: 600;
      color: #fff;
      letter-spacing: 0.3px;
    }}
    .sev-dot {{
      display: inline-block;
      width: 8px;
      height: 8px;
      border-radius: 50%;
      margin-right: 6px;
      vertical-align: middle;
    }}

    /* ── Misc ── */
    .ok {{ color: var(--green); font-family: var(--mono); font-size: 13px; }}
    .note {{
      font-size: 12px;
      color: var(--dim);
      margin-top: 12px;
      padding: 8px 12px;
      border-left: 2px solid var(--border);
    }}
    .note.warn {{ border-color: #eab308; color: #eab308; }}

    ul.assumptions {{
      list-style: none;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }}
    ul.assumptions li {{
      font-size: 12px;
      color: var(--dim);
      padding: 6px 12px;
      background: var(--surface);
      border-left: 2px solid var(--border);
      border-radius: 0 4px 4px 0;
    }}
    ul.assumptions li::before {{
      content: "• ";
      color: var(--accent);
    }}

    footer {{
      border-top: 1px solid var(--border);
      padding: 20px 40px;
      text-align: center;
      font-size: 11px;
      color: var(--dim);
      font-family: var(--mono);
    }}
  </style>
</head>
<body>

<header>
  <div class="logo">tf<span>cost</span></div>
  <div class="header-meta">
    <span>{_esc(path)}</span>
    <span>·</span>
    <span>AWS</span>
    <span>·</span>
    <span class="env-badge">{env.upper()}</span>
  </div>
</header>

<div class="summary">
  <div class="card">
    <div class="card-label">Monthly Estimate</div>
    <div class="card-value accent">${total_monthly:,.2f}</div>
    <div class="card-sub">on-demand rates</div>
  </div>
  <div class="card">
    <div class="card-label">Annual Estimate</div>
    <div class="card-value">${total_annual:,.2f}</div>
    <div class="card-sub">× 12 months</div>
  </div>
  <div class="card">
    <div class="card-label">Resources Priced</div>
    <div class="card-value">{len(supported)}</div>
    <div class="card-sub">{len(free_resources)} free hidden</div>
  </div>
  <div class="card">
    <div class="card-label">Security Findings</div>
    <div class="card-value" style="color:{'#ef4444' if finding_counts.get(Severity.CRITICAL, 0) or finding_counts.get(Severity.HIGH, 0) else '#3fb950'}">{len(active_findings)}</div>
    <div class="card-sub">{finding_counts.get(Severity.CRITICAL, 0)} critical · {finding_counts.get(Severity.HIGH, 0)} high</div>
  </div>
  <div class="card">
    <div class="card-label">Suggestions</div>
    <div class="card-value">{len(suggestions)}</div>
    <div class="card-sub">optimisation tips</div>
  </div>
</div>

<main>
  <section>
    <h2>💵 Cost Estimate</h2>
    <div class="table-wrap">
      <table>
        <thead><tr>
          <th>Resource</th><th>Size</th><th>Region</th>
          <th>Model</th><th>Monthly</th><th>Annual</th>
        </tr></thead>
        <tbody>
          {cost_rows}
          <tr class="total-row">
            <td colspan="4">Total</td>
            <td class="num">${total_monthly:,.2f}</td>
            <td class="num">${total_annual:,.2f}</td>
          </tr>
        </tbody>
      </table>
    </div>
    {free_note}
  </section>

  {savings_section}
  {findings_section}
  {suggestions_section}
  {assumptions_section}
</main>

<footer>
  Estimates based on public on-demand rates · Enterprise discounts, Reserved Instances,
  and Savings Plans not included in base estimate · Generated by tfcost
</footer>

</body>
</html>"""


# ── Server ─────────────────────────────────────────────────────────────────

def _serve_and_open(file: Path, serve: bool, open_browser: bool) -> None:
    """Start a local HTTP server and/or open the file in the browser."""
    if open_browser and not serve:
        webbrowser.open(file.as_uri())
        return

    if serve:
        port  = 7777
        directory = str(file.parent)

        class _Handler(http.server.SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=directory, **kwargs)
            def log_message(self, fmt, *args):
                pass  # silence request logs

        server = http.server.HTTPServer(("", port), _Handler)
        url    = f"http://localhost:{port}/{file.name}"

        from rich.console import Console
        Console(stderr=True).print(
            f"\n[bold cyan]tfcost report server[/bold cyan]  "
            f"[dim]→[/dim]  [underline]{url}[/underline]  "
            f"[dim](Ctrl+C to stop)[/dim]"
        )

        if open_browser:
            threading.Timer(0.5, lambda: webbrowser.open(url)).start()

        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.shutdown()


def _esc(s: object) -> str:
    """HTML-escape a value."""
    return (str(s)
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
            .replace('"', "&quot;"))