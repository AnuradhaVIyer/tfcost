"""AWS compute resource pricers — EC2, ECS Fargate, EKS, Lambda."""

from decimal import Decimal
from typing import Any

from tfcost.parser.resource_map import Resource
from tfcost.pricing.aws.pricing_api_client import get_ec2_price
from tfcost.pricing.base import LineItem, PriceResult, PricingProvider

HOURS_PER_MONTH = Decimal("730")

_FARGATE_VCPU_PER_HR    = Decimal("0.04048")
_FARGATE_MEM_PER_HR     = Decimal("0.004445")
_FARGATE_STORAGE_PER_HR = Decimal("0.000111")
_FARGATE_SPOT_DISCOUNT  = Decimal("0.30")

_LAMBDA_REQUEST_PRICE  = Decimal("0.0000002")
_LAMBDA_DURATION_PRICE = Decimal("0.0000166667")

_GRAVITON_PREFIXES = ("t4g.", "m6g.", "m7g.", "c6g.", "c7g.", "r6g.", "r7g.", "x2g.")


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        return value.strip('"').strip("'")
    return value


class EC2Pricer(PricingProvider):

    def price(self, resource: Resource) -> PriceResult:
        attrs         = resource.attributes
        instance_type = _clean(_first(attrs.get("instance_types")) or attrs.get("instance_type", "t3.micro")) or "t3.micro"
        os            = "Linux"
        count         = int(_resource_count(attrs) or 1)
        region        = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        if resource.type == "aws_autoscaling_group" and not _has_asg_instance_pricing_inputs(attrs):
            self._assumption(result, "Auto Scaling Group capacity detected but launch template instance details were not resolved; priced via aws_instance/launch template resources when present")
            result.assumptions += resource.assumptions
            return result

        self._assumption(result, "EC2 priced as Linux on-demand, running 730 hours/month")

        raw    = get_ec2_price(instance_type, os, region)
        hourly = Decimal(str(raw.get("pricePerUnit", "0")))
        price_region = raw.get("priceRegion", region)
        pricing_source = raw.get("pricingSource", "aws-pricing-api" if hourly > 0 else "static-fallback")
        pricing_note = None
        if price_region != region:
            pricing_note = f"Requested {region}; priced with {price_region}"
            self._assumption(result, f"EC2 price not fetched for region {region}; showing {price_region} pricing")

        if hourly == 0:
            price_region = region
            hourly = _ec2_fallback_price(instance_type, region)
            pricing_source = "static-fallback"
            if hourly is None:
                hourly = Decimal("0.05")
                self._assumption(result, f"EC2 '{instance_type}' not in fallback table — using $0.05/hr default")
            else:
                self._assumption(result, f"EC2 price for {instance_type} not found via AWS Pricing API — using fallback rate")

        instance_monthly = hourly * HOURS_PER_MONTH * count
        result.line_items.append(LineItem(
            label=f"EC2 instance ({instance_type} × {count})",
            unit="hrs",
            quantity=HOURS_PER_MONTH * count,
            unit_price=hourly,
            monthly_cost=instance_monthly,
            pricing_source=pricing_source,
            price_region=price_region,
            pricing_note=pricing_note,
        ))

        if attrs.get("monitoring"):
            mon_cost = Decimal("3.50") * count
            result.line_items.append(LineItem(
                label="Detailed monitoring", unit="instance/mo",
                quantity=Decimal(count), unit_price=Decimal("3.50"), monthly_cost=mon_cost,
            ))

        ebs_cost = _price_root_ebs(attrs, count, price_region, pricing_source, pricing_note)
        if ebs_cost:
            result.line_items.append(ebs_cost)
        else:
            self._assumption(result, "Root EBS cost included only when root_block_device is defined")

        if attrs.get("associate_public_ip_address"):
            self._assumption(result, "Public IP assigned — egress data transfer costs not included")
        else:
            self._assumption(result, "Data transfer, public IPv4 hourly charges, and AMI licensing costs not included")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class ECSFargatePricer(PricingProvider):

    def price(self, resource: Resource) -> PriceResult:
        attrs         = resource.attributes
        desired_count = int(attrs.get("desired_count", 1) or 1)
        is_spot       = _is_fargate_spot(attrs)
        region        = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
            pricing_model="fargate-spot" if is_spot else "fargate-on-demand",
        )

        cpu_units    = int(attrs.get("cpu", 256) or 256)
        memory_mb    = int(attrs.get("memory", 512) or 512)
        ephemeral_gb = int(attrs.get("ephemeral_storage_gb", 20) or 20)

        vcpu     = Decimal(cpu_units) / 1024
        mem_gb   = Decimal(memory_mb) / 1024
        discount = _FARGATE_SPOT_DISCOUNT if is_spot else Decimal("1")

        vcpu_cost = vcpu * _FARGATE_VCPU_PER_HR * discount * HOURS_PER_MONTH * desired_count
        mem_cost  = mem_gb * _FARGATE_MEM_PER_HR * discount * HOURS_PER_MONTH * desired_count

        result.line_items.append(LineItem(
            label=f"vCPU ({vcpu} × {desired_count} tasks)", unit="vCPU-hrs",
            quantity=vcpu * HOURS_PER_MONTH * desired_count,
            unit_price=_FARGATE_VCPU_PER_HR * discount, monthly_cost=vcpu_cost,
        ))
        result.line_items.append(LineItem(
            label=f"Memory ({mem_gb} GB × {desired_count} tasks)", unit="GB-hrs",
            quantity=mem_gb * HOURS_PER_MONTH * desired_count,
            unit_price=_FARGATE_MEM_PER_HR * discount, monthly_cost=mem_cost,
        ))

        if ephemeral_gb > 20:
            extra_gb     = Decimal(ephemeral_gb - 20)
            storage_cost = extra_gb * _FARGATE_STORAGE_PER_HR * HOURS_PER_MONTH * desired_count
            result.line_items.append(LineItem(
                label=f"Ephemeral storage ({extra_gb} GB billed)", unit="GB-hrs",
                quantity=extra_gb * HOURS_PER_MONTH * desired_count,
                unit_price=_FARGATE_STORAGE_PER_HR, monthly_cost=storage_cost,
            ))

        if is_spot:
            self._assumption(result, "FARGATE_SPOT ~70% discount applied — tasks may be interrupted")
        if desired_count == 1 and not attrs.get("desired_count"):
            self._assumption(result, "desired_count not found — assumed 1")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class EKSPricer(PricingProvider):

    def price(self, resource: Resource) -> PriceResult:
        hourly  = Decimal("0.10")
        monthly = hourly * HOURS_PER_MONTH
        result  = PriceResult(
            resource_id=resource.id,
            monthly_cost=monthly,
            annual_cost=monthly * 12,
            region=resource.region,
            line_items=[LineItem(
                label="EKS control plane", unit="hrs",
                quantity=HOURS_PER_MONTH, unit_price=hourly, monthly_cost=monthly,
            )],
            assumptions=["Worker node costs priced separately via aws_eks_node_group"],
        )
        return result


