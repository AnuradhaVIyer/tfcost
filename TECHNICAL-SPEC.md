# TECHNICAL-SPEC.md — tfcost

**Version:** 0.1.0
**Last updated:** May 2026
**Status:** Phase 1 — AWS

---

## 1. Overview

tfcost is a local-first Python CLI that reads Terraform (`.tf`) and variable
(`.tfvars`) files and produces:

- **Cost estimates** — per resource, per category, and total monthly/annual
- **Savings analysis** — Reserved Instance and Savings Plan alternatives with break-even
- **Security alerts** — misconfigured resources flagged by severity
- **Compliance checks** — CIS, SOC2, GDPR flags (paid tier)
- **Suggestions** — right-sizing, instance swap, cheaper region, data transfer tips

All pricing data is fetched live from cloud provider MCP servers and cached locally
in SQLite for 24 hours. No Terraform files or infrastructure data ever leave the
developer's machine.

---

## 2. System architecture

```
┌─────────────────────────────────────────────────────────┐
│                    Developer machine                     │
│                                                          │
│  $ tfcost analyse ./infra                                │
│         │                                                │
│         ▼                                                │
│  ┌─────────────┐    ┌──────────────┐                    │
│  │  CLI layer   │    │ Licence gate │                    │
│  │  (Typer)    │───▶│  (gate.py)  │                    │
│  └──────┬──────┘    └──────────────┘                    │
│         │                                                │
│         ▼                                                │
│  ┌─────────────────────────────────────────────┐        │
│  │              Parser layer                    │        │
│  │   hcl_reader → var_resolver → resource_map  │        │
│  └──────────────────────┬──────────────────────┘        │
│                         │                                │
│         ┌───────────────┼───────────────┐               │
│         ▼               ▼               ▼               │
│  ┌─────────────┐ ┌─────────────┐ ┌───────────┐         │
│  │   Pricing   │ │  Security   │ │Compliance │         │
│  │   engine   │ │   scanner   │ │  checker  │         │
│  └──────┬──────┘ └──────┬──────┘ └─────┬─────┘         │
│         │               │              │                 │
│         ▼               └──────────────┘                │
│  ┌─────────────────────────────────────────────┐        │
│  │           Suggestion engine                  │        │
│  └──────────────────────┬──────────────────────┘        │
│                         │                                │
│         ┌───────────────┼──────────────────┐            │
│         ▼               ▼                  ▼            │
│   ┌──────────┐   ┌──────────┐   ┌──────────────┐       │
│   │ Terminal │   │   JSON   │   │  HTML / PDF  │       │
│   │  (Rich)  │   │          │   │  (paid tier) │       │
│   └──────────┘   └──────────┘   └──────────────┘       │
│                                                          │
│  ┌───────────────────────────────────────────────┐      │
│  │              Data layer                        │      │
│  │  SQLite (cache + GCP/Azure) + MCP clients     │      │
│  └───────────────────────────────────────────────┘      │
└─────────────────────────────────────────────────────────┘
                         │
          ┌──────────────┼──────────────┐
          ▼              ▼              ▼
   AWS Pricing     Azure Pricing    GCP Billing
   MCP (official)  MCP (official)   MCP (community)
```

---

## 3. Parser layer

### 3.1 HCL reader (`parser/hcl_reader.py`)

Uses `python-hcl2` to parse all `.tf` files in the target directory recursively.

```python
def read_tf_directory(path: Path) -> dict[str, Any]:
    """
    Reads all .tf and .tfvars files in path.
    Returns merged dict of all resource blocks, variable definitions,
    locals, and outputs.
    """
```

**Behaviour:**
- Recursively walks the directory
- Parses `.tf` files first, then `.tfvars` to resolve variables
- Merges all resource blocks into a single flat dict keyed by `resource_type.resource_name`
- Ignores `.terraform/` directory
- On parse error: logs warning with filename and line number, continues with remaining files

### 3.2 Variable resolver (`parser/var_resolver.py`)

