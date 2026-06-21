"""AWS database resource pricers — RDS, Aurora, DynamoDB, ElastiCache."""

from decimal import Decimal

from tfcost.parser.resource_map import Resource
from tfcost.pricing.base import LineItem, PriceResult, PricingProvider

HOURS_PER_MONTH = Decimal("730")

_RDS_INSTANCE_FALLBACK: dict[str, Decimal] = {
    "db.t3.micro":   Decimal("0.017"),
    "db.t3.small":   Decimal("0.034"),
    "db.t3.medium":  Decimal("0.068"),
    "db.t3.large":   Decimal("0.136"),
    "db.t4g.micro":  Decimal("0.016"),
    "db.t4g.small":  Decimal("0.032"),
    "db.t4g.medium": Decimal("0.064"),
    "db.t4g.large":  Decimal("0.128"),
    "db.m5.large":   Decimal("0.171"),
    "db.m5.xlarge":  Decimal("0.342"),
    "db.m5.2xlarge": Decimal("0.684"),
    "db.m5.4xlarge": Decimal("1.368"),
    "db.r5.large":   Decimal("0.240"),
    "db.r5.xlarge":  Decimal("0.480"),
    "db.r5.2xlarge": Decimal("0.960"),
    "db.r5.4xlarge": Decimal("1.920"),
}

_RDS_INSTANCE_REGION_FALLBACK: dict[str, dict[str, dict[str, Decimal]]] = {
    "eu-central-1": {
        "db.m6g.large": {
            "single_az": Decimal("0.180"),
            "multi_az": Decimal("0.386"),
        },
    },
}

_RDS_STORAGE_PRICE: dict[str, Decimal] = {
    "gp2": Decimal("0.115"),
    "gp3": Decimal("0.115"),
    "io1": Decimal("0.125"),
}
_RDS_STORAGE_REGION_PRICE: dict[str, dict[str, dict[str, Decimal]]] = {
    "eu-central-1": {
        "gp3": {
            "single_az": Decimal("0.137"),
            "multi_az": Decimal("0.274"),
        },
    },
}
_RDS_EC2_CROSS_AZ_TRANSFER_PER_GB = Decimal("0.01")

_ELASTICACHE_FALLBACK: dict[str, Decimal] = {
    "cache.t3.micro":   Decimal("0.017"),
    "cache.t3.small":   Decimal("0.034"),
    "cache.t3.medium":  Decimal("0.068"),
    "cache.m5.large":   Decimal("0.155"),
    "cache.m5.xlarge":  Decimal("0.310"),
    "cache.m5.2xlarge": Decimal("0.620"),
    "cache.r5.large":   Decimal("0.166"),
    "cache.r5.xlarge":  Decimal("0.332"),
    "cache.r5.2xlarge": Decimal("0.664"),
}
_ELASTICACHE_REGION_FALLBACK: dict[str, dict[str, dict[str, Decimal]]] = {
    "eu-central-1": {
        "redis": {
            "cache.t4g.small": Decimal("0.036"),
        },
        "memcached": {
            "cache.t4g.small": Decimal("0.036"),
        },
        "valkey": {
            "cache.t4g.small": Decimal("0.0288"),
        },
    },
}

_DYNAMO_WRITE_PER_WCU   = Decimal("0.00065")
_DYNAMO_READ_PER_RCU    = Decimal("0.00013")
_DYNAMO_STORAGE_PER_GB  = Decimal("0.25")
_DYNAMO_ON_DEMAND_WRITE = Decimal("1.25")
_DYNAMO_ON_DEMAND_READ  = Decimal("0.25")


def _clean(v: object) -> str:
    """Strip HCL2 surrounding quotes from string values."""
    return v.strip('"').strip("'") if isinstance(v, str) else v


