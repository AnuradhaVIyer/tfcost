"""AWS network resource pricers — ALB, CloudFront, EIP, NAT Gateway, Route53, VPN, WAF."""

from decimal import Decimal

from tfcost.parser.resource_map import Resource
from tfcost.pricing.base import LineItem, PriceResult, PricingProvider

HOURS_PER_MONTH = Decimal("730")

# Load Balancers
_LB_DEFAULT_REGION = "us-east-1"
_LB_RATES = {
    "application": {
        "us-east-1": {"hourly": Decimal("0.0225"), "lcu": Decimal("0.008")},
        "eu-central-1": {"hourly": Decimal("0.027"), "lcu": Decimal("0.008")},
    },
    "network": {
        "eu-central-1": {"hourly": Decimal("0.027"), "lcu": Decimal("0.006")},
    },
    "gateway": {
        "eu-central-1": {"hourly": Decimal("0.0147"), "lcu": Decimal("0.0042")},
    },
}

# NAT Gateway
_NAT_DEFAULT_REGION = "us-east-1"
_NAT_RATES = {
    "us-east-1": {"hourly": Decimal("0.045"), "data": Decimal("0.045")},
    "eu-central-1": {"hourly": Decimal("0.052"), "data": Decimal("0.052")},
}

# EIP
_EIP_IDLE_PER_HR   = Decimal("0.005")   # charged when not attached to running instance

# CloudFront (US/Europe first 10 TB/month pay-as-you-go tier)
_CF_DATA_PER_GB    = Decimal("0.085")
_CF_REQUESTS_PER_K = Decimal("0.0100")  # per 10K HTTP requests -> $0.001/1K; we store per-1K

# VPN
_VPN_HOURLY        = Decimal("0.05")    # per VPN connection-hour
_VPN_DATA_PER_GB   = Decimal("0.09")

# Route53
_R53_HOSTED_ZONE   = Decimal("0.50")    # per hosted zone/month (first 25)
_R53_QUERIES_PER_M = Decimal("0.40")    # per million standard queries (first 1B)

# WAF
_WAF_WEB_ACL_MONTHLY = Decimal("5.00")  # per web ACL/month
_WAF_RULE_MONTHLY    = Decimal("1.00")  # per rule/month
_WAF_REQUESTS_PER_M  = Decimal("0.60")  # per million requests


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

        rates = _load_balancer_rates(lb_type, region)
        hourly_rate = rates["hourly"]
        lb_monthly  = hourly_rate * HOURS_PER_MONTH
        result.line_items.append(LineItem(
            label=f"{lb_type.upper()} load balancer",
            unit="hrs",
            quantity=HOURS_PER_MONTH,
            unit_price=hourly_rate,
            monthly_cost=lb_monthly,
        ))

        # LCU cost — assume 1 LCU/hr as baseline
        lcu_rate = rates["lcu"]
        lcu_monthly = lcu_rate * HOURS_PER_MONTH
        result.line_items.append(LineItem(
            label="LCU usage (assumed 1 LCU/hr)",
            unit="LCU-hrs",
            quantity=HOURS_PER_MONTH,
            unit_price=lcu_rate,
            monthly_cost=lcu_monthly,
        ))

        self._assumption(result, "LCU usage assumed at 1 LCU/hr — actual cost depends on connections, bandwidth, and rules")
        if region not in _LB_RATES.get(lb_type, {}):
            self._assumption(result, f"{lb_type.upper()} pricing for {region} not in fallback table — used {_LB_DEFAULT_REGION} rates")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


def _load_balancer_rates(lb_type: str, region: str) -> dict[str, Decimal]:
    type_rates = _LB_RATES.get(lb_type) or _LB_RATES["application"]
    return type_rates.get(region) or type_rates.get(_LB_DEFAULT_REGION) or _LB_RATES["application"][_LB_DEFAULT_REGION]