Resolves Terraform references to concrete values.

**Handles:**
| Reference type | Example | Resolution strategy |
|---|---|---|
| `var.x` | `var.instance_type` | Look up in `.tfvars`, then variable default |
| `local.x` | `local.env` | Evaluate locals block |
| `module.x.y` | `module.vpc.id` | Flag as unresolvable, use placeholder |
| Ternary | `var.env == "prod" ? 5 : 1` | Evaluate if both sides are literals |
| String interpolation | `"${var.region}-subnet"` | Resolve inner var |
| Count/for_each | `count = var.replicas` | Resolve var, default to 1 |

**On unresolvable reference:**
- Substitute documented default (e.g. `desired_count = 1`)
- Add to `assumptions[]` list in output
- Show assumption note in terminal output

### 3.3 Resource map (`parser/resource_map.py`)

Maps parsed HCL resource blocks to internal `Resource` schema objects.

```python
@dataclass
class Resource:
    id: str                     # "aws_instance.web"
    type: str                   # "aws_instance"
    name: str                   # "web"
    cloud: str                  # "aws"
    region: str                 # "us-east-1"
    attributes: dict[str, Any]  # raw resolved attributes
    references: list[str]       # other resource IDs this depends on
    assumptions: list[str]      # unresolved vars substituted with defaults
```

**Reference resolution:** When `aws_ecs_service` references `aws_ecs_task_definition`,
the resource map must link them so the pricing engine can follow the chain.

---

## 4. Pricing engine

### 4.1 Provider base class (`pricing/base.py`)

```python
from abc import ABC, abstractmethod

class PricingProvider(ABC):

    @abstractmethod
    async def get_price(self, resource: Resource) -> PriceResult:
        """Fetch price for a single resource."""

    @abstractmethod
    async def get_savings_options(self, resource: Resource) -> list[SavingsOption]:
        """Fetch RI/Savings Plan alternatives."""
```

```python
@dataclass
class PriceResult:
    resource_id: str
    monthly_cost: Decimal
    annual_cost: Decimal
    line_items: list[LineItem]      # breakdown: compute, storage, transfer
    pricing_model: str              # "on-demand"
    region: str
    assumptions: list[str]
    disclaimer: str

@dataclass
class LineItem:
    label: str
    unit: str
    quantity: Decimal
    unit_price: Decimal
    monthly_cost: Decimal

@dataclass
class SavingsOption:
    label: str                      # "1yr Reserved (No upfront)"
    monthly_cost: Decimal
    savings_percent: Decimal
    breakeven_months: int | None
    upfront_cost: Decimal
```

### 4.2 AWS MCP client (`pricing/aws/mcp_client.py`)

```python
async def query_aws_pricing(
    service: str,
    filters: dict[str, str],
    region: str = "us-east-1"
) -> dict[str, Any]:
    """
    Query AWS Pricing MCP server.
    Checks SQLite cache first (TTL 24hr).
    Falls back to live MCP on cache miss.
    Never raises — returns last cached value on MCP failure.
    """
```

**Cache key format:** `aws:{service}:{region}:{sha256(filters)}`

### 4.3 AWS resource pricers

#### Compute (`pricing/aws/compute.py`)

**`aws_instance`**

Attributes extracted:
```
instance_type      → pricing dimension (e.g. "m5.2xlarge")
ami                → determines OS (Linux vs Windows pricing)
tenancy            → default | dedicated | host
placement.region   → region (fall back to provider region)
ebs_optimized      → no cost impact but noted
monitoring         → detailed monitoring $3.50/instance/month
root_block_device  → EBS volume pricing
count / for_each   → multiplier
```

Price formula:
```
monthly = instance_price_per_hour × 730 × count
        + ebs_storage_gb × ebs_price_per_gb
        + (detailed_monitoring ? 3.50 : 0)
```

**`aws_autoscaling_group`**

