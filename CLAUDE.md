# CLAUDE.md — tfcost

This file is the Claude Code context document for **tfcost** — a Python CLI that analyses
Terraform files and produces cost estimates, security alerts, and compliance checks for
AWS (Phase 1), Azure and GCP (Phase 2).

Read this entire file before writing any code, creating any file, or answering any question
about this project.

---

## Project identity

| Field        | Value                                      |
|--------------|--------------------------------------------|
| Name         | tfcost                                     |
| Type         | Python CLI tool (freemium SaaS)            |
| Language     | Python 3.11+                               |
| Entry point  | `tfcost/cli.py`                            |
| Package mgr  | pip + pyproject.toml                       |
| DB           | SQLite via SQLAlchemy (GCP/Azure/cache)    |
| Cloud data   | AWS Pricing MCP, Azure Pricing MCP, GCP community MCP |
| Output       | Rich terminal tables, JSON, HTML/PDF       |
| Licence gate | Built-in: free / sme / mid tiers          |

---

## Repository layout

```
tfcost/
├── CLAUDE.md                  ← this file
├── TECHNICAL-SPEC.md          ← full technical specification
├── README.md
├── pyproject.toml
├── .env.example
│
├── tfcost/                    ← main package
│   ├── __init__.py
│   ├── cli.py                 ← Typer entry point, all commands
│   ├── config.py              ← settings, licence tier, env vars
│   │
│   ├── parser/                ← Terraform HCL parsing
│   │   ├── __init__.py
│   │   ├── hcl_reader.py      ← python-hcl2 wrapper
│   │   ├── var_resolver.py    ← resolves var.x, local.x, references
│   │   └── resource_map.py    ← maps tf resource → internal schema
│   │
│   ├── pricing/               ← pricing engine
│   │   ├── __init__.py
│   │   ├── base.py            ← PricingProvider ABC
│   │   ├── aws/
│   │   │   ├── mcp_client.py  ← AWS Pricing MCP integration
│   │   │   ├── compute.py     ← EC2, ECS, EKS, Lambda
│   │   │   ├── storage.py     ← S3, EBS, EFS, FSx
│   │   │   ├── network.py     ← NAT GW, ALB, NLB, CloudFront, VPN
│   │   │   ├── database.py    ← RDS, Aurora, DynamoDB, ElastiCache
│   │   │   ├── messaging.py   ← SQS, SNS, Kinesis, MSK
│   │   │   └── data_transfer.py ← egress, cross-AZ, cross-region
│   │   ├── azure/
│   │   │   └── mcp_client.py  ← Azure Retail Prices MCP (Phase 2)
│   │   └── gcp/
│   │       └── mcp_client.py  ← GCP Billing Catalog MCP (Phase 2)
│   │
│   ├── savings/               ← RI / Savings Plan comparisons
│   │   ├── __init__.py
│   │   ├── reserved.py        ← 1yr/3yr RI calculations
│   │   ├── savings_plan.py    ← Compute Savings Plans
│   │   └── breakeven.py       ← break-even calculator
│   │
│   ├── security/              ← security scanner
│   │   ├── __init__.py
│   │   ├── checks.py          ← all check functions
│   │   └── rules.yaml         ← check definitions (id, severity, message)
│   │
│   ├── compliance/            ← compliance checker
│   │   ├── __init__.py
│   │   ├── cis.py             ← CIS AWS Foundations benchmark
│   │   ├── gdpr.py            ← GDPR relevant flags
│   │   └── soc2.py            ← SOC2 relevant flags
│   │
│   ├── suggestions/           ← suggestion engine
│   │   ├── __init__.py
│   │   └── engine.py          ← right-sizing, instance swap, region tips
│   │
│   ├── output/                ← output renderers
│   │   ├── __init__.py
│   │   ├── terminal.py        ← Rich tables, colour-coded output
│   │   ├── json_renderer.py   ← structured JSON output
│   │   ├── html_renderer.py   ← HTML report (paid tier)
│   │   └── pdf_renderer.py    ← PDF export via weasyprint (paid tier)
│   │
│   ├── db/                    ← SQLite / SQLAlchemy
│   │   ├── __init__.py
│   │   ├── models.py          ← ORM models
│   │   ├── cache.py           ← MCP response cache (TTL 24hr)
│   │   └── migrations/        ← Alembic migrations
│   │
│   └── licence/               ← licence gate
│       ├── __init__.py
│       └── gate.py            ← tier checks, feature flags
│
├── tests/
│   ├── fixtures/              ← sample .tf and .tfvars files
│   ├── test_parser/
│   ├── test_pricing/
│   ├── test_security/
│   └── test_compliance/
│
└── docs/
    └── CHANGELOG.md
```

