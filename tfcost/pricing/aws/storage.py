"""AWS storage resource pricers — S3, EBS, EFS, ECR."""

from decimal import Decimal

from tfcost.parser.resource_map import Resource
from tfcost.pricing.base import LineItem, PriceResult, PricingProvider

HOURS_PER_MONTH = Decimal("730")

# S3 (us-east-1)
_S3_STORAGE_FIRST_50TB  = Decimal("0.023")   # per GB-month, first 50 TB
_S3_REQUESTS_PUT_PER_K  = Decimal("0.005")   # per 1,000 PUT/COPY/POST/LIST
_S3_REQUESTS_GET_PER_K  = Decimal("0.0004")  # per 1,000 GET/SELECT

# EBS (us-east-1)
_EBS_GB_PRICE: dict[str, Decimal] = {
    "gp2":      Decimal("0.10"),
    "gp3":      Decimal("0.08"),
    "io1":      Decimal("0.125"),
    "io2":      Decimal("0.125"),
    "st1":      Decimal("0.045"),
    "sc1":      Decimal("0.015"),
    "standard": Decimal("0.05"),
}
_EBS_IOPS_IO1_PER_IOPS = Decimal("0.065")
_EBS_IOPS_IO2_PER_IOPS = Decimal("0.065")

# EFS (us-east-1)
_EFS_STANDARD_PER_GB   = Decimal("0.30")
_EFS_IA_PER_GB         = Decimal("0.025")
_EFS_THROUGHPUT_PER_MB = Decimal("6.00")

# ECR private repositories
_ECR_STORAGE_PER_GB  = Decimal("0.10")   # per GB-month
_ECR_TRANSFER_PER_GB = Decimal("0.09")   # data transfer out (pulls) per GB


