"""AWS compute resource pricers — EC2, ECS Fargate, EKS, Lambda."""

from decimal import Decimal
from typing import Any

from tfcost.parser.resource_map import Resource
from tfcost.pricing.aws.mcp_client import get_ec2_price, query_aws_pricing
from tfcost.pricing.base import LineItem, PriceResult, PricingProvider

HOURS_PER_MONTH = Decimal("730")

# Fargate per-resource rates (us-east-1) — used as fallback if MCP unavailable
_FARGATE_VCPU_PER_HR = Decimal("0.04048")
_FARGATE_MEM_PER_HR = Decimal("0.004445")
_FARGATE_STORAGE_PER_HR = Decimal("0.000111")  # per GB above 20 GB free
_FARGATE_SPOT_DISCOUNT = Decimal("0.30")        # ~70% savings

# Lambda
_LAMBDA_REQUEST_PRICE = Decimal("0.0000002")    # per request after 1M free
_LAMBDA_DURATION_PRICE = Decimal("0.0000166667")  # per GB-second


def _clean(value: Any) -> Any:
    """Strip surrounding quotes that hcl2 sometimes leaves on string values."""
    if isinstance(value, str):
        return value.strip('"').strip("'")
    return value


class EC2Pricer(PricingProvider):

    def price(self, resource: Resource) -> PriceResult:
        attrs = resource.attributes
        instance_type = _clean(attrs.get("instance_type", "t3.micro")) or "t3.micro"
        os = "Linux"  # default; Windows detection via AMI tag is Phase 2
        count = int(attrs.get("count", 1) or 1)
        region = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        # Instance hours
        raw = get_ec2_price(instance_type, os, region)
        print("DEBUG raw:", raw)  # add this temporarily
        hourly = Decimal(str(raw.get("pricePerUnit", "0")))

        if hourly == 0:
            hourly = _EC2_FALLBACK.get(instance_type, Decimal("0.05"))
            if instance_type not in _EC2_FALLBACK:
                self._assumption(result, f"EC2 instance type '{instance_type}' not in fallback table — using $0.05/hr default")
            else:
                self._assumption(result, f"EC2 price for {instance_type} not found via MCP — using fallback rate")

        instance_monthly = hourly * HOURS_PER_MONTH * count
        result.line_items.append(LineItem(
            label=f"EC2 instance ({instance_type} × {count})",
            unit="hrs",
            quantity=HOURS_PER_MONTH * count,
            unit_price=hourly,
            monthly_cost=instance_monthly,
        ))

        # Detailed monitoring
        if attrs.get("monitoring"):
            mon_cost = Decimal("3.50") * count
            result.line_items.append(LineItem(
                label="Detailed monitoring",
                unit="instance/mo",
                quantity=Decimal(count),
                unit_price=Decimal("3.50"),
                monthly_cost=mon_cost,
            ))

        # Root EBS volume
        ebs_cost = _price_root_ebs(attrs, result)
        if ebs_cost:
            result.line_items.append(ebs_cost)

        # EIP — warn if present
        if attrs.get("associate_public_ip_address"):
            self._assumption(result, "Public IP assigned — egress data transfer costs not included")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class ECSFargatePricer(PricingProvider):
    """Prices aws_ecs_service when launch_type=FARGATE, joined with task definition."""

    def price(self, resource: Resource) -> PriceResult:
        attrs = resource.attributes
        desired_count = int(attrs.get("desired_count", 1) or 1)
        is_spot = _is_fargate_spot(attrs)
        region = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
            pricing_model="fargate-spot" if is_spot else "fargate-on-demand",
        )

        # Task definition attrs merged in by the engine before calling pricer
        cpu_units = int(attrs.get("cpu", 256) or 256)
        memory_mb = int(attrs.get("memory", 512) or 512)
        ephemeral_gb = int(attrs.get("ephemeral_storage_gb", 20) or 20)

        vcpu = Decimal(cpu_units) / 1024
        mem_gb = Decimal(memory_mb) / 1024

        vcpu_rate = _FARGATE_VCPU_PER_HR * (_FARGATE_SPOT_DISCOUNT if is_spot else Decimal("1"))
        mem_rate = _FARGATE_MEM_PER_HR * (_FARGATE_SPOT_DISCOUNT if is_spot else Decimal("1"))

        vcpu_cost = vcpu * vcpu_rate * HOURS_PER_MONTH * desired_count
        mem_cost = mem_gb * mem_rate * HOURS_PER_MONTH * desired_count

        result.line_items.append(LineItem(
            label=f"vCPU ({vcpu} × {desired_count} tasks)",
            unit="vCPU-hrs",
            quantity=vcpu * HOURS_PER_MONTH * desired_count,
            unit_price=vcpu_rate,
            monthly_cost=vcpu_cost,
        ))
        result.line_items.append(LineItem(
            label=f"Memory ({mem_gb} GB × {desired_count} tasks)",
            unit="GB-hrs",
            quantity=mem_gb * HOURS_PER_MONTH * desired_count,
            unit_price=mem_rate,
            monthly_cost=mem_cost,
        ))

        # Ephemeral storage above 20 GB free tier
        if ephemeral_gb > 20:
            extra_gb = Decimal(ephemeral_gb - 20)
            storage_cost = extra_gb * _FARGATE_STORAGE_PER_HR * HOURS_PER_MONTH * desired_count
            result.line_items.append(LineItem(
                label=f"Ephemeral storage ({ephemeral_gb} GB, {extra_gb} GB billed)",
                unit="GB-hrs",
                quantity=extra_gb * HOURS_PER_MONTH * desired_count,
                unit_price=_FARGATE_STORAGE_PER_HR,
                monthly_cost=storage_cost,
            ))

        if is_spot:
            self._assumption(result, "FARGATE_SPOT pricing applied (~70% discount) — tasks may be interrupted")
        if desired_count == 1 and not attrs.get("desired_count"):
            self._assumption(result, "desired_count not found — assumed 1")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class EKSPricer(PricingProvider):
    """Prices EKS control plane. Worker nodes priced as EC2 separately."""

    def price(self, resource: Resource) -> PriceResult:
        # Control plane: flat $0.10/hr
        hourly = Decimal("0.10")
        monthly = hourly * HOURS_PER_MONTH

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=monthly,
            annual_cost=monthly * 12,
            region=resource.region,
            line_items=[LineItem(
                label="EKS control plane",
                unit="hrs",
                quantity=HOURS_PER_MONTH,
                unit_price=hourly,
                monthly_cost=monthly,
            )],
            assumptions=["Worker node costs priced separately via aws_eks_node_group"],
        )
        return result


