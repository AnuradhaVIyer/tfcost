"""AWS network resource pricers — ALB, CloudFront, EIP, NAT Gateway, Route53, VPN."""

from decimal import Decimal

from tfcost.parser.resource_map import Resource
from tfcost.pricing.base import LineItem, PriceResult, PricingProvider

HOURS_PER_MONTH = Decimal("730")

# ALB
_ALB_HOURLY        = Decimal("0.008")    # per ALB-hour
_ALB_LCU_PER_HOUR  = Decimal("0.008")   # per LCU-hour (assumed 1 LCU)

# NAT Gateway
_NAT_HOURLY        = Decimal("0.045")
_NAT_DATA_PER_GB   = Decimal("0.045")

# EIP
_EIP_IDLE_PER_HR   = Decimal("0.005")   # charged when not attached to running instance

# CloudFront (us-east-1 / price class all)
_CF_DATA_PER_GB    = Decimal("0.0085")  # first 10 TB/month
_CF_REQUESTS_PER_K = Decimal("0.0100")  # per 10K HTTP requests -> $0.001/1K; we store per-1K

# VPN
_VPN_HOURLY        = Decimal("0.05")    # per VPN connection-hour
_VPN_DATA_PER_GB   = Decimal("0.09")

# Route53
_R53_HOSTED_ZONE   = Decimal("0.50")    # per hosted zone/month (first 25)
_R53_QUERIES_PER_M = Decimal("0.40")    # per million standard queries (first 1B)


