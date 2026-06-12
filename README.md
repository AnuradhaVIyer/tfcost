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

## Prerequisites

Before installing `tfcost`, make sure you have:

- A Windows machine if you are using `tfcost.exe`.
- Terraform configuration files (`.tf`) to analyse.
- An AWS account for AWS cost and security checks.
- An AWS IAM access key ID and secret access key for a user or role with read access to pricing and account metadata.
- AWS credentials configured through one of the standard AWS methods:

```cmd
aws configure
```

You can also set credentials with environment variables:

```cmd
set AWS_ACCESS_KEY_ID=your_access_key_id
set AWS_SECRET_ACCESS_KEY=your_secret_access_key
set AWS_DEFAULT_REGION=us-east-1
```

To verify credentials:

```cmd
tfcost.exe auth
```

For source installs, you also need:

- Python 3.11 or newer.
- Git, if you are cloning the repository.

## Install On Windows

If you received the Windows executable:

```cmd
tfcost.exe version
```

Release ZIP files use a versioned archive name such as `tfcost-0.1.0-windows-x64.zip`.
The executable inside is `tfcost.exe`.

```cmd
.\tfcost.exe version
.\tfcost.exe analyse path\to\terraform
```

## Install From Source

If you are running from source:

```cmd
python -m venv .venv
.\.venv\Scripts\activate
pip install -e .
```

Then run:

```cmd
tfcost version
tfcost analyse path\to\terraform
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

## License

`tfcost` is licensed under the Apache License 2.0. Copyright 2026 tfcost contributors. See [LICENSE](LICENSE).

## Build A Windows Release

This repository includes a manual GitHub Actions workflow for building `tfcost.exe`.

1. Open the repository in GitHub.
2. Go to **Actions**.
3. Select **Build Windows Release**.
4. Click **Run workflow**.
5. Enter a version such as `0.1.0`.
6. Download `tfcost.exe` or `tfcost-<version>-windows-x64.zip` from the workflow artifact or from the generated GitHub release.

The workflow runs on `windows-latest`, installs Python 3.11, installs project dependencies and PyInstaller, builds `dist\tfcost.exe` with the `python-hcl2` grammar data included, packages it inside `tfcost-<version>-windows-x64.zip`, and uploads it to the release tagged with the version you entered.
