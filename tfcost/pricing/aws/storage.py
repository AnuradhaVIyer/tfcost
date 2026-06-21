"""AWS storage resource pricers — S3, EBS, EFS, ECR."""

from decimal import Decimal

from tfcost.parser.resource_map import Resource
from tfcost.pricing.base import LineItem, PriceResult, PricingProvider

HOURS_PER_MONTH = Decimal("730")

# S3 (us-east-1)
_S3_STORAGE_FIRST_50TB  = Decimal("0.023")   # per GB-month, first 50 TB
_S3_REQUESTS_PUT_PER_K  = Decimal("0.005")   # per 1,000 PUT/COPY/POST/LIST
_S3_REQUESTS_GET_PER_K  = Decimal("0.0004")  # per 1,000 GET/SELECT
_S3_REGION_RATES: dict[str, dict[str, Decimal]] = {
    "eu-central-1": {
        "standard": Decimal("0.0245"),
    },
}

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
_EFS_CROSS_AZ_TRANSFER_PER_GB = Decimal("0.02")
_EFS_REGION_RATES: dict[str, dict[str, Decimal]] = {
    "eu-central-1": {
        "standard": Decimal("0.36"),
        "ia": Decimal("0.0266"),
    },
}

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

        storage_gb, estimate_source = _estimated_storage_gb(attrs)
        storage_label_prefix = "estimated" if estimate_source else "assumed"
        storage_price = _s3_rates(region)["standard"]
        storage_monthly = storage_gb * storage_price
        result.line_items.append(LineItem(
            label=f"S3 storage ({storage_label_prefix} {storage_gb} GB, Standard)",
            unit="GB-mo",
            quantity=storage_gb,
            unit_price=storage_price,
            monthly_cost=storage_monthly,
        ))

        put_k, put_source = _estimated_request_k(attrs, ("put_requests_k", "s3_put_requests_k"))
        get_k, get_source = _estimated_request_k(attrs, ("get_requests_k", "s3_get_requests_k"))
        if put_k > 0:
            result.line_items.append(LineItem(
                label=f"PUT/COPY/POST/LIST requests (estimated {put_k}K/month)",
                unit="per 1K req",
                quantity=put_k,
                unit_price=_S3_REQUESTS_PUT_PER_K,
                monthly_cost=put_k * _S3_REQUESTS_PUT_PER_K,
            ))
        if get_k > 0:
            result.line_items.append(LineItem(
                label=f"GET/SELECT requests (estimated {get_k}K/month)",
                unit="per 1K req",
                quantity=get_k,
                unit_price=_S3_REQUESTS_GET_PER_K,
                monthly_cost=get_k * _S3_REQUESTS_GET_PER_K,
            ))

        if attrs.get("versioning"):
            self._assumption(result, "S3 versioning enabled — storage cost may be significantly higher")
        if attrs.get("replication_configuration"):
            self._assumption(result, "S3 replication configured — destination bucket costs not included")

        if estimate_source:
            self._assumption(result, f"S3 storage estimated from {estimate_source} (Standard class)")
        else:
            self._assumption(result, "S3 storage assumed at 100 GB (Standard class)")
        if put_source or get_source:
            request_sources = ", ".join(s for s in (put_source, get_source) if s)
            self._assumption(result, f"S3 request usage estimated from {request_sources}")
        else:
            self._assumption(result, "S3 request costs not included unless put_requests_k/get_requests_k are provided")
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

        total_gb, estimate_source = _estimated_storage_gb(attrs)
        storage_label_prefix = "estimated" if estimate_source else "assumed"
        rates = _efs_rates(region)

        if has_ia:
            standard_gb = total_gb * Decimal("0.8")
            ia_gb       = total_gb * Decimal("0.2")
            result.line_items.append(LineItem(
                label=f"EFS Standard storage ({storage_label_prefix} {standard_gb} GB)",
                unit="GB-mo", quantity=standard_gb,
                unit_price=rates["standard"],
                monthly_cost=standard_gb * rates["standard"],
            ))
            result.line_items.append(LineItem(
                label=f"EFS Infrequent Access storage ({storage_label_prefix} {ia_gb} GB)",
                unit="GB-mo", quantity=ia_gb,
                unit_price=rates["ia"],
                monthly_cost=ia_gb * rates["ia"],
            ))
            self._assumption(result, "Lifecycle policy detected — assumed 80% Standard / 20% IA split")
        else:
            result.line_items.append(LineItem(
                label=f"EFS Standard storage ({storage_label_prefix} {total_gb} GB)",
                unit="GB-mo", quantity=total_gb,
                unit_price=rates["standard"],
                monthly_cost=total_gb * rates["standard"],
            ))

        if throughput_mode == "provisioned" and provisioned_mbps > 0:
            result.line_items.append(LineItem(
                label=f"Provisioned throughput ({provisioned_mbps} MB/s)",
                unit="MB/s-mo", quantity=provisioned_mbps,
                unit_price=_EFS_THROUGHPUT_PER_MB,
                monthly_cost=provisioned_mbps * _EFS_THROUGHPUT_PER_MB,
            ))

        inter_az_gb, inter_az_source = _estimated_inter_az_transfer_gb(attrs)
        if inter_az_gb > 0:
            result.line_items.append(LineItem(
                label=f"EFS cross-AZ data transfer (estimated {inter_az_gb} GB)",
                unit="GB",
                quantity=inter_az_gb,
                unit_price=_EFS_CROSS_AZ_TRANSFER_PER_GB,
                monthly_cost=inter_az_gb * _EFS_CROSS_AZ_TRANSFER_PER_GB,
            ))
            self._assumption(result, f"EFS cross-AZ transfer estimated from {inter_az_source}; no charge when clients use a mount target in the same AZ")

        if estimate_source:
            self._assumption(result, f"EFS storage estimated from {estimate_source}; actual billed on usage")
        else:
            self._assumption(result, "EFS storage assumed at 100 GB; actual billed on usage")
        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


