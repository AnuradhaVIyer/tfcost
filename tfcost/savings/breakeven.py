"""Break-even calculator for Reserved Instance upfront costs."""

from decimal import Decimal


def breakeven_months(
    upfront: Decimal,
    monthly_ondemand: Decimal,
    monthly_reserved: Decimal,
) -> int | None:
    """
    Returns months until upfront cost is recovered vs staying on-demand.
    Returns None if there is no upfront cost (no-upfront RI).
    """
    if upfront <= 0:
        return None
    monthly_saving = monthly_ondemand - monthly_reserved
    if monthly_saving <= 0:
        return None
    return int((upfront / monthly_saving).to_integral_value()) + 1