class ALBPricer(PricingProvider):
    """Prices aws_lb / aws_alb (Application Load Balancer)."""

    def price(self, resource: Resource) -> PriceResult:
        attrs    = resource.attributes
        lb_type  = (attrs.get("load_balancer_type") or "application").lower()
        region   = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        # NLB hourly rate is same; GLB slightly different — use ALB rate as default
        hourly_rate = _ALB_HOURLY
        lb_monthly  = hourly_rate * HOURS_PER_MONTH
        result.line_items.append(LineItem(
            label=f"{lb_type.upper()} load balancer",
            unit="hrs",
            quantity=HOURS_PER_MONTH,
            unit_price=hourly_rate,
            monthly_cost=lb_monthly,
        ))

        # LCU cost — assume 1 LCU/hr as baseline
        lcu_monthly = _ALB_LCU_PER_HOUR * HOURS_PER_MONTH
        result.line_items.append(LineItem(
            label="LCU usage (assumed 1 LCU/hr)",
            unit="LCU-hrs",
            quantity=HOURS_PER_MONTH,
            unit_price=_ALB_LCU_PER_HOUR,
            monthly_cost=lcu_monthly,
        ))

        self._assumption(result, "LCU usage assumed at 1 LCU/hr — actual cost depends on connections, bandwidth, and rules")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class NATGatewayPricer(PricingProvider):
    """Prices aws_nat_gateway."""

    def price(self, resource: Resource) -> PriceResult:
        region = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        # Hourly charge
        hourly_monthly = _NAT_HOURLY * HOURS_PER_MONTH
        result.line_items.append(LineItem(
            label="NAT Gateway hours",
            unit="hrs",
            quantity=HOURS_PER_MONTH,
            unit_price=_NAT_HOURLY,
            monthly_cost=hourly_monthly,
        ))

        # Data processing — assume 100 GB/month
        assumed_gb     = Decimal("100")
        data_monthly   = assumed_gb * _NAT_DATA_PER_GB
        result.line_items.append(LineItem(
            label="Data processing (assumed 100 GB/month)",
            unit="GB",
            quantity=assumed_gb,
            unit_price=_NAT_DATA_PER_GB,
            monthly_cost=data_monthly,
        ))

        self._assumption(result, "NAT Gateway data processing assumed at 100 GB/month")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class EIPPricer(PricingProvider):
    """Prices aws_eip — charged only when idle (not attached to running instance)."""

    def price(self, resource: Resource) -> PriceResult:
        attrs      = resource.attributes
        # If instance_id present in TF it will be attached — assume idle otherwise
        is_idle    = not bool(attrs.get("instance") or attrs.get("network_interface_id"))
        region     = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        if is_idle:
            idle_monthly = _EIP_IDLE_PER_HR * HOURS_PER_MONTH
            result.line_items.append(LineItem(
                label="EIP (idle, not attached to running instance)",
                unit="hrs",
                quantity=HOURS_PER_MONTH,
                unit_price=_EIP_IDLE_PER_HR,
                monthly_cost=idle_monthly,
            ))
            self._assumption(result, "EIP assumed idle — charged at $0.005/hr; no charge if attached to running instance")
        else:
            self._assumption(result, "EIP attached to instance — no idle charge; data transfer costs not included")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class CloudFrontPricer(PricingProvider):
    """Prices aws_cloudfront_distribution."""

    def price(self, resource: Resource) -> PriceResult:
        region = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        # Assume 1 TB data transfer and 10M HTTP requests/month
        assumed_tb       = Decimal("1")
        assumed_gb       = assumed_tb * 1024
        assumed_requests = Decimal("10")   # millions

        data_monthly = assumed_gb * _CF_DATA_PER_GB
        result.line_items.append(LineItem(
            label="Data transfer out (assumed 1 TB/month)",
            unit="GB",
            quantity=assumed_gb,
            unit_price=_CF_DATA_PER_GB,
            monthly_cost=data_monthly,
        ))

        # $0.0100 per 10K requests = $0.001 per 1K = $1.00 per 1M
        req_unit_price = Decimal("1.00")   # per 1M requests
        req_monthly    = assumed_requests * req_unit_price
        result.line_items.append(LineItem(
            label="HTTP/S requests (assumed 10M/month)",
            unit="per 1M req",
            quantity=assumed_requests,
            unit_price=req_unit_price,
            monthly_cost=req_monthly,
        ))

        self._assumption(result, "CloudFront: assumed 1 TB/month data transfer and 10M requests/month")
        self._assumption(result, "Actual cost depends on price class, origin shield, and real traffic")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class VPNPricer(PricingProvider):
    """Prices aws_vpn_connection."""

    def price(self, resource: Resource) -> PriceResult:
        region = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        # Connection hours
        conn_monthly = _VPN_HOURLY * HOURS_PER_MONTH
        result.line_items.append(LineItem(
            label="VPN connection hours",
            unit="hrs",
            quantity=HOURS_PER_MONTH,
            unit_price=_VPN_HOURLY,
            monthly_cost=conn_monthly,
        ))

        # Data transfer — assume 100 GB/month
        assumed_gb   = Decimal("100")
        data_monthly = assumed_gb * _VPN_DATA_PER_GB
        result.line_items.append(LineItem(
            label="Data transfer (assumed 100 GB/month)",
            unit="GB",
            quantity=assumed_gb,
            unit_price=_VPN_DATA_PER_GB,
            monthly_cost=data_monthly,
        ))

        self._assumption(result, "VPN data transfer assumed at 100 GB/month")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class Route53Pricer(PricingProvider):
    """Prices aws_route53_zone."""

    def price(self, resource: Resource) -> PriceResult:
        attrs      = resource.attributes
        is_private = bool(attrs.get("vpc"))   # private zone if vpc block present
        region     = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        # Hosted zone fee
        zone_monthly = _R53_HOSTED_ZONE
        result.line_items.append(LineItem(
            label=f"Hosted zone ({'private' if is_private else 'public'})",
            unit="zone-mo",
            quantity=Decimal("1"),
            unit_price=_R53_HOSTED_ZONE,
            monthly_cost=zone_monthly,
        ))

        if not is_private:
            # DNS queries — assume 1M/month
            assumed_m    = Decimal("1")
            query_monthly = assumed_m * _R53_QUERIES_PER_M
            result.line_items.append(LineItem(
                label="DNS queries (assumed 1M/month)",
                unit="per 1M queries",
                quantity=assumed_m,
                unit_price=_R53_QUERIES_PER_M,
                monthly_cost=query_monthly,
            ))
            self._assumption(result, "Route53 queries assumed at 1M/month")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result