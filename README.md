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
| `--usage-config path\to\tfcost.yml` | Load external runtime usage estimates. |
| `--cloud aws` | Cloud provider. AWS is the current default. |

## External Usage Estimates

Some cloud costs depend on runtime usage that is not declared in Terraform, such as S3 stored GB, EFS stored GB, CloudFront traffic, WAF requests, NAT data processing, or cross-AZ traffic. Put those values in a tfcost usage config instead of hardcoding them in shared Terraform modules.

By default, `analyse` looks for one of these files in the Terraform directory:

```text
tfcost.yml
tfcost.yaml
.tfcost.yml
.tfcost.yaml
```

You can also pass a file explicitly:

```cmd
tfcost.exe analyse path\to\terraform --usage-config path\to\tfcost.yml
```

Example:

```yaml
usage:
  default:
    aws_s3_bucket:
      storage_gb: 100
    aws_efs_file_system:
      storage_gb: 100

  prod:
    aws_s3_bucket:
      storage_gb: 500
      put_requests_k: 0
      get_requests_k: 0
    aws_efs_file_system:
      storage_gb: 250
      inter_az_transfer_gb: 50
    aws_db_instance:
      inter_az_transfer_gb: 200
    aws_cloudfront_distribution:
      data_transfer_gb: 1024
      requests_m: 10
    aws_nat_gateway:
      data_processing_total_gb: 5
    aws_wafv2_web_acl:
      waf_rules: 0
      waf_requests_m: 0

  dev:
    aws_s3_bucket:
      storage_gb: 25
    aws_cloudfront_distribution:
      data_transfer_gb: 100
      requests_m: 1
    aws_nat_gateway:
      data_processing_total_gb: 0
```

Use `--env prod` or rely on environment detection from tfvars/path names. If no environment is detected, `default` is used. Environment-specific values override `default`.

Keys can be resource types, such as `aws_s3_bucket`, when every resource of that type should use the same estimate. For a one-off exception, use a full resource ID such as `aws_s3_bucket.assets`; resource IDs override resource-type values.

For `aws_nat_gateway`, use `data_processing_total_gb` when the value is the total across all NAT Gateways. tfcost divides it across the NAT Gateway resources. You can still use `data_processing_gb` for a per-gateway value.

## Runtime Usage Assumptions

When Terraform does not contain a usage value and no usage config is provided, `tfcost` uses conservative defaults and shows them in `--detailed` assumptions.

| Resource | Default assumption | Override key |
| --- | --- | --- |
| `aws_s3_bucket` | 100 GB Standard storage. PUT/GET request costs are not included by default. | `storage_gb`, `put_requests_k`, `get_requests_k` |
| `aws_efs_file_system` | 100 GB Standard storage. Cross-AZ transfer is not included unless provided. | `storage_gb`, `standard_storage_gb`, `ia_storage_gb`, `inter_az_transfer_gb` |
| `aws_nat_gateway` | 100 GB data processing per NAT Gateway, plus hourly NAT Gateway charge. | `data_processing_gb`, `data_processing_total_gb` |
| `aws_cloudfront_distribution` | 1 TB data transfer out and 10M HTTP/S requests. | `data_transfer_gb`, `requests_m` |
| `aws_wafv2_web_acl` | Web ACL fee only. Paid rule and request charges are not included unless provided. | `waf_rules`, `waf_requests_m` |
| `aws_db_instance` | Terraform allocated storage is priced separately. Multi-AZ replication traffic is free; application cross-AZ traffic is not included unless provided. | `inter_az_transfer_gb` |
| `aws_route53_zone` | Hosted zone fee only. DNS query costs are not included unless provided. | `route53_queries_m`, `dns_queries_m` |
| EC2 root EBS | Root EBS is included only when `root_block_device` is present; ASG/root volumes scale with desired capacity/count when known. | Terraform `root_block_device` |

Region-aware fallback rates are currently maintained for common resources in `us-east-1` and `eu-central-1`. If live AWS pricing cannot be fetched, `tfcost` uses those fallback tables and prints an assumption/warning when a region or SKU is missing.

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

The workflow runs on `windows-latest`, installs Python 3.11, installs project dependencies and PyInstaller, builds `dist\tfcost.exe` with required package data included, packages it inside `tfcost-<version>-windows-x64.zip`, and uploads it to the release tagged with the version you entered.