Extract `min_size`, `max_size`, `desired_capacity`.
Price on `desired_capacity` (or `min_size` if desired not set).
Note in output: *"ASG sized at desired_capacity=N. Actual cost varies with scaling events."*

**`aws_ecs_service` + `aws_ecs_task_definition`** (Fargate)

```
launch_type              → FARGATE | EC2 | EXTERNAL
desired_count            → task multiplier
task_definition ref      → follow to aws_ecs_task_definition
  cpu                    → vCPUs (value ÷ 1024)
  memory                 → GB (value ÷ 1024)
  ephemeral_storage      → GB above 20GB free tier
capacity_provider        → FARGATE_SPOT if present
```

Price formula (Fargate):
```
monthly = (cpu/1024 × 0.04048 + memory/1024 × 0.004445) × 730 × desired_count
        + max(0, ephemeral_gb - 20) × 0.000111 × 730 × desired_count
```

**`aws_eks_cluster`**

```
Control plane: $0.10/hr flat = $73/month
Worker nodes:  price via linked aws_eks_node_group → instance_type
```

**`aws_lambda_function`**

```
memory_size              → MB (128–10240)
timeout                  → seconds
reserved_concurrent_executions → note only

Assumptions needed (not in tf):
  monthly_invocations    → default 1,000,000 (flag assumption)
  avg_duration_ms        → default 500ms (flag assumption)
```

Price formula:
```
requests_cost = max(0, invocations - 1_000_000) × 0.0000002
compute_cost  = invocations × (duration_ms/1000) × (memory_mb/1024) × 0.0000166667
monthly       = requests_cost + compute_cost
```

#### Storage (`pricing/aws/storage.py`)

**`aws_s3_bucket`**

```
Attributes: acceleration_status, versioning, intelligent_tiering config
Assumptions needed: storage_gb (default 100, flag), monthly_requests (flag),
                    egress_gb (default 10, flag)

Tiers:
  Standard:    $0.023/GB (first 50TB), $0.022/GB (next 450TB)
  IA:          $0.0125/GB
  Glacier:     $0.004/GB
  Intelligent: $0.023/GB monitored + $0.0025/1000 objects/month
```

**`aws_ebs_volume`**

```
type: gp2 | gp3 | io1 | io2 | st1 | sc1
size: GB
iops: (io1/io2 only — billed separately above 3000 IOPS baseline)
throughput: (gp3 only — billed above 125 MB/s baseline)

Prices (us-east-1):
  gp3: $0.08/GB + $0.005/provisioned IOPS above 3000 + $0.04/MB/s above 125
  io2: $0.125/GB + $0.065/IOPS (first 32000) + $0.046/IOPS (32001-64000)
  st1: $0.045/GB
  sc1: $0.015/GB
```

**`aws_efs_file_system`**

```
performance_mode: generalPurpose | maxIO
throughput_mode:  bursting | provisioned | elastic
provisioned_throughput_in_mibps: (if provisioned)

Prices:
  Standard storage: $0.30/GB/month
  IA storage:       $0.025/GB/month
  Provisioned throughput: $6.00/MB/s/month above bursting baseline
```

#### Networking (`pricing/aws/network.py`)

**`aws_nat_gateway`**

```
Price: $0.045/hr + $0.045/GB processed (both directions)
Assumption: data_processed_gb = 100/month (flag — this is the most mis-estimated cost)
monthly = 0.045 × 730 + data_processed_gb × 0.045
        = $32.85 fixed + variable data charge
```

Flag with ⚠ HIGH IMPACT — NAT Gateway is the most common surprise bill item.

**`aws_lb` (ALB)**

```
load_balancer_type: application | network | gateway
internal: true | false

ALB price:
  $0.008/hr + $0.008/LCU/hr
  LCU = max(new_connections/25, active_connections/3000,
            processed_bytes_gb/1, rule_evaluations/1000)
  Assumption: 1 LCU default (flag)

NLB price:
  $0.008/hr + $0.006/NLCU/hr
```

**`aws_cloudfront_distribution`**