class LambdaPricer(PricingProvider):

    def price(self, resource: Resource) -> PriceResult:
        attrs     = resource.attributes
        memory_mb = int(attrs.get("memory_size", 128) or 128)

        monthly_invocations = Decimal("1000000")
        avg_duration_ms     = Decimal("500")

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=resource.region,
        )
        self._assumption(result, "Lambda: assumed 1M invocations/month and 500ms avg duration")

        billable_requests = max(Decimal("0"), monthly_invocations - Decimal("1000000"))
        request_cost      = billable_requests * _LAMBDA_REQUEST_PRICE
        gb_seconds        = (Decimal(memory_mb) / 1024) * (avg_duration_ms / 1000) * monthly_invocations
        duration_cost     = gb_seconds * _LAMBDA_DURATION_PRICE

        result.line_items = [
            LineItem("Requests",  "requests",   monthly_invocations, _LAMBDA_REQUEST_PRICE,  request_cost),
            LineItem("Duration",  "GB-seconds", gb_seconds,          _LAMBDA_DURATION_PRICE, duration_cost),
        ]
        result.monthly_cost = request_cost + duration_cost
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


# ── Helpers ────────────────────────────────────────────────────────────────

def _price_root_ebs(
    attrs: dict[str, Any],
    count: int,
    region: str,
    pricing_source: str = "static-fallback",
    pricing_note: str | None = None,
) -> LineItem | None:
    rbd = attrs.get("root_block_device")
    if not rbd:
        return None
    if isinstance(rbd, list):
        rbd = rbd[0]
    vol_type     = _clean(rbd.get("volume_type", "gp3"))
    size_gb      = Decimal(str(rbd.get("volume_size", 8)))
    price_per_gb = _ebs_gb_price(vol_type, region)
    total_gb     = size_gb * count
    label        = f"Root EBS ({vol_type}, {size_gb} GB)"
    if count > 1:
        label += f" × {count}"
    return LineItem(
        label=label,
        unit="GB-mo",
        quantity=total_gb,
        unit_price=price_per_gb,
        monthly_cost=total_gb * price_per_gb,
        pricing_source=pricing_source if pricing_source != "aws-pricing-api" else "static-fallback",
        price_region=region,
        pricing_note=pricing_note,
    )