---

## Commands (CLI surface)

```bash
# Core
tfcost analyse [PATH]               # analyse tf files in directory (default: .)
tfcost analyse ./infra --cloud aws  # explicit cloud
tfcost analyse ./infra --discount 25%  # apply known enterprise discount
tfcost analyse ./infra --output json   # json output
tfcost analyse ./infra --export html   # HTML report (paid)
tfcost analyse ./infra --export pdf    # PDF export (paid)

# Savings
tfcost savings ./infra              # show RI / Savings Plan comparison table
tfcost savings ./infra --breakeven  # include break-even months

# Utilities
tfcost update-db                    # pull latest GCP/Azure prices into SQLite
tfcost auth                         # check AWS/Azure/GCP credentials
tfcost version                      # show version + db freshness date
tfcost licence                      # show current tier + limits
```

---

## Tier feature gates

| Feature                        | Free | SME ($49/mo) | Mid ($199/mo) |
|--------------------------------|------|--------------|---------------|
| AWS cost estimation            | ✅   | ✅           | ✅            |
| Security checks (basic)        | ✅   | ✅           | ✅            |
| RI / Savings Plan comparison   | ✅   | ✅           | ✅            |
| Azure cost estimation          | ❌   | ✅           | ✅            |
| GCP cost estimation            | ❌   | ✅           | ✅            |
| Compliance checks (CIS/SOC2)   | ❌   | ✅           | ✅            |
| HTML / PDF export              | ❌   | ✅           | ✅            |
| CI/CD mode (PR diff comments)  | ❌   | ❌           | ✅            |
| Historical run storage         | ❌   | ❌           | ✅            |
| Drift detection                | ❌   | ❌           | ✅            |
| `--discount` flag              | ❌   | ✅           | ✅            |

---

## Core coding rules

### General
- Python 3.11+ only. Use `match` statements, `tomllib`, modern type hints.
- All functions must have full type annotations.
- Docstrings on every public function and class (Google style).
- No `print()` anywhere except `cli.py`. Use `rich.console.Console` exclusively.
- Never hardcode prices. Always fetch from MCP or SQLite.
- All MCP calls must go through the cache layer first (`db/cache.py`). TTL is 24 hours.
- Every cost figure shown to the user must display the pricing model it came from
  (on-demand / 1yr RI / 3yr RI / Savings Plan / Spot).

### Parser rules
- Use `python-hcl2` for all HCL parsing. Never regex-parse `.tf` files.
- `var_resolver.py` must handle: `var.x`, `local.x`, `module.x` references,
  ternary expressions, and simple string interpolation.
- When a variable cannot be resolved, log a warning via Rich and substitute a
  documented default. Never crash silently.
- Always parse both `.tf` and `.tfvars` files in the target directory.

### Pricing rules
- All prices are in USD.
- Always show on-demand as the baseline, then RI/Savings Plan alternatives below.
- Data transfer costs must be calculated separately and shown as a line item.
- The disclaimer `"Estimates based on public on-demand rates. Enterprise discounts,
  Reserved Instances, and Savings Plans not included in base estimate."` must appear
  at the bottom of every report.
- If `desired_count`, `instance_count`, or replica count is resolved from a variable,
  note this assumption explicitly in the output.

### Security check rules
- Checks live in `rules.yaml`. Never hardcode check logic in Python; read from YAML.
- Severities: CRITICAL / HIGH / MEDIUM / LOW / INFO.
- CRITICAL and HIGH findings must be shown in red. MEDIUM in yellow. LOW in blue.
- Never suppress a finding without an explicit `# tfcost:ignore:RULE_ID` comment
  in the Terraform file.

