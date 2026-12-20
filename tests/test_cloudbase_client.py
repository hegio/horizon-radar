from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from src.ai.client import CloudBaseClient, create_ai_client
from src.ai.tokens import get_usage_snapshot, reset_usage
from src.models import AIConfig, AIProvider, AI_PROVIDER_DEFAULTS


def _make_config(**overrides) -> AIConfig:
    values = {
        "provider": AIProvider.CLOUDBASE,
        "model": "hy4-flash",
        "api_key_env": "CLOUDBASE_API_KEY",
        "temperature": 0.3,
        "max_tokens": 4096,
    }
    values.update(overrides)
    return AIConfig(**values)


@pytest.fixture(autouse=True)
def _cloudbase_env(monkeypatch):
    monkeypatch.setenv("CLOUDBASE_API_KEY", "test-secret")
    monkeypatch.setenv("CLOUDBASE_ENV_ID", "env-test-123")
    monkeypatch.delenv("CLOUDBASE_FUNCTION_NAME", raising=False)
    monkeypatch.delenv("CLOUDBASE_REGION", raising=False)


def _run_with_transport(config: AIConfig, handler):
    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as http_client:
            client = CloudBaseClient(config, http_client=http_client)
            return await client.complete(
                system="system prompt",
                user="user prompt",
                temperature=0.25,
                max_tokens=2048,
            )

    return asyncio.run(run())


def test_provider_defaults_and_factory():
    defaults = AI_PROVIDER_DEFAULTS[AIProvider.CLOUDBASE]
    assert defaults["model"] == "hy4-flash"
    assert defaults["api_key_env"] == "CLOUDBASE_API_KEY"
    assert defaults["base_url"] is None
    assert isinstance(create_ai_client(_make_config()), CloudBaseClient)


def test_missing_api_key_is_reported(monkeypatch):
    monkeypatch.delenv("CLOUDBASE_API_KEY")
    with pytest.raises(ValueError, match="CLOUDBASE_API_KEY"):
        CloudBaseClient(_make_config())


def test_missing_env_id_is_reported(monkeypatch):
    monkeypatch.delenv("CLOUDBASE_ENV_ID")
    with pytest.raises(ValueError, match="CLOUDBASE_ENV_ID"):
        CloudBaseClient(_make_config())


def test_international_endpoint_and_custom_function(monkeypatch):
    monkeypatch.setenv("CLOUDBASE_REGION", "intl")
    monkeypatch.setenv("CLOUDBASE_FUNCTION_NAME", "customFn")
    client = CloudBaseClient(_make_config())
    assert client.endpoint == (
        "https://env-test-123.api.intl.tcloudbasegateway.com"
        "/v1/functions/customFn"
    )


def test_invalid_region_is_rejected(monkeypatch):
    monkeypatch.setenv("CLOUDBASE_REGION", "eu")
    with pytest.raises(ValueError, match="CLOUDBASE_REGION"):
        CloudBaseClient(_make_config())


def test_complete_sends_native_payload_and_records_usage():
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["payload"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": '{"ok": true}'},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 30, "completion_tokens": 12},
            },
        )

    reset_usage()
    result = _run_with_transport(_make_config(), handler)

    assert result == '{"ok": true}'
    assert captured["url"] == (
        "https://env-test-123.api.tcloudbasegateway.com"
        "/v1/functions/aiProxy"
    )
    assert captured["headers"]["authorization"] == "Bearer test-secret"
    assert captured["payload"] == {
        "action": "chat",
        "model": "hy4-flash",
        "messages": [
            {"role": "system", "content": "system prompt"},
            {"role": "user", "content": "user prompt"},
        ],
        "reasoning_effort": "none",
        "temperature": 0.25,
        "maxTokens": 2048,
    }
    usage = get_usage_snapshot().per_provider["cloudbase"]
    assert usage.input_tokens == 30
    assert usage.output_tokens == 12


def test_http_error_redacts_api_key():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={
                "error": {
                    "code": "AUTH",
                    "message": "invalid key test-secret",
                }
            },
        )

    with pytest.raises(RuntimeError) as exc_info:
        _run_with_transport(_make_config(), handler)

    message = str(exc_info.value)
    assert "HTTP 401" in message
    assert "test-secret" not in message
    assert "<redacted>" in message


def test_top_level_error_redacts_api_key():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"error": {"code": "QUOTA", "message": "used test-secret"}},
        )

    with pytest.raises(RuntimeError) as exc_info:
        _run_with_transport(_make_config(), handler)

    message = str(exc_info.value)
    assert "QUOTA" in message
    assert "test-secret" not in message


def test_empty_length_limited_response_is_reported():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {"content": ""},
                        "finish_reason": "length",
                    }
                ]
            },
        )

    with pytest.raises(RuntimeError, match="finish_reason=length"):
        _run_with_transport(_make_config(), handler)


def test_transport_error_marks_service_unavailable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection reset", request=request)

    with pytest.raises(RuntimeError, match="service unavailable"):
        _run_with_transport(_make_config(), handler)