```
Price_out (first 10TB): $0.0085/GB
Price_requests (HTTP):  $0.0075/10,000
Price_requests (HTTPS): $0.0100/10,000
Assumptions: monthly_transfer_gb = 100, monthly_requests = 1,000,000 (flag both)
```

**`aws_eip`** (Elastic IP)

```
In use with running instance: free
Not associated / instance stopped: $0.005/hr = $3.65/month
Flag: always warn about unattached EIPs
```

#### Database (`pricing/aws/database.py`)

**`aws_db_instance`**

```
engine:        mysql | postgres | oracle | sqlserver | mariadb
instance_class: db.t3.micro → db.r6g.16xlarge
multi_az:      doubles instance cost
storage_type:  gp2 | gp3 | io1
allocated_storage: GB
backup_retention_period: >0 means backup storage cost
```

Price formula:
```
monthly = instance_price × 730 × (2 if multi_az else 1)
        + storage_gb × storage_price
        + (backup_gb × 0.095 if backup_retention > 0)
```

RI available: 1yr and 3yr, no upfront / partial / all upfront. Always show comparison.

**`aws_rds_cluster`** (Aurora)

```
engine: aurora-mysql | aurora-postgresql
engine_mode: provisioned | serverless | serverlessv2

Provisioned: price per instance (via aws_rds_cluster_instance)
Serverless v2: $0.12/ACU/hr (min_capacity to max_capacity range)
Serverless v1: $0.06/ACU/hr

Storage: $0.10/GB/month (auto-grows)
I/O: $0.20/million requests
Backup: included up to DB size, $0.021/GB above
```

**`aws_dynamodb_table`**

```
billing_mode: PAY_PER_REQUEST | PROVISIONED

PAY_PER_REQUEST:
  WRU: $1.25/million
  RRU: $0.25/million
  Assumption: 1M writes, 5M reads/month (flag)

PROVISIONED:
  write_capacity: WCU × $0.00065/hr
  read_capacity:  RCU × $0.00013/hr

Storage: $0.25/GB/month
Global tables replication: additional write cost per replica region
```

Flag DynamoDB Global Tables with ⚠ — replication writes multiply cost by region count.

**`aws_elasticache_cluster` / `aws_elasticache_replication_group`**

```
node_type:        cache.t3.micro → cache.r6g.16xlarge
num_cache_nodes:  count multiplier
engine:           redis | memcached
automatic_failover_enabled: adds standby node cost
```

RI available: 1yr and 3yr.

#### Data transfer (`pricing/aws/data_transfer.py`)

Data transfer is cross-cutting. After all resources are priced, the data transfer
analyser looks at the combination of resources and infers transfer costs.

```python
def analyse_data_transfer(resources: list[Resource]) -> list[LineItem]:
    """
    Infers likely data transfer costs from resource topology.

    Checks:
    - EC2 → internet egress (flag if no CloudFront in front)
    - Cross-AZ transfers (EC2 in AZ-a → RDS in AZ-b)
    - NAT Gateway processed data
    - S3 → internet (flag if no CloudFront)
    - CloudFront → internet (cheapest egress path)
    """
```

**Egress price tiers (us-east-1):**
```
First 10 TB/month:  $0.09/GB
Next 40 TB/month:   $0.085/GB
Next 100 TB/month:  $0.07/GB
```

**Cross-AZ transfer:** $0.01/GB each direction.
**Cross-region transfer:** $0.02–$0.09/GB depending on regions.

---

## 5. Savings engine

### 5.1 Reserved Instance calculator (`savings/reserved.py`)

For every RI-eligible resource, generate a comparison table:

```python
@dataclass
class ReservedOption:
    term: str           # "1yr" | "3yr"
    payment: str        # "No Upfront" | "Partial Upfront" | "All Upfront"
    upfront_cost: Decimal
    monthly_cost: Decimal
    effective_hourly: Decimal
    vs_ondemand_savings_pct: Decimal
    breakeven_months: int
```