class LambdaPricer(PricingProvider):

    def price(self, resource: Resource) -> PriceResult:
        attrs = resource.attributes
        memory_mb = int(attrs.get("memory_size", 128) or 128)
        timeout_s = int(attrs.get("timeout", 3) or 3)

        # We don't know invocation count from TF — use assumptions
        monthly_invocations = Decimal("1000000")
        avg_duration_ms = Decimal("500")

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=resource.region,
        )
        self._assumption(result, "Lambda: assumed 1M invocations/month and 500ms avg duration")

        # Requests (first 1M free)
        billable_requests = max(Decimal("0"), monthly_invocations - Decimal("1000000"))
        request_cost = billable_requests * _LAMBDA_REQUEST_PRICE

        # Duration (GB-seconds)
        gb_seconds = (Decimal(memory_mb) / 1024) * (avg_duration_ms / 1000) * monthly_invocations
        duration_cost = gb_seconds * _LAMBDA_DURATION_PRICE

        result.line_items = [
            LineItem("Requests", "requests", monthly_invocations, _LAMBDA_REQUEST_PRICE, request_cost),
            LineItem("Duration", "GB-seconds", gb_seconds, _LAMBDA_DURATION_PRICE, duration_cost),
        ]
        result.monthly_cost = request_cost + duration_cost
        result.annual_cost = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


# ── Helpers ────────────────────────────────────────────────────────────────

