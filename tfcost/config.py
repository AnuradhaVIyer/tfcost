"""Global configuration and settings for tfcost."""

import os
from pathlib import Path

# ── Paths ──────────────────────────────────────────────────────────────────
HOME_DIR = Path.home() / ".tfcost"
HOME_DIR.mkdir(exist_ok=True)

DB_PATH = Path(os.getenv("TFCOST_DB_PATH", str(HOME_DIR / "tfcost.db")))

# ── Pricing ────────────────────────────────────────────────────────────────
DEFAULT_REGION = os.getenv("TFCOST_DEFAULT_REGION", "us-east-1")
CACHE_TTL_SECONDS = int(os.getenv("TFCOST_CACHE_TTL", "86400"))  # 24hr

# ── MCP server URLs ────────────────────────────────────────────────────────
AWS_PRICING_MCP_URL = "https://mcp.aws.amazon.com/pricing/v1"
AZURE_PRICING_MCP_URL = "https://mcp.azure.com/retail/prices/v1"
GCP_PRICING_MCP_URL = "https://mcp.googleapis.com/billing/v1"

# ── Licence ────────────────────────────────────────────────────────────────
LICENCE_KEY = os.getenv("TFCOST_LICENCE_KEY", "")
TIER = os.getenv("TFCOST_TIER", "free")  # free | sme | mid

# ── Disclaimer ─────────────────────────────────────────────────────────────
DISCLAIMER = (
    "Estimates based on public on-demand rates. "
    "Enterprise discounts, Reserved Instances, and Savings Plans "
    "not included in base estimate. "
    "Always verify computed costs against your cloud provider billing tools."
)

COPYRIGHT = "Copyright © tfcost"