class NATGatewayPricer(PricingProvider):
    """Prices aws_nat_gateway."""

    def price(self, resource: Resource) -> PriceResult:
        attrs = resource.attributes
        region = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        rates = _nat_gateway_rates(region)
        hourly_rate = rates["hourly"]
        data_rate = rates["data"]

        # Hourly charge
        hourly_monthly = hourly_rate * HOURS_PER_MONTH
        result.line_items.append(LineItem(
            label="NAT Gateway hours",
            unit="hrs",
            quantity=HOURS_PER_MONTH,
            unit_price=hourly_rate,
            monthly_cost=hourly_monthly,
        ))

        data_gb, data_source = _estimated_nat_data_gb(attrs)
        if data_gb > 0:
            data_label_prefix = "estimated" if data_source else "assumed"
            data_monthly = data_gb * data_rate
            result.line_items.append(LineItem(
                label=f"Data processing ({data_label_prefix} {data_gb} GB/month)",
                unit="GB",
                quantity=data_gb,
                unit_price=data_rate,
                monthly_cost=data_monthly,
            ))

        if data_source:
            self._assumption(result, f"NAT Gateway data processing estimated from {data_source}")
        else:
            self._assumption(result, "NAT Gateway data processing assumed at 100 GB/month per NAT Gateway")
        if region not in _NAT_RATES:
            self._assumption(result, f"NAT Gateway pricing for {region} not in fallback table — used {_NAT_DEFAULT_REGION} rates")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


def _nat_gateway_rates(region: str) -> dict[str, Decimal]:
    return _NAT_RATES.get(region) or _NAT_RATES[_NAT_DEFAULT_REGION]


def _estimated_nat_data_gb(attrs: dict) -> tuple[Decimal, str | None]:
    direct_keys = (
        "data_processing_gb",
        "nat_data_processing_gb",
        "tfcost_data_processing_gb",
    )
    for key in direct_keys:
        value = attrs.get(key)
        if value not in (None, ""):
            return Decimal(str(value)), key

    tag_keys = (
        "tfcost:data_processing_gb",
        "tfcost:nat_data_processing_gb",
        "data_processing_gb",
        "nat_data_processing_gb",
    )
    for tag_container in ("tags", "tags_all"):
        tags = attrs.get(tag_container)
        if not isinstance(tags, dict):
            continue
        for key in tag_keys:
            value = tags.get(key)
            if value not in (None, ""):
                return Decimal(str(value)), f"{tag_container}.{key}"

    return Decimal("100"), None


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
        attrs = resource.attributes
        region = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        transfer_gb, transfer_source = _estimated_cloudfront_transfer_gb(attrs)
        requests_m, requests_source = _estimated_cloudfront_requests_m(attrs)
        transfer_prefix = "estimated" if transfer_source else "assumed"
        requests_prefix = "estimated" if requests_source else "assumed"

        data_monthly = transfer_gb * _CF_DATA_PER_GB
        result.line_items.append(LineItem(
            label=f"Data transfer out ({transfer_prefix} {transfer_gb} GB/month)",
            unit="GB",
            quantity=transfer_gb,
            unit_price=_CF_DATA_PER_GB,
            monthly_cost=data_monthly,
        ))

        # $0.0100 per 10K requests = $0.001 per 1K = $1.00 per 1M
        req_unit_price = Decimal("1.00")   # per 1M requests
        req_monthly    = requests_m * req_unit_price
        result.line_items.append(LineItem(
            label=f"HTTP/S requests ({requests_prefix} {requests_m}M/month)",
            unit="per 1M req",
            quantity=requests_m,
            unit_price=req_unit_price,
            monthly_cost=req_monthly,
        ))

        if transfer_source:
            self._assumption(result, f"CloudFront data transfer estimated from {transfer_source}")
        else:
            self._assumption(result, "CloudFront data transfer assumed at 1 TB/month")
        if requests_source:
            self._assumption(result, f"CloudFront HTTP/S requests estimated from {requests_source}")
        else:
            self._assumption(result, "CloudFront HTTP/S requests assumed at 10M/month")
        self._assumption(result, "Actual cost depends on price class, viewer location, origin shield, and real traffic")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


