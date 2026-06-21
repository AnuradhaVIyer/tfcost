from tfcost.pricing.aws import pricing_api_client


def test_aws_pricing_api_uses_direct_boto3_and_cache(monkeypatch) -> None:
    calls = []

    def direct_price(service, filters, region):
        calls.append((service, filters, region))
        return {
            "priceList": [
                {
                    "terms": {
                        "OnDemand": {
                            "abc": {
                                "priceDimensions": {
                                    "abc.dim": {
                                        "pricePerUnit": {"USD": "0.0384"},
                                    }
                                }
                            }
                        }
                    }
                }
            ]
        }

    monkeypatch.setattr(pricing_api_client, "cache_get", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pricing_api_client, "cache_get_stale", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pricing_api_client, "cache_set", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pricing_api_client, "_query_pricing_api", direct_price)

    result = pricing_api_client.get_ec2_price("t4g.medium", "Linux", "eu-central-1")

    assert result == {
        "pricePerUnit": "0.0384",
        "priceRegion": "eu-central-1",
        "pricingSource": "aws-pricing-api",
    }
    assert calls
    service, filters, region = calls[0]
    assert service == "AmazonEC2"
    assert region == "eu-central-1"
    assert {"Field": "regionCode", "Type": "TERM_MATCH", "Value": "eu-central-1"} in filters
    assert {"Field": "processorArchitecture", "Type": "TERM_MATCH", "Value": "ARM 64"} in filters


def test_pricing_api_endpoint_region_is_not_china_partition_for_china_products() -> None:
    assert pricing_api_client._pricing_api_region("cn-north-1") == "us-east-1"
    filters = pricing_api_client._to_pricing_filters(
        "AmazonEC2",
        {
            "instanceType": "t3.micro",
            "operatingSystem": "Linux",
        },
        "cn-north-1",
    )

    assert {"Field": "regionCode", "Type": "TERM_MATCH", "Value": "cn-north-1"} in filters


def test_aws_pricing_api_uses_stale_cache_before_static_fallback(monkeypatch, capsys) -> None:
    pricing_api_client._WARNED_NO_PRICING_DATA.clear()

    def fail_direct(*_args, **_kwargs):
        raise RuntimeError("network unavailable")

    monkeypatch.setattr(pricing_api_client, "cache_get", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pricing_api_client, "cache_get_stale", lambda *_args, **_kwargs: {"pricePerUnit": "0.0123"})
    monkeypatch.setattr(pricing_api_client, "cache_set", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pricing_api_client, "_query_pricing_api", fail_direct)

    result = pricing_api_client.query_aws_pricing(
        "AmazonEC2",
        {
            "instanceType": "t3.micro",
            "operatingSystem": "Linux",
            "tenancy": "Shared",
            "licenseModel": "No License required",
        },
        "eu-central-1",
    )

    output = capsys.readouterr().err
    assert result == {"pricePerUnit": "0.0123", "pricingSource": "stale-cache"}
    assert "AWS Pricing API unavailable" not in output


def test_aws_pricing_api_retries_and_uses_default_region_when_requested_region_fails(
    monkeypatch,
    capsys,
) -> None:
    pricing_api_client._WARNED_NO_PRICING_DATA.clear()
    calls = []

    def direct_price(service, filters, region):
        calls.append((service, region))
        if region == "eu-central-1":
            raise RuntimeError("network unavailable")
        return {
            "priceList": [
                {
                    "terms": {
                        "OnDemand": {
                            "abc": {
                                "priceDimensions": {
                                    "abc.dim": {
                                        "pricePerUnit": {"USD": "0.0104"},
                                    }
                                }
                            }
                        }
                    }
                }
            ]
        }

    monkeypatch.setattr(pricing_api_client, "cache_get", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pricing_api_client, "cache_get_stale", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pricing_api_client, "cache_set", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pricing_api_client, "_query_pricing_api", direct_price)

    filters = {
        "instanceType": "t3.micro",
        "operatingSystem": "Linux",
        "tenancy": "Shared",
        "licenseModel": "No License required",
    }

    result = pricing_api_client.query_aws_pricing("AmazonEC2", filters, "eu-central-1")

    output = capsys.readouterr().err
    assert result == {
        "pricePerUnit": "0.0104",
        "priceRegion": "us-east-1",
        "requestedRegion": "eu-central-1",
        "pricingSource": "default-region-fallback",
    }
    assert calls.count(("AmazonEC2", "eu-central-1")) == 3
    assert calls.count(("AmazonEC2", "us-east-1")) == 1
    assert "Price not fetched for region eu-central-1 after 3 attempts" in output


def test_aws_pricing_api_static_fallback_warning_is_deduped_for_default_region(
    monkeypatch,
    capsys,
) -> None:
    pricing_api_client._WARNED_NO_PRICING_DATA.clear()
    calls = []

    def fail_direct(service, _filters, region):
        calls.append((service, region))
        raise RuntimeError("network unavailable")

    monkeypatch.setattr(pricing_api_client, "cache_get", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pricing_api_client, "cache_get_stale", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pricing_api_client, "cache_set", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(pricing_api_client, "_query_pricing_api", fail_direct)

    filters = {
        "instanceType": "t3.micro",
        "operatingSystem": "Linux",
        "tenancy": "Shared",
        "licenseModel": "No License required",
    }

    first = pricing_api_client.query_aws_pricing("AmazonEC2", filters, "us-east-1")
    second = pricing_api_client.query_aws_pricing("AmazonEC2", filters, "us-east-1")

    output = capsys.readouterr().err
    assert first == {}
    assert second == {}
    assert calls.count(("AmazonEC2", "us-east-1")) == 6
    assert output.count("AWS Pricing API unavailable for AmazonEC2/us-east-1") == 1
