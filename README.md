# tfcost

`tfcost` is a CLI tool for estimating Terraform cloud costs and spotting security or compliance issues before deployment.

It currently focuses on AWS Terraform resources.

## What You Get

- Monthly and annual cost estimates
- Compact terminal reports by default
- Optional detailed line-item reports
- Security findings from Terraform configuration
- Compliance failures for mapped CIS / SOC2 / GDPR controls, when enabled
- JSON and HTML output
- Pricing assumptions and verification disclaimer

## Install

If you received the Windows executable:

```cmd
tfcost.exe version
```

If you are running from source:

```cmd
python -m venv .venv
.\.venv\Scripts\activate
pip install -e .
```

## Basic Usage

Analyse a Terraform directory:

```cmd
tfcost.exe analyse path\to\terraform
```

From source:

```cmd
.\.venv\Scripts\python.exe -m tfcost.cli analyse path\to\terraform
```

By default, the report is compact. It shows:

- summary cards
- a small billable pricing table
- security findings
- failed compliance controls only, if compliance is enabled

## Detailed Report

Use `--detailed` to show the full report:

```cmd
tfcost.exe analyse path\to\terraform --detailed
```

Detailed mode adds:

- resource line items
- savings opportunities
- full compliance PASS/FAIL summary
- optimisation suggestions
- pricing assumptions

## Output Formats

Terminal:

```cmd
tfcost.exe analyse path\to\terraform --output terminal
```

JSON:

```cmd
tfcost.exe analyse path\to\terraform --output json
tfcost.exe analyse path\to\terraform --output json --pretty
```

HTML:

```cmd
tfcost.exe analyse path\to\terraform --output html
tfcost.exe analyse path\to\terraform --output html --detailed
```

HTML reports are written to:

```text
<terraform-directory>\reports\<directory-name>_report.html
```

## Common Options

| Option | Description |
| --- | --- |
| `PATH` | Directory containing Terraform `.tf` files. |
| `--output terminal` | Show a terminal report. |
| `--output json` | Print JSON to stdout. |
| `--output html` | Generate an HTML report. |
| `--detailed` | Show line items, savings, full compliance, suggestions, and assumptions. |
| `--pretty` | Pretty-print JSON output. |
| `--no-savings` | Skip savings in detailed reports. |
| `--env production` | Override detected environment label. |
| `--cloud aws` | Cloud provider. AWS is the current default. |

## Other Commands

Show version:

```cmd
tfcost.exe version
```

Show licence tier and feature availability:

```cmd
tfcost.exe licence
```

Clear cached pricing data:

```cmd
tfcost.exe update-db
```

Check AWS credentials:

```cmd
tfcost.exe auth
```

## Notes

- Free `$0` resources are hidden from the pricing table.
- Unsupported resources are shown as “not yet priced”.
- Some prices come from static assumptions or fallback tables.
- Some prices may be cached locally in SQLite.
- Cost estimates should always be verified against your cloud provider billing tools.