def _first(value: Any) -> Any:
    return value[0] if isinstance(value, list) and value else value


def _node_group_count(attrs: dict[str, Any]) -> Any:
    scaling = attrs.get("scaling_config")
    if isinstance(scaling, list) and scaling and isinstance(scaling[0], dict):
        return scaling[0].get("desired_size")
    if isinstance(scaling, dict):
        return scaling.get("desired_size")
    return None


def _resource_count(attrs: dict[str, Any]) -> Any:
    return (
        _node_group_count(attrs)
        or attrs.get("desired_capacity")
        or attrs.get("min_size")
        or attrs.get("count")
        or 1
    )


def _has_asg_instance_pricing_inputs(attrs: dict[str, Any]) -> bool:
    return any(
        attrs.get(key) not in (None, "", [])
        for key in ("instance_type", "instance_types", "root_block_device")
    )


def _is_fargate_spot(attrs: dict[str, Any]) -> bool:
    strategy = attrs.get("capacity_provider_strategy", [])
    if isinstance(strategy, list):
        return any(
            s.get("capacity_provider") == "FARGATE_SPOT"
            for s in strategy if isinstance(s, dict)
        )
    return False


def _ec2_fallback_price(instance_type: str, region: str) -> Decimal | None:
    return _EC2_REGION_FALLBACK.get(region, {}).get(instance_type) or _EC2_FALLBACK.get(instance_type)


def _ebs_gb_price(volume_type: str, region: str) -> Decimal:
    return _EBS_REGION_GB_PRICE.get(region, {}).get(volume_type) or _EBS_GB_PRICE.get(volume_type, Decimal("0.08"))


# ── Fallback static price tables (us-east-1 on-demand Linux) ──────────────