def _estimated_cloudfront_transfer_gb(attrs: dict) -> tuple[Decimal, str | None]:
    direct_keys = (
        "data_transfer_gb",
        "transfer_gb",
        "cloudfront_data_transfer_gb",
        "tfcost_data_transfer_gb",
    )
    for key in direct_keys:
        value = attrs.get(key)
        if value not in (None, ""):
            return Decimal(str(value)), key

    tag_keys = (
        "tfcost:data_transfer_gb",
        "tfcost:cloudfront_data_transfer_gb",
        "data_transfer_gb",
        "cloudfront_data_transfer_gb",
    )
    for tag_container in ("tags", "tags_all"):
        tags = attrs.get(tag_container)
        if not isinstance(tags, dict):
            continue
        for key in tag_keys:
            value = tags.get(key)
            if value not in (None, ""):
                return Decimal(str(value)), f"{tag_container}.{key}"

    return Decimal("1024"), None


def _estimated_cloudfront_requests_m(attrs: dict) -> tuple[Decimal, str | None]:
    direct_keys = (
        "requests_m",
        "requests_millions",
        "cloudfront_requests_m",
        "tfcost_requests_m",
    )
    for key in direct_keys:
        value = attrs.get(key)
        if value not in (None, ""):
            return Decimal(str(value)), key

    tag_keys = (
        "tfcost:requests_m",
        "tfcost:cloudfront_requests_m",
        "requests_m",
        "cloudfront_requests_m",
    )
    for tag_container in ("tags", "tags_all"):
        tags = attrs.get(tag_container)
        if not isinstance(tags, dict):
            continue
        for key in tag_keys:
            value = tags.get(key)
            if value not in (None, ""):
                return Decimal(str(value)), f"{tag_container}.{key}"

    return Decimal("10"), None


class WAFPricer(PricingProvider):
    """Prices aws_wafv2_web_acl using baseline AWS WAF charges."""

    def price(self, resource: Resource) -> PriceResult:
        attrs = resource.attributes
        region = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        result.line_items.append(LineItem(
            label="Web ACL",
            unit="acl-mo",
            quantity=Decimal("1"),
            unit_price=_WAF_WEB_ACL_MONTHLY,
            monthly_cost=_WAF_WEB_ACL_MONTHLY,
        ))

        rules, rules_source = _estimated_waf_rules(attrs)
        if rules:
            rule_monthly = Decimal(rules) * _WAF_RULE_MONTHLY
            result.line_items.append(LineItem(
                label=f"Rules (estimated {rules})",
                unit="rule-mo",
                quantity=Decimal(rules),
                unit_price=_WAF_RULE_MONTHLY,
                monthly_cost=rule_monthly,
            ))

        requests_m, requests_source = _estimated_waf_requests_m(attrs)
        if requests_m > 0:
            request_monthly = requests_m * _WAF_REQUESTS_PER_M
            result.line_items.append(LineItem(
                label=f"Web requests (estimated {requests_m}M/month)",
                unit="per 1M req",
                quantity=requests_m,
                unit_price=_WAF_REQUESTS_PER_M,
                monthly_cost=request_monthly,
            ))

        if rules_source:
            self._assumption(result, f"AWS WAF paid rule count estimated from {rules_source}")
        else:
            self._assumption(result, "AWS WAF paid rule charges not included unless waf_rules is provided")
        if requests_source:
            self._assumption(result, f"AWS WAF requests estimated from {requests_source}")
        else:
            self._assumption(result, "AWS WAF request charges not included unless waf_requests_m is provided")
        self._assumption(result, "WAF estimate includes web ACL, rule, and request charges; Bot Control, Fraud Control, CAPTCHA, Challenge, Marketplace managed rules, extra WCUs, oversized body inspection, and logging are not included")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class WAFRuleGroupPricer(PricingProvider):
    """Prices aws_wafv2_rule_group using contained rule charges."""

    def price(self, resource: Resource) -> PriceResult:
        rules = _count_waf_rules(resource.attributes)
        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=resource.region,
        )

        if rules:
            rule_monthly = Decimal(rules) * _WAF_RULE_MONTHLY
            result.line_items.append(LineItem(
                label=f"Rules in rule group ({rules})",
                unit="rule-mo",
                quantity=Decimal(rules),
                unit_price=_WAF_RULE_MONTHLY,
                monthly_cost=rule_monthly,
            ))

        self._assumption(result, "WAF rule group estimate includes contained rule charges only; web ACL request charges are priced on aws_wafv2_web_acl")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost = result.monthly_cost * 12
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


