"""HTML report renderer — generates a self-contained report file."""

from __future__ import annotations

import http.server
import threading
import webbrowser
from pathlib import Path

from tfcost.compliance import COMPLIANCE_CHECKS
from tfcost.config import COPYRIGHT, DISCLAIMER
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
    "aws_route53_record",
    "aws_acm_certificate",
    "aws_acm_certificate_validation",
    "aws_wafv2_web_acl_association",
    "aws_wafv2_ip_set",
    "aws_wafv2_regex_pattern_set",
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
    show_compliance: bool = True,
    detailed: bool = False,
    environment: str | None = None,
    output_dir: Path | None = None,
    serve: bool = False,
    open_browser: bool = False,
) -> Path:
    """
    Render the full analysis report as a self-contained HTML file.
    Returns the path to the written file.
    """
    env = environment or "unknown"
    resource_map = {r.id: r for r in resources}

    html = _build_html(path, env, resources, resource_map, results,
                       findings, suggestions, show_savings, show_compliance, detailed)

    # Resolve output dir
    if output_dir is None:
        input_path = Path(path).resolve()
        output_dir = (input_path if input_path.is_dir() else input_path.parent) / "reports"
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
    show_compliance: bool,
    detailed: bool,
) -> str:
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
        config   = _configuration_label(resource)
        cost_rows += f"""
        <tr>
          <td class="resource-id">{_esc(rid)}</td>
          <td class="dim">{_esc(config)}</td>
          <td class="dim">{_esc(result.region)}</td>
          <td class="dim">{_esc(result.pricing_model)}</td>
          <td class="num">${result.monthly_cost:,.2f}</td>
          <td class="num">${result.annual_cost:,.2f}</td>
        </tr>"""

    unsupported_ids = [k for k, v in results.items() if v.unsupported]

    free_note = ""
    if unsupported_ids:
        free_note += f'<p class="note warn">⚠ {len(unsupported_ids)} resource(s) not yet priced: {", ".join(unsupported_ids)}</p>'

    # ── Line item rows ─────────────────────────────────────────────────────
    line_items_section = ""
    if detailed:
        line_item_rows = ""
        for resource in resources:
            result = results.get(resource.id)
            if not result or result.unsupported or not result.line_items or result.monthly_cost == 0:
                continue
            first = True
            for item in result.line_items:
                line_item_rows += f"""
            <tr>
              <td class="resource-id">{_esc(resource.id) if first else ""}</td>
              <td>{_esc(item.label)}</td>
              <td class="num">{item.quantity:,.2f}</td>
              <td class="dim">{_esc(item.unit)}</td>
              <td class="num">${item.unit_price:,.6f}</td>
              <td class="dim">{_esc(_line_item_source(item))}</td>
              <td class="num">${item.monthly_cost:,.2f}</td>
            </tr>"""
                first = False

        if line_item_rows:
            line_items_section = f"""
      <section>
        <h2>Resource Line Items</h2>
        <div class="table-wrap">
          <table>
            <thead><tr>
              <th>Resource</th><th>Component</th><th>Qty</th>
              <th>Unit</th><th>Unit Price</th><th>Source</th><th>Monthly</th>
            </tr></thead>
            <tbody>{line_item_rows}</tbody>
          </table>
        </div>
      </section>"""

    # ── Savings rows ───────────────────────────────────────────────────────
    savings_section = ""
    if detailed and show_savings:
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

    # ── Compliance ─────────────────────────────────────────────────────────
    compliance_section = (
        _build_compliance_section(findings, resources, failures_only=not detailed)
        if show_compliance else ""
    )

    # ── Suggestions ────────────────────────────────────────────────────────
    suggestions_section = ""
    if detailed and suggestions:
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
    assumptions_by_text: dict[str, list[str]] = {}
    for rid, result in results.items():
        for assumption in result.assumptions:
            assumptions_by_text.setdefault(assumption, []).append(rid)
    assumptions_section = ""
    if detailed and assumptions_by_text:
        items = "".join(
            f"<li><span class=\"resource-id\">{_esc(', '.join(resource_ids))}</span>: {_esc(assumption)}</li>"
            for assumption, resource_ids in assumptions_by_text.items()
        )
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
    .status {{
      display: inline-block;
      min-width: 48px;
      font-family: var(--mono);
      font-size: 11px;
      font-weight: 600;
      text-align: center;
      padding: 2px 8px;
      border-radius: 3px;
      color: #fff;
    }}
    .status.pass {{ background: var(--green); }}
    .status.fail {{ background: #ef4444; }}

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
    <div class="card-sub">billable resources</div>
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
          <th>Resource</th><th>Configuration</th><th>Region</th>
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

  {line_items_section}
  {savings_section}
  {findings_section}
  {compliance_section}
  {suggestions_section}
  {assumptions_section}
</main>

<footer>
  {_esc(DISCLAIMER)} · Generated by tfcost<br>
  {_esc(COPYRIGHT)}
</footer>

</body>
</html>"""


def _build_compliance_section(
    findings: list[Finding],
    resources: list[Resource],
    failures_only: bool = False,
) -> str:
    fired_rules = {f.rule_id for f in findings if not f.suppressed}
    present_types = {r.type for r in resources}

    rows = ""
    for framework, control, rtype, rule_id in COMPLIANCE_CHECKS:
        if rtype not in present_types:
            continue

        failed = bool(rule_id and rule_id in fired_rules)
        if failures_only and not failed:
            continue

        if failed:
            status = '<span class="status fail">FAIL</span>'
            note = f"See {rule_id} in Security Findings"
        else:
            status = '<span class="status pass">PASS</span>'
            note = "No violation detected in Terraform files"

        rows += f"""
            <tr>
              <td class="dim">{_esc(framework)}</td>
              <td>{_esc(control)}</td>
              <td>{status}</td>
              <td class="dim">{_esc(note)}</td>
            </tr>"""

    if not rows:
        return """
      <section>
        <h2>Compliance Summary</h2>
        <p class="note">No applicable compliance checks for resources in this file.</p>
      </section>"""

    if failures_only and not rows:
        return """
      <section>
        <h2>Compliance Failures</h2>
        <p class="ok">No failed compliance controls detected.</p>
      </section>"""

    heading = "Compliance Failures" if failures_only else "Compliance Summary"
    note = "" if failures_only else '<p class="note">PASS = no violation found in Terraform. Runtime config may differ.</p>'
    return f"""
      <section>
        <h2>{heading}</h2>
        <div class="table-wrap">
          <table>
            <thead><tr>
              <th>Framework</th><th>Control</th><th>Status</th><th>Note</th>
            </tr></thead>
            <tbody>{rows}</tbody>
          </table>
        </div>
        {note}
      </section>"""


def _configuration_label(resource: Resource) -> str:
    """Return a compact, human-readable resource configuration label."""
    attrs = resource.attributes

    if resource.type in ("aws_instance", "aws_eks_node_group", "aws_autoscaling_group"):
        instance_type = _first_label(attrs.get("instance_types")) or _clean_label(attrs.get("instance_type"))
        count = _node_count(attrs)
        if instance_type and count:
            return f"{instance_type} x {count}"
        if instance_type:
            return instance_type

    if resource.type == "aws_eks_cluster":
        version = _clean_label(attrs.get("version") or attrs.get("cluster_version"))
        return f"control plane v{version}" if version else "control plane"

    if resource.type == "aws_db_instance":
        instance_class = _clean_label(attrs.get("instance_class"))
        engine = _clean_label(attrs.get("engine"))
        storage = _clean_label(attrs.get("allocated_storage"))
        storage_type = _clean_label(attrs.get("storage_type"))
        parts = []
        if instance_class and engine:
            parts.append(f"{engine} {instance_class}")
        else:
            parts.append(instance_class or engine or "RDS instance")
        if storage and storage_type:
            parts.append(f"{storage} GB {storage_type}")
        elif storage:
            parts.append(f"{storage} GB storage")
        return ", ".join(parts)

    if resource.type == "aws_ecr_repository":
        count = _count_from_meta(attrs)
        if count and count > 1:
            return f"{count} repositories, 10 GB/repo assumed"
        return "1 repository, 10 GB assumed"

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

    if resource.type == "aws_ebs_volume":
        size = _clean_label(attrs.get("size"))
        volume_type = _clean_label(attrs.get("type"))
        if size and volume_type:
            return f"{volume_type} / {size} GB"
        return f"{size} GB" if size else volume_type or "EBS volume"

    if resource.type == "aws_efs_file_system":
        storage = _usage_value(attrs, "storage_gb", "100")
        source = "estimated" if "storage_gb" in attrs else "assumed"
        return f"EFS Standard, {storage} GB {source}"

    if resource.type in ("aws_elasticache_cluster", "aws_elasticache_replication_group"):
        engine = _clean_label(attrs.get("engine")) or "cache"
        node_type = _clean_label(attrs.get("node_type")) or "cache.t3.micro"
        nodes = _elasticache_node_count(attrs)
        return f"{engine} {node_type} x {nodes}"

    if resource.type == "aws_lambda_function":
        runtime = _clean_label(attrs.get("runtime"))
        memory = _clean_label(attrs.get("memory_size"))
        if runtime and memory:
            return f"{runtime} / {memory} MB"
        return runtime or "Lambda function"

    if resource.type in ("aws_lb", "aws_alb"):
        return _clean_label(attrs.get("load_balancer_type")) or "load balancer"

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
            rules_label = f"{paid_rules or 0} paid rules"
            requests_label = f"{requests or 0}M requests"
            return f"web ACL, {rules_label}, {requests_label}"
        rules = attrs.get("rule")
        if isinstance(rules, (list, dict)):
            return f"web ACL, {len(rules)} Terraform rules, paid rules not assumed"
        return "web ACL, ACL fee only"

    if resource.type == "aws_wafv2_rule_group":
        rules = attrs.get("rule")
        if isinstance(rules, (list, dict)):
            return f"rule group, {len(rules)} rules"
        return "rule group"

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


def _count_from_meta(attrs: dict) -> int | None:
    for_each = attrs.get("for_each")
    if isinstance(for_each, list):
        return len(for_each)
    if isinstance(for_each, dict):
        return len(for_each)
    count = attrs.get("count")
    try:
        return int(count) if count is not None else None
    except (TypeError, ValueError):
        return None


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


def _line_item_source(item: object) -> str:
    source = getattr(item, "pricing_source", "unknown")
    region = getattr(item, "price_region", None)
    note = getattr(item, "pricing_note", None)
    parts = [source]
    if region:
        parts.append(region)
    if note:
        parts.append(note)
    return " / ".join(parts)
