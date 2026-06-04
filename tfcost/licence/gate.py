"""Licence gate — tier checks and feature flags."""

from tfcost.config import TIER

TIER_FEATURES: dict[str, dict] = {
    "free": {
        "clouds":         ["aws"],
        "compliance":     False,
        "export_html":    False,
        "export_pdf":     False,
        "cicd_mode":      False,
        "history":        False,
        "drift":          False,
        "discount_flag":  False,
        "max_resources":  25,
    },
    "sme": {
        "clouds":         ["aws", "azure", "gcp"],
        "compliance":     True,
        "export_html":    True,
        "export_pdf":     True,
        "cicd_mode":      False,
        "history":        False,
        "drift":          False,
        "discount_flag":  True,
        "max_resources":  None,
    },
    "mid": {
        "clouds":         ["aws", "azure", "gcp"],
        "compliance":     True,
        "export_html":    True,
        "export_pdf":     True,
        "cicd_mode":      True,
        "history":        True,
        "drift":          True,
        "discount_flag":  True,
        "max_resources":  None,
    },
}


class LicenceError(Exception):
    pass


def current_tier() -> str:
    return TIER if TIER in TIER_FEATURES else "free"


def features() -> dict:
    return TIER_FEATURES[current_tier()]


def require(feature: str) -> None:
    """Raise LicenceError if current tier does not support feature."""
    if not features().get(feature):
        tier = current_tier()
        needed = _tier_needed_for(feature)
        raise LicenceError(
            f"'{feature}' is not available on the {tier} tier. "
            f"Upgrade to {needed} at tfcost.io to unlock this feature."
        )


def max_resources() -> int | None:
    return features().get("max_resources")


def _tier_needed_for(feature: str) -> str:
    for tier in ("sme", "mid"):
        if TIER_FEATURES[tier].get(feature):
            return tier
    return "mid"