_EC2_FALLBACK: dict[str, Decimal] = {
    # t2
    "t2.nano": Decimal("0.0058"), "t2.micro": Decimal("0.0116"),
    "t2.small": Decimal("0.023"), "t2.medium": Decimal("0.0464"),
    "t2.large": Decimal("0.0928"), "t2.xlarge": Decimal("0.1856"),
    "t2.2xlarge": Decimal("0.3712"),
    # t3
    "t3.nano": Decimal("0.0052"), "t3.micro": Decimal("0.0104"),
    "t3.small": Decimal("0.0208"), "t3.medium": Decimal("0.0416"),
    "t3.large": Decimal("0.0832"), "t3.xlarge": Decimal("0.1664"),
    "t3.2xlarge": Decimal("0.3328"),
    # t3a
    "t3a.nano": Decimal("0.0047"), "t3a.micro": Decimal("0.0094"),
    "t3a.small": Decimal("0.0188"), "t3a.medium": Decimal("0.0376"),
    "t3a.large": Decimal("0.0752"), "t3a.xlarge": Decimal("0.1504"),
    "t3a.2xlarge": Decimal("0.3008"),
    # t4g Graviton2
    "t4g.nano": Decimal("0.0042"), "t4g.micro": Decimal("0.0084"),
    "t4g.small": Decimal("0.0168"), "t4g.medium": Decimal("0.0336"),
    "t4g.large": Decimal("0.0672"), "t4g.xlarge": Decimal("0.1344"),
    "t4g.2xlarge": Decimal("0.2688"),
    # m5
    "m5.large": Decimal("0.096"), "m5.xlarge": Decimal("0.192"),
    "m5.2xlarge": Decimal("0.384"), "m5.4xlarge": Decimal("0.768"),
    "m5.8xlarge": Decimal("1.536"), "m5.12xlarge": Decimal("2.304"),
    # m6i
    "m6i.large": Decimal("0.096"), "m6i.xlarge": Decimal("0.192"),
    "m6i.2xlarge": Decimal("0.384"), "m6i.4xlarge": Decimal("0.768"),
    # m6g Graviton2
    "m6g.large": Decimal("0.077"), "m6g.xlarge": Decimal("0.154"),
    "m6g.2xlarge": Decimal("0.308"), "m6g.4xlarge": Decimal("0.616"),
    # c5
    "c5.large": Decimal("0.085"), "c5.xlarge": Decimal("0.170"),
    "c5.2xlarge": Decimal("0.340"), "c5.4xlarge": Decimal("0.680"),
    "c5.9xlarge": Decimal("1.530"),
    # c6i
    "c6i.large": Decimal("0.085"), "c6i.xlarge": Decimal("0.170"),
    "c6i.2xlarge": Decimal("0.340"), "c6i.4xlarge": Decimal("0.680"),
    # c6g Graviton2
    "c6g.large": Decimal("0.068"), "c6g.xlarge": Decimal("0.136"),
    "c6g.2xlarge": Decimal("0.272"), "c6g.4xlarge": Decimal("0.544"),
    # r5
    "r5.large": Decimal("0.126"), "r5.xlarge": Decimal("0.252"),
    "r5.2xlarge": Decimal("0.504"), "r5.4xlarge": Decimal("1.008"),
    "r5.8xlarge": Decimal("2.016"),
    # r6i
    "r6i.large": Decimal("0.126"), "r6i.xlarge": Decimal("0.252"),
    "r6i.2xlarge": Decimal("0.504"), "r6i.4xlarge": Decimal("1.008"),
    # r6g Graviton2
    "r6g.large": Decimal("0.101"), "r6g.xlarge": Decimal("0.202"),
    "r6g.2xlarge": Decimal("0.403"), "r6g.4xlarge": Decimal("0.806"),
}

_EC2_REGION_FALLBACK: dict[str, dict[str, Decimal]] = {
    "il-central-1": {
        "t4g.medium": Decimal("0.0386"),
    },
    "eu-central-1": {
        "t4g.medium": Decimal("0.0384"),
    },
}

_EBS_GB_PRICE: dict[str, Decimal] = {
    "gp2": Decimal("0.10"), "gp3": Decimal("0.08"),
    "io1": Decimal("0.125"), "io2": Decimal("0.125"),
    "st1": Decimal("0.045"), "sc1": Decimal("0.015"),
    "standard": Decimal("0.05"),
}

_EBS_REGION_GB_PRICE: dict[str, dict[str, Decimal]] = {
    "il-central-1": {
        "gp3": Decimal("0.1056"),
    },
    "eu-central-1": {
        "gp3": Decimal("0.0952"),
    },
}