def _s3_rates(region: str) -> dict[str, Decimal]:
    return _S3_REGION_RATES.get(region) or {"standard": _S3_STORAGE_FIRST_50TB}


def _efs_rates(region: str) -> dict[str, Decimal]:
    return _EFS_REGION_RATES.get(region) or {
        "standard": _EFS_STANDARD_PER_GB,
        "ia": _EFS_IA_PER_GB,
    }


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


def _estimated_storage_gb(attrs: dict) -> tuple[Decimal, str | None]:
    """Return a user-provided EFS estimate, or the default runtime usage assumption."""
    direct_keys = (
        "storage_gb",
        "estimated_storage_gb",
        "tfcost_storage_gb",
        "efs_storage_gb",
    )
    for key in direct_keys:
        value = attrs.get(key)
        if value not in (None, ""):
            return Decimal(str(value)), key

    tag_keys = (
        "tfcost:storage_gb",
        "tfcost_storage_gb",
        "tfcost:efs_storage_gb",
        "estimated_storage_gb",
        "efs_storage_gb",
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


def _estimated_request_k(attrs: dict, direct_keys: tuple[str, ...]) -> tuple[Decimal, str | None]:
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


def _estimated_inter_az_transfer_gb(attrs: dict) -> tuple[Decimal, str | None]:
    direct_keys = (
        "inter_az_transfer_gb",
        "cross_az_transfer_gb",
        "tfcost_inter_az_transfer_gb",
    )
    for key in direct_keys:
        value = attrs.get(key)
        if value not in (None, ""):
            return Decimal(str(value)), key

    tag_keys = (
        "tfcost:inter_az_transfer_gb",
        "tfcost:cross_az_transfer_gb",
        "inter_az_transfer_gb",
        "cross_az_transfer_gb",
    )
    for tag_container in ("tags", "tags_all"):
        tags = attrs.get(tag_container)
        if not isinstance(tags, dict):
            continue
        for key in tag_keys:
            value = tags.get(key)
            if value not in (None, ""):
                return Decimal(str(value)), f"{tag_container}.{key}"

    return Decimal("0"), None
