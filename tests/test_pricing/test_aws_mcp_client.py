from tfcost.pricing.aws import mcp_client


def test_aws_pricing_mcp_failure_and_static_fallback_warning_are_deduped(
    monkeypatch,
    capsys,
) -> None:
    mcp_client._MCP_FAILURE_REASON = None
    mcp_client._WARNED_NO_PRICING_DATA.clear()

    def fail_call(*_args, **_kwargs):
        raise RuntimeError("No tool response found in MCP output")

    monkeypatch.setattr(mcp_client, "_call_tool", fail_call)
    monkeypatch.setattr(mcp_client, "_query_pricing_api", fail_call)
    monkeypatch.setattr(mcp_client, "cache_get", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_client, "cache_get_stale", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_client, "cache_set", lambda *_args, **_kwargs: None)

    filters = {
        "instanceType": "t3.micro",
        "operatingSystem": "Linux",
        "tenancy": "Shared",
        "licenseModel": "No License required",
    }

    first = mcp_client.query_aws_pricing("AmazonEC2", filters, "eu-central-1")
    second = mcp_client.query_aws_pricing("AmazonEC2", filters, "eu-central-1")

    captured = capsys.readouterr()
    output = captured.err + captured.out

    assert first == {}
    assert second == {}
    assert output.count("AWS Pricing MCP unavailable") == 1
    assert output.count("No cached pricing data for AmazonEC2/eu-central-1") == 1


def test_aws_pricing_api_direct_fallback_is_used_after_mcp_failure(
    monkeypatch,
    capsys,
) -> None:
    mcp_client._MCP_FAILURE_REASON = None
    mcp_client._WARNED_NO_PRICING_DATA.clear()

    def fail_call(*_args, **_kwargs):
        raise RuntimeError("No tool response found in MCP output")

    def direct_price(*_args, **_kwargs):
        return {
            "priceList": [
                {
                    "terms": {
                        "OnDemand": {
                            "abc": {
                                "priceDimensions": {
                                    "abc.dim": {
                                        "pricePerUnit": {"USD": "0.0123"},
                                    }
                                }
                            }
                        }
                    }
                }
            ]
        }

    monkeypatch.setattr(mcp_client, "_call_tool", fail_call)
    monkeypatch.setattr(mcp_client, "_query_pricing_api", direct_price)
    monkeypatch.setattr(mcp_client, "cache_get", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_client, "cache_get_stale", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_client, "cache_set", lambda *_args, **_kwargs: None)

    result = mcp_client.query_aws_pricing(
        "AmazonEC2",
        {
            "instanceType": "t3.micro",
            "operatingSystem": "Linux",
            "tenancy": "Shared",
            "licenseModel": "No License required",
        },
        "eu-central-1",
    )

    captured = capsys.readouterr()
    output = captured.err + captured.out

    assert result == {"pricePerUnit": "0.0123"}
    assert "AWS Pricing MCP unavailable" in output
    assert "No cached pricing data" not in output
