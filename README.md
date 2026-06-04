# tfcost

A Python CLI tool that analyses Terraform files and produces cost estimates, security alerts, and compliance checks.

## Project Structure

```
tfcost/
├── tfcost/
│   ├── cli.py              # Typer entry point
│   ├── config.py            # Settings, licence tier, env vars
│   ├── parser/              # HCL parsing & variable resolution
│   ├── pricing/             # Pricing engine (AWS, Azure, GCP)
│   ├── savings/             # RI / Savings Plan comparisons
│   ├── security/            # Security scanner & rules
│   ├── compliance/          # CIS, GDPR, SOC2 checks
│   ├── suggestions/         # Right-sizing & optimization tips
│   ├── output/              # Rich terminal, JSON, HTML, PDF
│   ├── db/                  # SQLite cache & models
│   └── licence/             # Tier-based feature gates
├── tests/
├── pyproject.toml
└── .env.example
```

## Prerequisites

- Python 3.11+
- pip

## Setup

```bash
# Clone the repo
git clone https://github.com/your-org/tfcost.git
cd tfcost

# Create a virtual environment
python -m venv .venv

# Activate it
# Windows
.venv\Scripts\activate
# Linux/macOS
source .venv/bin/activate

# Install dependencies
pip install -r requirements.txt
```

## Usage

```bash
tfcost analyse ./infra
tfcost analyse ./infra --cloud aws
tfcost analyse ./infra --output json
tfcost savings ./infra
tfcost version
```

## Running Tests

```bash
pytest
pytest --cov=tfcost
```