### Output rules
- Terminal output uses Rich. Tables must have headers, borders, and colour-coded
  severity columns.
- JSON output must be valid, minified when piped, pretty-printed when `--pretty`.
- HTML and PDF are paid features — gate via `licence/gate.py` before rendering.
- Never output ANSI codes when stdout is not a TTY (detect with `sys.stdout.isatty()`).

### Testing rules
- Every pricing function must have a unit test with a fixture `.tf` file.
- Use `pytest`. Minimum 80% coverage on `pricing/` and `parser/` modules.
- Mock all MCP calls in tests. Never make real API calls in the test suite.
- Fixture files live in `tests/fixtures/` — one subdirectory per resource category.

---

## Dependencies (pyproject.toml)

```toml
[project]
name = "tfcost"
version = "0.1.0"
requires-python = ">=3.11"

dependencies = [
  "typer>=0.12",           # CLI framework
  "rich>=13.7",            # terminal output, tables, colours
  "python-hcl2>=4.3",      # Terraform HCL parser
  "sqlalchemy>=2.0",       # ORM for SQLite
  "alembic>=1.13",         # DB migrations
  "httpx>=0.27",           # async HTTP for MCP calls
  "pydantic>=2.6",         # data validation / schemas
  "weasyprint>=62",        # PDF export (paid tier)
  "jinja2>=3.1",           # HTML report templating
  "PyYAML>=6.0",           # rules.yaml parsing
  "click>=8.1",            # typer dependency
  "boto3>=1.34",           # optional: AWS Cost Explorer (enterprise)
]

[project.optional-dependencies]
dev = [
  "pytest>=8",
  "pytest-cov",
  "pytest-httpx",
  "ruff",
  "mypy",
]

[project.scripts]
tfcost = "tfcost.cli:app"
```

---

## Environment variables

```bash
TFCOST_LICENCE_KEY=        # licence key from tfcost.io
TFCOST_TIER=free           # override: free | sme | mid (dev only)
TFCOST_DB_PATH=~/.tfcost/tfcost.db
TFCOST_CACHE_TTL=86400     # seconds, default 24hr
TFCOST_DEFAULT_REGION=us-east-1
AWS_PROFILE=               # standard AWS credential chain
AWS_REGION=
AZURE_SUBSCRIPTION_ID=     # for Azure MCP (Phase 2)
GOOGLE_CLOUD_PROJECT=      # for GCP MCP (Phase 2)
```

---

## MCP server configuration

```python
# AWS Pricing MCP — awslabs official
AWS_PRICING_MCP_URL = "https://mcp.aws.amazon.com/pricing/v1"

# Azure Pricing MCP — Microsoft official
AZURE_PRICING_MCP_URL = "https://mcp.azure.com/retail/prices/v1"

# GCP Pricing MCP — community (verify stability before production)
GCP_PRICING_MCP_URL = "https://mcp.googleapis.com/billing/v1"
```

All MCP calls must:
1. Check SQLite cache first (TTL 24hr)
2. Fall back to live MCP on cache miss
3. Store result in cache on success
4. Never crash the CLI on MCP failure — show a warning and use last cached value

---

## Phase roadmap

| Phase | Scope                                      | Target   |
|-------|--------------------------------------------|----------|
| 1     | AWS only — compute, storage, network, DB   | Month 1–4 |
| 2     | Azure + GCP pricing, multi-cloud output    | Month 5–8 |
| 3     | Compliance (CIS, SOC2, GDPR), PDF export   | Month 7–10 |
| 4     | CI/CD mode, PR diff comments               | Month 10–14 |
| 5     | Drift detection, historical runs           | Month 14–18 |
| 6     | Web dashboard (React), team features       | Month 18–24 |

---

## What NOT to build (scope guard)

- No Terraform plan execution — read files only, never run `terraform plan`
- No cloud API write access — read-only, always
- No agent that auto-fixes Terraform — suggest only, never mutate
- No multi-user auth in Phase 1 — single developer CLI only
- No Kubernetes cost estimation in Phase 1
- No Lambda@Edge or complex CloudFront pricing in Phase 1 (flag as unsupported)