**RI-eligible resources:** `aws_instance`, `aws_db_instance`, `aws_rds_cluster_instance`,
`aws_elasticache_cluster`, `aws_elasticache_replication_group`, `aws_redshift_cluster`,
`aws_eks_node_group`, `aws_efs_file_system`.

### 5.2 Break-even calculator (`savings/breakeven.py`)

```python
def breakeven_months(
    upfront: Decimal,
    monthly_ondemand: Decimal,
    monthly_reserved: Decimal
) -> int:
    """
    Returns number of months until upfront cost is recovered
    vs continuing on on-demand.

    breakeven = upfront / (monthly_ondemand - monthly_reserved)
    """
```

### 5.3 Savings Plan calculator (`savings/savings_plan.py`)

Compute Savings Plans apply across EC2, Fargate, and Lambda.
Show as a separate row: "Compute Savings Plan (1yr): X% saving".

---

## 6. Security scanner

### 6.1 Rules definition (`security/rules.yaml`)

```yaml
rules:
  - id: SEC001
    name: "Open security group — all traffic"
    resource: aws_security_group
    severity: CRITICAL
    check: "ingress.from_port == 0 and ingress.to_port == 0 and ingress.cidr_blocks contains '0.0.0.0/0'"
    message: "Security group allows all inbound traffic. Restrict to required ports only."
    cis: "4.1"

  - id: SEC002
    name: "Public S3 bucket"
    resource: aws_s3_bucket
    severity: CRITICAL
    check: "acl == 'public-read' or acl == 'public-read-write'"
    message: "S3 bucket is publicly readable. Enable Block Public Access."
    cis: "2.1.2"

  - id: SEC003
    name: "EBS volume not encrypted"
    resource: aws_ebs_volume
    severity: HIGH
    check: "encrypted != true"
    message: "EBS volume is not encrypted at rest."
    cis: "2.2.1"

  - id: SEC004
    name: "RDS not encrypted"
    resource: aws_db_instance
    severity: HIGH
    check: "storage_encrypted != true"
    message: "RDS instance storage is not encrypted."
    cis: "2.3.1"

  - id: SEC005
    name: "RDS publicly accessible"
    resource: aws_db_instance
    severity: CRITICAL
    check: "publicly_accessible == true"
    message: "RDS instance is publicly accessible from the internet."
    cis: "2.3.2"

  - id: SEC006
    name: "SSH open to internet"
    resource: aws_security_group
    severity: HIGH
    check: "ingress.from_port <= 22 and ingress.to_port >= 22 and ingress.cidr_blocks contains '0.0.0.0/0'"
    message: "Port 22 (SSH) is open to the internet. Restrict to known IPs or use SSM."
    cis: "4.2"

  - id: SEC007
    name: "CloudTrail not enabled"
    resource: aws_cloudtrail
    severity: HIGH
    check: "enable_logging != true"
    message: "CloudTrail logging is disabled."
    cis: "3.1"

  - id: SEC008
    name: "Unattached Elastic IP"
    resource: aws_eip
    severity: LOW
    check: "instance == null and network_interface == null"
    message: "Elastic IP is not attached to any resource and is incurring charges ($3.65/month)."

  - id: SEC009
    name: "NAT Gateway in single AZ"
    resource: aws_nat_gateway
    severity: MEDIUM
    check: "count(aws_nat_gateway) < count(distinct availability_zones)"
    message: "Single NAT Gateway creates an AZ dependency. Consider one per AZ for production."

  - id: SEC010
    name: "DynamoDB point-in-time recovery disabled"
    resource: aws_dynamodb_table
    severity: MEDIUM
    check: "point_in_time_recovery.enabled != true"
    message: "DynamoDB PITR is disabled. Enable for production tables."
```

### 6.2 Check engine (`security/checks.py`)