class RDSPricer(PricingProvider):

    def price(self, resource: Resource) -> PriceResult:
        attrs          = resource.attributes
        instance_class = _clean(attrs.get("instance_class", "db.t3.micro")) or "db.t3.micro"
        engine         = _clean(attrs.get("engine", "mysql")) or "mysql"
        multi_az       = bool(attrs.get("multi_az", False))
        storage_gb     = Decimal(str(attrs.get("allocated_storage", 20) or 20))
        storage_type   = _clean(attrs.get("storage_type", "gp2")) or "gp2"
        iops           = int(attrs.get("iops", 0) or 0)
        region         = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        hourly = _rds_instance_hourly(instance_class, multi_az, region)
        if hourly is None:
            hourly = _RDS_INSTANCE_FALLBACK.get(instance_class, Decimal("0.068"))
            if multi_az:
                hourly *= 2
            if instance_class not in _RDS_INSTANCE_FALLBACK:
                self._assumption(result, f"RDS {instance_class} not in fallback table — using db.t3.medium rate")

        if multi_az and not _rds_instance_has_region_price(instance_class, region):
            self._assumption(result, "Multi-AZ enabled — instance cost doubled")

        result.line_items.append(LineItem(
            label=f"RDS {instance_class} ({engine}{'  Multi-AZ' if multi_az else ''})",
            unit="hrs",
            quantity=HOURS_PER_MONTH,
            unit_price=hourly,
            monthly_cost=hourly * HOURS_PER_MONTH,
        ))

        storage_price = _rds_storage_price(storage_type, multi_az, region)
        result.line_items.append(LineItem(
            label=f"Storage ({storage_type}, {storage_gb} GB)",
            unit="GB-mo",
            quantity=storage_gb,
            unit_price=storage_price,
            monthly_cost=storage_gb * storage_price,
        ))

        if storage_type == "io1" and iops > 0:
            iops_price = Decimal("0.10")
            result.line_items.append(LineItem(
                label=f"Provisioned IOPS ({iops})",
                unit="IOPS-mo",
                quantity=Decimal(iops),
                unit_price=iops_price,
                monthly_cost=Decimal(iops) * iops_price,
            ))

        inter_az_gb, inter_az_source = _estimated_inter_az_transfer_gb(attrs)
        if inter_az_gb > 0:
            result.line_items.append(LineItem(
                label=f"EC2/RDS cross-AZ data transfer (estimated {inter_az_gb} GB)",
                unit="GB",
                quantity=inter_az_gb,
                unit_price=_RDS_EC2_CROSS_AZ_TRANSFER_PER_GB,
                monthly_cost=inter_az_gb * _RDS_EC2_CROSS_AZ_TRANSFER_PER_GB,
            ))
            self._assumption(result, f"EC2/RDS cross-AZ application traffic estimated from {inter_az_source}")

        if multi_az:
            self._assumption(result, "RDS Multi-AZ replication data transfer is free")
        self._assumption(result, "Backup storage, internet data transfer, and cross-AZ application traffic are not included unless explicitly estimated")
        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


def _rds_instance_hourly(instance_class: str, multi_az: bool, region: str) -> Decimal | None:
    region_prices = _RDS_INSTANCE_REGION_FALLBACK.get(region, {})
    class_prices = region_prices.get(instance_class)
    if not class_prices:
        return None

    deployment = "multi_az" if multi_az else "single_az"
    return class_prices.get(deployment)


def _rds_instance_has_region_price(instance_class: str, region: str) -> bool:
    return instance_class in _RDS_INSTANCE_REGION_FALLBACK.get(region, {})


def _rds_storage_price(storage_type: str, multi_az: bool, region: str) -> Decimal:
    region_prices = _RDS_STORAGE_REGION_PRICE.get(region, {})
    type_prices = region_prices.get(storage_type)
    if type_prices:
        deployment = "multi_az" if multi_az else "single_az"
        price = type_prices.get(deployment)
        if price is not None:
            return price
    return _RDS_STORAGE_PRICE.get(storage_type, Decimal("0.115"))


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