def _count_waf_rules(attrs: dict) -> int:
    rules = attrs.get("rule") or attrs.get("rules")
    if isinstance(rules, list):
        return len(rules)
    if isinstance(rules, dict):
        return len(rules)
    return 0


def _estimated_waf_rules(attrs: dict) -> tuple[int, str | None]:
    direct_keys = ("waf_rules", "paid_rules", "tfcost_waf_rules")
    for key in direct_keys:
        value = attrs.get(key)
        if value not in (None, ""):
            return int(value), key

    tag_keys = tuple(f"tfcost:{key}" for key in direct_keys) + direct_keys
    for tag_container in ("tags", "tags_all"):
        tags = attrs.get(tag_container)
        if not isinstance(tags, dict):
            continue
        for key in tag_keys:
            value = tags.get(key)
            if value not in (None, ""):
                return int(value), f"{tag_container}.{key}"

    return 0, None


def _estimated_waf_requests_m(attrs: dict) -> tuple[Decimal, str | None]:
    direct_keys = ("waf_requests_m", "requests_m", "tfcost_waf_requests_m")
    for key in direct_keys:
        value = attrs.get(key)
        if value not in (None, ""):
            return Decimal(str(value)), key

    tag_keys = tuple(f"tfcost:{key}" for key in direct_keys) + direct_keys
    for tag_container in ("tags", "tags_all"):
        tags = attrs.get(tag_container)
        if not isinstance(tags, dict):
            continue
        for key in tag_keys:
            value = tags.get(key)
            if value not in (None, ""):
                return Decimal(str(value)), f"{tag_container}.{key}"

    return Decimal("0"), None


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

        queries_m, queries_source = _estimated_route53_queries_m(attrs)
        if not is_private and queries_m > 0:
            query_monthly = queries_m * _R53_QUERIES_PER_M
            result.line_items.append(LineItem(
                label=f"DNS queries (estimated {queries_m}M/month)",
                unit="per 1M queries",
                quantity=queries_m,
                unit_price=_R53_QUERIES_PER_M,
                monthly_cost=query_monthly,
            ))
            self._assumption(result, f"Route53 queries estimated from {queries_source}")
        elif not is_private:
            self._assumption(result, "Route53 query costs not included unless route53_queries_m/dns_queries_m is provided")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


def _estimated_route53_queries_m(attrs: dict) -> tuple[Decimal, str | None]:
    direct_keys = ("route53_queries_m", "dns_queries_m", "queries_m", "tfcost_route53_queries_m")
    for key in direct_keys:
        value = attrs.get(key)
        if value not in (None, ""):
            return Decimal(str(value)), key

    tag_keys = tuple(f"tfcost:{key}" for key in direct_keys) + direct_keys
    for tag_container in ("tags", "tags_all"):
        tags = attrs.get(tag_container)
        if not isinstance(tags, dict):
            continue
        for key in tag_keys:
            value = tags.get(key)
            if value not in (None, ""):
                return Decimal(str(value)), f"{tag_container}.{key}"

    return Decimal("0"), None