```python
def run_security_checks(resources: list[Resource]) -> list[Finding]:
    """
    Runs all rules from rules.yaml against the parsed resource list.
    Returns findings sorted by severity (CRITICAL first).
    Respects # tfcost:ignore:RULE_ID inline suppressions.
    """

@dataclass
class Finding:
    rule_id: str
    rule_name: str
    severity: Severity          # CRITICAL | HIGH | MEDIUM | LOW | INFO
    resource_id: str
    message: str
    cis_reference: str | None
    suppressed: bool
```

---

## 7. Compliance checker

### 7.1 CIS AWS Foundations Benchmark (`compliance/cis.py`)

Checks mapped to CIS AWS Foundations Benchmark v1.5:

| CIS Control | Check |
|---|---|
| 1.4 | Root account access key does not exist |
| 1.9 | MFA enabled on root account |
| 2.1.1 | S3 Block Public Access enabled |
| 2.1.2 | S3 bucket versioning enabled |
| 2.2.1 | EBS volumes encrypted |
| 2.3.1 | RDS encrypted at rest |
| 2.3.2 | RDS not publicly accessible |
| 3.1 | CloudTrail enabled in all regions |
| 4.1 | No unrestricted inbound on 0.0.0.0/0 |
| 4.2 | No unrestricted SSH (port 22) |
| 4.3 | No unrestricted RDP (port 3389) |

### 7.2 SOC2 flags (`compliance/soc2.py`)

Flag resources that commonly fail SOC2 Type II audits:
- Unencrypted storage (EBS, RDS, S3)
- Missing access logging (S3 server access logs, ALB access logs)
- CloudWatch log retention < 365 days
- Secrets in plaintext (tag value scanning)
- Missing backup configuration

### 7.3 GDPR flags (`compliance/gdpr.py`)

- Data stored outside EU regions flagged if `gdpr_scope = true` config is set
- Unencrypted data stores
- No data retention policy (DynamoDB TTL not set)
- Logging of personal data without retention limit

---

## 8. Suggestion engine

```python
@dataclass
class Suggestion:
    resource_id: str
    category: str           # "right-sizing" | "instance-swap" | "region" | "architecture"
    priority: str           # "HIGH" | "MEDIUM" | "LOW"
    title: str
    description: str
    estimated_monthly_saving: Decimal | None
    action: str             # specific change to make
```

**Built-in suggestion rules:**

| Trigger | Suggestion |
|---|---|
| EC2 `t2.*` instance | Upgrade to `t3.*` — same price, better performance |
| EC2 `m5.*` with no RI | Switch to 1yr RI — show saving |
| NAT Gateway with high assumed transfer | Consider VPC endpoints for S3/DynamoDB — free |
| Multiple NAT Gateways | Confirm intentional — if dev env, single NAT saves cost |
| RDS `db.t3.micro` multi-AZ | Overkill for dev — consider single-AZ |
| S3 without Intelligent Tiering | Enable if access patterns are unpredictable |
| EBS `gp2` volume | Migrate to `gp3` — 20% cheaper, better baseline performance |
| EFS without IA transition | Enable lifecycle policy to move cold files to IA |
| DynamoDB `PROVISIONED` with low capacity | Consider `PAY_PER_REQUEST` for variable workloads |
| CloudFront missing in front of S3/EC2 | Add CloudFront — reduces egress cost by ~90% |
| ALB with single target | Check if ALB is needed or if direct EC2 suffices |
| ECS Fargate without Spot | Consider FARGATE_SPOT for fault-tolerant tasks |

---

## 9. Output layer

### 9.1 Terminal output (`output/terminal.py`)

Uses Rich library. Structure of a full report:

```
┌─────────────────────────────────────────────────────────┐
│  tfcost  v0.1.0  •  ./infra  •  AWS  •  us-east-1      │
└─────────────────────────────────────────────────────────┘

  COST ESTIMATE
  ┌──────────────────────────────┬──────────┬───────────┐
  │ Resource                     │ Monthly  │ Annual    │
  ├──────────────────────────────┼──────────┼───────────┤
  │ aws_instance.web (m5.xlarge) │  $140.16 │ $1,681.92 │
  │ aws_db_instance.main         │  $198.72 │ $2,384.64 │
  │ aws_nat_gateway.main         │   $77.85 │   $934.20 │
  │ aws_s3_bucket.assets         │   $23.00 │   $276.00 │
  │ Data transfer (est.)         │   $45.00 │   $540.00 │
  ├──────────────────────────────┼──────────┼───────────┤
  │ TOTAL                        │  $484.73 │ $5,816.76 │
  └──────────────────────────────┴──────────┴───────────┘

  SAVINGS OPPORTUNITIES
  aws_instance.web — switch to 1yr Reserved saves $51.66/mo (▼37%)
                     Break-even: 4.3 months
  aws_db_instance.main — 1yr RI saves $73.52/mo (▼37%)

  SECURITY FINDINGS  (3 issues)
  ● CRITICAL  SEC005  aws_db_instance.main — RDS publicly accessible
  ● HIGH      SEC003  aws_ebs_volume.data — EBS not encrypted
  ● MEDIUM    SEC009  aws_nat_gateway.main — Single AZ dependency

  SUGGESTIONS  (2)
  ↗ HIGH  aws_ebs_volume.data — Migrate gp2 → gp3, save $4.80/mo
  ↗ MED   aws_s3_bucket.assets — Add CloudFront to reduce egress cost

  ASSUMPTIONS MADE
  • aws_s3_bucket.assets: storage_gb assumed 100GB (not in tfvars)
  • aws_nat_gateway.main: data_processed_gb assumed 100GB/month

  Estimates based on AWS public on-demand rates · us-east-1 · May 2026
  Prices exclude enterprise discounts, RIs, and Savings Plans unless shown above.
```

### 9.2 JSON output (`output/json_renderer.py`)

```json
{
  "tfcost_version": "0.1.0",
  "generated_at": "2026-05-21T10:30:00Z",
  "cloud": "aws",
  "region": "us-east-1",
  "summary": {
    "total_monthly_usd": 484.73,
    "total_annual_usd": 5816.76,
    "resource_count": 5,
    "finding_count": 3,
    "suggestion_count": 2
  },
  "resources": [...],
  "findings": [...],
  "suggestions": [...],
  "assumptions": [...],
  "disclaimer": "Estimates based on public on-demand rates..."
}
```

### 9.3 HTML / PDF (`output/html_renderer.py`, `output/pdf_renderer.py`)

- Paid tier only — gate via `licence/gate.py`
- HTML: Jinja2 template, self-contained single file, no external dependencies
- PDF: WeasyPrint from the HTML template
- Includes all tables, savings comparison, findings, and assumptions
- Branded with tfcost header and timestamp

---

## 10. Database layer

### 10.1 Models (`db/models.py`)

```python
class PriceCache(Base):
    __tablename__ = "price_cache"
    cache_key: str          # primary key
    service: str
    region: str
    payload: str            # JSON
    fetched_at: datetime
    expires_at: datetime    # fetched_at + TTL

class Run(Base):
    __tablename__ = "runs"  # paid tier — historical runs
    id: int
    run_at: datetime
    path: str
    cloud: str
    region: str
    total_monthly_usd: Decimal
    result_json: str

class ComplianceRule(Base):
    __tablename__ = "compliance_rules"
    id: str                 # "CIS-2.1.1"
    framework: str          # "CIS" | "SOC2" | "GDPR"
    title: str
    description: str
    severity: str
    updated_at: datetime
```

### 10.2 Cache strategy (`db/cache.py`)

```
1. compute cache_key = f"{cloud}:{service}:{region}:{sha256(filters)}"
2. SELECT from price_cache WHERE cache_key = ? AND expires_at > NOW()
3. If hit → return cached payload
4. If miss → call MCP → store with expires_at = NOW() + TTL → return payload
5. If MCP fails → SELECT most recent expired record → return with staleness warning
```

---

## 11. Licence gate