class AuroraPricer(PricingProvider):

    def price(self, resource: Resource) -> PriceResult:
        attrs  = resource.attributes
        engine = _clean(attrs.get("engine", "aurora-mysql")) or "aurora-mysql"
        region = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        storage_gb = Decimal("20")
        result.line_items.append(LineItem(
            label=f"Aurora storage ({engine}, assumed {storage_gb} GB)",
            unit="GB-mo",
            quantity=storage_gb,
            unit_price=Decimal("0.10"),
            monthly_cost=storage_gb * Decimal("0.10"),
        ))
        result.line_items.append(LineItem(
            label="Aurora I/O (assumed 1M requests/month)",
            unit="per 1M req",
            quantity=Decimal("1"),
            unit_price=Decimal("0.20"),
            monthly_cost=Decimal("0.20"),
        ))

        self._assumption(result, "Aurora cluster-level costs only — add aws_rds_cluster_instance for compute costs")
        self._assumption(result, "Storage assumed 20 GB; I/O assumed 1M requests/month")
        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class DynamoDBPricer(PricingProvider):

    def price(self, resource: Resource) -> PriceResult:
        attrs        = resource.attributes
        billing_mode = (_clean(attrs.get("billing_mode")) or "PROVISIONED").upper()
        region       = resource.region

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        if billing_mode == "PAY_PER_REQUEST":
            result.line_items += [
                LineItem("Write request units (assumed 1M/month)", "per 1M WRU",
                         Decimal("1"), _DYNAMO_ON_DEMAND_WRITE, _DYNAMO_ON_DEMAND_WRITE),
                LineItem("Read request units (assumed 1M/month)", "per 1M RRU",
                         Decimal("1"), _DYNAMO_ON_DEMAND_READ, _DYNAMO_ON_DEMAND_READ),
            ]
            self._assumption(result, "DynamoDB on-demand: assumed 1M writes and 1M reads/month")
        else:
            wcu = Decimal(str(attrs.get("write_capacity", 5) or 5))
            rcu = Decimal(str(attrs.get("read_capacity",  5) or 5))
            result.line_items += [
                LineItem(f"Write capacity ({wcu} WCU)", "WCU-mo",
                         wcu, _DYNAMO_WRITE_PER_WCU, wcu * _DYNAMO_WRITE_PER_WCU),
                LineItem(f"Read capacity ({rcu} RCU)", "RCU-mo",
                         rcu, _DYNAMO_READ_PER_RCU, rcu * _DYNAMO_READ_PER_RCU),
            ]

        result.line_items.append(LineItem(
            "Storage (assumed 1 GB)", "GB-mo",
            Decimal("1"), _DYNAMO_STORAGE_PER_GB, _DYNAMO_STORAGE_PER_GB,
        ))
        self._assumption(result, "DynamoDB storage assumed at 1 GB — actual billed on usage")
        result.monthly_cost = sum(i.monthly_cost for i in result.line_items)
        result.annual_cost  = result.monthly_cost * 12
        result.assumptions += resource.assumptions
        return result


class ElastiCachePricer(PricingProvider):

    def price(self, resource: Resource) -> PriceResult:
        attrs      = resource.attributes
        engine     = (_clean(attrs.get("engine", "redis")) or "redis").lower()
        node_type  = _clean(attrs.get("node_type", "cache.t3.micro")) or "cache.t3.micro"
        num_nodes  = int(attrs.get("num_cache_nodes", 1) or 1)
        num_groups = int(attrs.get("num_node_groups", 1) or 1)
        replicas   = int(attrs.get("replicas_per_node_group", 0) or 0)
        region     = resource.region

        if num_groups > 1 or replicas > 0:
            num_nodes = max(1, num_groups * (1 + replicas))

        result = PriceResult(
            resource_id=resource.id,
            monthly_cost=Decimal("0"),
            annual_cost=Decimal("0"),
            region=region,
        )

        hourly = _elasticache_hourly(node_type, engine, region)
        if hourly is None:
            hourly = _ELASTICACHE_FALLBACK.get(node_type, Decimal("0.034"))
        if node_type not in _ELASTICACHE_FALLBACK and not _elasticache_has_region_price(node_type, engine, region):
            self._assumption(result, f"ElastiCache {node_type} not in fallback table — using cache.t3.small rate")

        monthly = hourly * HOURS_PER_MONTH * num_nodes
        result.line_items.append(LineItem(
            label=f"ElastiCache {node_type} × {num_nodes}",
            unit="hrs",
            quantity=HOURS_PER_MONTH * num_nodes,
            unit_price=hourly,
            monthly_cost=monthly,
        ))
        self._assumption(result, "Backup storage costs not included")
        result.monthly_cost = monthly
        result.annual_cost  = monthly * 12
        result.assumptions += resource.assumptions
        return result


def _elasticache_hourly(node_type: str, engine: str, region: str) -> Decimal | None:
    region_prices = _ELASTICACHE_REGION_FALLBACK.get(region, {})
    engine_prices = region_prices.get(engine) or region_prices.get("redis", {})
    return engine_prices.get(node_type) or _ELASTICACHE_FALLBACK.get(node_type)


def _elasticache_has_region_price(node_type: str, engine: str, region: str) -> bool:
    region_prices = _ELASTICACHE_REGION_FALLBACK.get(region, {})
    engine_prices = region_prices.get(engine) or region_prices.get("redis", {})
    return node_type in engine_prices
