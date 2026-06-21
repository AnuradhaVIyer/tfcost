"""Base classes and shared schemas for the pricing engine."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from decimal import Decimal

from tfcost.parser.resource_map import Resource


@dataclass
class LineItem:
    """Single cost component within a resource estimate."""
    label: str
    unit: str
    quantity: Decimal
    unit_price: Decimal
    monthly_cost: Decimal
    pricing_source: str = "static-assumption"
    price_region: str | None = None
    pricing_note: str | None = None


@dataclass
class SavingsOption:
    """RI or Savings Plan alternative pricing."""
    label: str                        # "1yr Reserved (No Upfront)"
    monthly_cost: Decimal
    savings_pct: Decimal              # vs on-demand
    upfront_cost: Decimal
    breakeven_months: int | None


@dataclass
class PriceResult:
    """Full pricing result for a single resource."""
    resource_id: str
    monthly_cost: Decimal
    annual_cost: Decimal
    line_items: list[LineItem] = field(default_factory=list)
    savings_options: list[SavingsOption] = field(default_factory=list)
    pricing_model: str = "on-demand"
    region: str = "us-east-1"
    assumptions: list[str] = field(default_factory=list)
    unsupported: bool = False         # True if resource type not yet priced
    pricing_failed: bool = False


class PricingProvider(ABC):
    """Abstract base for cloud pricing providers."""

    @abstractmethod
    def price(self, resource: Resource) -> PriceResult:
        """Return pricing for a single resource."""

    def _assumption(self, result: PriceResult, msg: str) -> None:
        result.assumptions.append(msg)

    def _unsupported(self, resource: Resource) -> PriceResult:
        return PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            unsupported=True,
            assumptions=[f"{resource.type} pricing not yet supported in Phase 1"],
        )