```python
# licence/gate.py

TIER_FEATURES = {
    "free": {
        "clouds": ["aws"],
        "compliance": False,
        "export_html": False,
        "export_pdf": False,
        "cicd_mode": False,
        "history": False,
        "drift": False,
        "discount_flag": False,
        "max_resources": 25,
    },
    "sme": {
        "clouds": ["aws", "azure", "gcp"],
        "compliance": True,
        "export_html": True,
        "export_pdf": True,
        "cicd_mode": False,
        "history": False,
        "drift": False,
        "discount_flag": True,
        "max_resources": None,
    },
    "mid": {
        "clouds": ["aws", "azure", "gcp"],
        "compliance": True,
        "export_html": True,
        "export_pdf": True,
        "cicd_mode": True,
        "history": True,
        "drift": True,
        "discount_flag": True,
        "max_resources": None,
    }
}

def require_feature(feature: str) -> None:
    """
    Checks if current tier supports feature.
    Raises LicenceError with upgrade message if not.
    """
```

Licence key validation: HMAC-based offline validation. Key encodes tier + expiry +
customer ID. No phone-home required for validation — works fully offline.

---

## 12. CI/CD mode (paid — Phase 4)

```bash
tfcost analyse ./infra --cicd --base-branch main
```

In CI/CD mode:
1. Run analysis on current branch
2. Run analysis on base branch (from git)
3. Diff the two results
4. Output a markdown table suitable for a GitHub PR comment
5. Exit with code 1 if any CRITICAL security finding is new (configurable)

GitHub Actions example:
```yaml
- name: tfcost
  run: tfcost analyse ./infra --cicd --base-branch ${{ github.base_ref }}
  env:
    TFCOST_LICENCE_KEY: ${{ secrets.TFCOST_LICENCE_KEY }}
```

---

## 13. Testing strategy

### Structure
```
tests/
  fixtures/
    compute/   ec2_basic.tf, ec2_spot.tf, ecs_fargate.tf, eks.tf
    storage/   s3_basic.tf, ebs_gp3.tf, efs.tf
    network/   nat_gateway.tf, alb.tf, cloudfront.tf
    database/  rds_mysql.tf, aurora.tf, dynamodb.tf, elasticache.tf
    security/  open_sg.tf, public_s3.tf, unencrypted_rds.tf
    vars/      basic.tfvars, prod.tfvars
```

### Coverage targets
| Module | Target |
|---|---|
| `parser/` | 90% |
| `pricing/aws/` | 85% |
| `security/` | 95% |
| `compliance/` | 85% |
| `savings/` | 90% |
| `output/` | 70% |

### Key test cases
- Variable resolution: `var.x`, ternary, unresolvable (default substitution)
- Resource reference chains: ECS service → task definition
- MCP cache hit vs miss vs failure fallback
- Licence gate: free tier resource limit, paid feature block
- Security checks: each rule fires correctly on fixture
- RI savings: correct percentage and break-even for known instance types

---

## 14. Release and distribution

```bash
pip install tfcost          # PyPI
brew install tfcost         # Homebrew tap (Phase 2)
```

**PyPI package:** Single wheel, no native extensions, pure Python.
**Auto-update:** `tfcost update-db` updates compliance rules and GCP/Azure prices.
**Version pinning:** Semantic versioning. `tfcost version` shows CLI version + DB version.

---

## 15. Known limitations (Phase 1)

- Lambda@Edge pricing not supported (complex — deferred)
- Spot pricing shown as 30-day average estimate, not real-time
- Module references (`module.vpc.id`) resolved to placeholder — flagged in output
- `count` and `for_each` with complex expressions resolved to 1 — flagged
- Data transfer costs are estimates based on assumptions — flagged
- Windows EC2 licensing premium calculated separately (flag if AMI is Windows)
- Reserved Instance prices fetched for us-east-1 by default; other regions
  may vary slightly
- Multi-account or Terraform workspace scenarios not supported in Phase 1