def _price_root_ebs(attrs: dict[str, Any], result: PriceResult) -> LineItem | None:
    rbd = attrs.get("root_block_device")
    if not rbd:
        return None
    if isinstance(rbd, list):
        rbd = rbd[0]
    vol_type = _clean(rbd.get("volume_type", "gp3"))
    size_gb = Decimal(str(rbd.get("volume_size", 8)))
    price_per_gb = _EBS_GB_PRICE.get(vol_type, Decimal("0.08"))
    return LineItem(
        label=f"Root EBS ({vol_type}, {size_gb} GB)",
        unit="GB-mo",
        quantity=size_gb,
        unit_price=price_per_gb,
        monthly_cost=size_gb * price_per_gb,
    )


def _is_fargate_spot(attrs: dict[str, Any]) -> bool:
    strategy = attrs.get("capacity_provider_strategy", [])
    if isinstance(strategy, list):
        return any(
            s.get("capacity_provider") == "FARGATE_SPOT"
            for s in strategy if isinstance(s, dict)
        )
    return False


# ── Fallback static price tables ───────────────────────────────────────────

_EC2_FALLBACK: dict[str, Decimal] = {
    # t2
    "t2.nano":     Decimal("0.0058"),
    "t2.micro":    Decimal("0.0116"),
    "t2.small":    Decimal("0.023"),
    "t2.medium":   Decimal("0.0464"),
    "t2.large":    Decimal("0.0928"),
    "t2.xlarge":   Decimal("0.1856"),
    "t2.2xlarge":  Decimal("0.3712"),
    # t3
    "t3.nano":     Decimal("0.0052"),
    "t3.micro":    Decimal("0.0104"),
    "t3.small":    Decimal("0.0208"),
    "t3.medium":   Decimal("0.0416"),
    "t3.large":    Decimal("0.0832"),
    "t3.xlarge":   Decimal("0.1664"),
    "t3.2xlarge":  Decimal("0.3328"),
    # t3a
    "t3a.nano":    Decimal("0.0047"),
    "t3a.micro":   Decimal("0.0094"),
    "t3a.small":   Decimal("0.0188"),
    "t3a.medium":  Decimal("0.0376"),
    "t3a.large":   Decimal("0.0752"),
    "t3a.xlarge":  Decimal("0.1504"),
    "t3a.2xlarge": Decimal("0.3008"),
    # m5
    "m5.large":    Decimal("0.096"),
    "m5.xlarge":   Decimal("0.192"),
    "m5.2xlarge":  Decimal("0.384"),
    "m5.4xlarge":  Decimal("0.768"),
    "m5.8xlarge":  Decimal("1.536"),
    "m5.12xlarge": Decimal("2.304"),
    # m6i
    "m6i.large":   Decimal("0.096"),
    "m6i.xlarge":  Decimal("0.192"),
    "m6i.2xlarge": Decimal("0.384"),
    "m6i.4xlarge": Decimal("0.768"),
    # c5
    "c5.large":    Decimal("0.085"),
    "c5.xlarge":   Decimal("0.170"),
    "c5.2xlarge":  Decimal("0.340"),
    "c5.4xlarge":  Decimal("0.680"),
    "c5.9xlarge":  Decimal("1.530"),
    # c6i
    "c6i.large":   Decimal("0.085"),
    "c6i.xlarge":  Decimal("0.170"),
    "c6i.2xlarge": Decimal("0.340"),
    "c6i.4xlarge": Decimal("0.680"),
    # r5
    "r5.large":    Decimal("0.126"),
    "r5.xlarge":   Decimal("0.252"),
    "r5.2xlarge":  Decimal("0.504"),
    "r5.4xlarge":  Decimal("1.008"),
    "r5.8xlarge":  Decimal("2.016"),
    # r6i
    "r6i.large":   Decimal("0.126"),
    "r6i.xlarge":  Decimal("0.252"),
    "r6i.2xlarge": Decimal("0.504"),
    "r6i.4xlarge": Decimal("1.008"),
}

_EBS_GB_PRICE: dict[str, Decimal] = {
    "gp2":      Decimal("0.10"),
    "gp3":      Decimal("0.08"),
    "io1":      Decimal("0.125"),
    "io2":      Decimal("0.125"),
    "st1":      Decimal("0.045"),
    "sc1":      Decimal("0.015"),
    "standard": Decimal("0.05"),
}