class S3Pricer(PricingProvider):

    def price(self, resource: Resource) -> PriceResult:
        attrs  = resource.attributes
        region = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        assumed_gb      = Decimal("100")
        storage_monthly = assumed_gb * _S3_STORAGE_FIRST_50TB
        result.line_items.append(LineItem(
            label="S3 storage (assumed 100 GB, Standard)",
            unit="GB-mo",
            quantity=assumed_gb,
            unit_price=_S3_STORAGE_FIRST_50TB,
            monthly_cost=storage_monthly,
        ))

        put_k       = Decimal("100")
        get_k       = Decimal("1000")
        result.line_items.append(LineItem(
            label="PUT/COPY/POST/LIST requests (assumed 100K/month)",
            unit="per 1K req",
            quantity=put_k,
            unit_price=_S3_REQUESTS_PUT_PER_K,
            monthly_cost=put_k * _S3_REQUESTS_PUT_PER_K,
        ))
        result.line_items.append(LineItem(
            label="GET/SELECT requests (assumed 1M/month)",
            unit="per 1K req",
            quantity=get_k,
            unit_price=_S3_REQUESTS_GET_PER_K,
            monthly_cost=get_k * _S3_REQUESTS_GET_PER_K,
        ))

        if attrs.get("versioning"):
            self._assumption(result, "S3 versioning enabled — storage cost may be significantly higher")
        if attrs.get("replication_configuration"):
            self._assumption(result, "S3 replication configured — destination bucket costs not included")

        self._assumption(result, "S3 storage assumed at 100 GB (Standard class)")
        self._assumption(result, "S3 PUT requests assumed 100K/month; GET assumed 1M/month")
        self._assumption(result, "S3 data transfer out not included — first 100 GB/month free, then $0.09/GB")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class EBSPricer(PricingProvider):

    def price(self, resource: Resource) -> PriceResult:
        attrs      = resource.attributes
        vol_type   = attrs.get("type", "gp3")
        size_gb    = Decimal(str(attrs.get("size", 8) or 8))
        iops       = int(attrs.get("iops", 0) or 0)
        throughput = int(attrs.get("throughput", 0) or 0)
        region     = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        price_per_gb = _EBS_GB_PRICE.get(vol_type, Decimal("0.08"))
        result.line_items.append(LineItem(
            label=f"EBS volume ({vol_type}, {size_gb} GB)",
            unit="GB-mo",
            quantity=size_gb,
            unit_price=price_per_gb,
            monthly_cost=size_gb * price_per_gb,
        ))

        if vol_type == "gp3" and iops > 3000:
            extra_iops  = Decimal(iops - 3000)
            iops_price  = Decimal("0.005")
            result.line_items.append(LineItem(
                label=f"Provisioned IOPS above baseline ({iops} - 3000 = {extra_iops})",
                unit="IOPS-mo",
                quantity=extra_iops,
                unit_price=iops_price,
                monthly_cost=extra_iops * iops_price,
            ))

        if vol_type == "gp3" and throughput > 125:
            extra_mbps = Decimal(throughput - 125)
            tp_price   = Decimal("0.040")
            result.line_items.append(LineItem(
                label=f"Provisioned throughput above baseline ({throughput} - 125 = {extra_mbps} MB/s)",
                unit="MB/s-mo",
                quantity=extra_mbps,
                unit_price=tp_price,
                monthly_cost=extra_mbps * tp_price,
            ))

        if vol_type in ("io1", "io2") and iops > 0:
            iops_price = _EBS_IOPS_IO1_PER_IOPS
            result.line_items.append(LineItem(
                label=f"Provisioned IOPS ({iops})",
                unit="IOPS-mo",
                quantity=Decimal(iops),
                unit_price=iops_price,
                monthly_cost=Decimal(iops) * iops_price,
            ))

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class EFSPricer(PricingProvider):

    def price(self, resource: Resource) -> PriceResult:
        attrs            = resource.attributes
        throughput_mode  = (attrs.get("throughput_mode") or "bursting").lower()
        provisioned_mbps = Decimal(str(attrs.get("provisioned_throughput_in_mibps", 0) or 0))
        has_ia           = bool(attrs.get("lifecycle_policy"))
        region           = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        total_gb = Decimal("100")

        if has_ia:
            standard_gb = total_gb * Decimal("0.8")
            ia_gb       = total_gb * Decimal("0.2")
            result.line_items.append(LineItem(
                label=f"EFS Standard storage (assumed {standard_gb} GB)",
                unit="GB-mo", quantity=standard_gb,
                unit_price=_EFS_STANDARD_PER_GB,
                monthly_cost=standard_gb * _EFS_STANDARD_PER_GB,
            ))
            result.line_items.append(LineItem(
                label=f"EFS Infrequent Access storage (assumed {ia_gb} GB)",
                unit="GB-mo", quantity=ia_gb,
                unit_price=_EFS_IA_PER_GB,
                monthly_cost=ia_gb * _EFS_IA_PER_GB,
            ))
            self._assumption(result, "Lifecycle policy detected — assumed 80% Standard / 20% IA split")
        else:
            result.line_items.append(LineItem(
                label=f"EFS Standard storage (assumed {total_gb} GB)",
                unit="GB-mo", quantity=total_gb,
                unit_price=_EFS_STANDARD_PER_GB,
                monthly_cost=total_gb * _EFS_STANDARD_PER_GB,
            ))

        if throughput_mode == "provisioned" and provisioned_mbps > 0:
            result.line_items.append(LineItem(
                label=f"Provisioned throughput ({provisioned_mbps} MB/s)",
                unit="MB/s-mo", quantity=provisioned_mbps,
                unit_price=_EFS_THROUGHPUT_PER_MB,
                monthly_cost=provisioned_mbps * _EFS_THROUGHPUT_PER_MB,
            ))

        self._assumption(result, "EFS storage assumed at 100 GB; actual billed on usage")
        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class ECRPricer(PricingProvider):
    """Prices aws_ecr_repository. API calls (push/pull) are free; only storage and data transfer billed."""

    def price(self, resource: Resource) -> PriceResult:
        attrs      = resource.attributes
        region     = resource.region
        repo_count = _repo_count(attrs)

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        # Storage: $0.10/GB-month
        storage_gb = Decimal("10") * repo_count
        result.line_items.append(LineItem(
            label=f"ECR image storage (assumed 10 GB × {repo_count} repo(s))",
            unit="GB-mo",
            quantity=storage_gb,
            unit_price=_ECR_STORAGE_PER_GB,
            monthly_cost=storage_gb * _ECR_STORAGE_PER_GB,
        ))

        # Data transfer out for image pulls — push/pull API calls themselves are free
        pull_gb = Decimal("5") * repo_count
        result.line_items.append(LineItem(
            label=f"Data transfer out / pulls (assumed 5 GB × {repo_count} repo(s))",
            unit="GB",
            quantity=pull_gb,
            unit_price=_ECR_TRANSFER_PER_GB,
            monthly_cost=pull_gb * _ECR_TRANSFER_PER_GB,
        ))

        self._assumption(result, f"ECR: {repo_count} repo(s) detected via for_each/count")
        self._assumption(result, "ECR storage assumed 10 GB/repo; pull transfer assumed 5 GB/repo; API calls are free")
        if attrs.get("image_scanning_configuration"):
            self._assumption(result, "ECR basic scan-on-push detected; enhanced Inspector scanning costs not included")

        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


def _repo_count(attrs: dict) -> Decimal:
    for_each = attrs.get("for_each")
    if isinstance(for_each, list):
        return Decimal(len(for_each))
    if isinstance(for_each, dict):
        return Decimal(len(for_each))
    count = attrs.get("count")
    if isinstance(count, int):
        return Decimal(count)
    return Decimal("1")