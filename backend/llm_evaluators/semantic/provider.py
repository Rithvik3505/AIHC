from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from functools import lru_cache
from threading import BoundedSemaphore
from time import monotonic, sleep
from typing import Protocol
from urllib.parse import urlsplit

import httpx


class JudgeError(Exception):
    """Carries a fixed public code; never includes provider bodies or submitted evidence."""

    def __init__(self, code: str, *, reason: str | None = None):
        super().__init__(code)
        self.reason = reason


ERRORS = {
    "unconfigured": "Set GW4_JUDGE_BASE_URL and GW4_JUDGE_MODEL on the backend.",
    "configuration": "Check GW4 judge settings. Use HTTPS for non-loopback providers.",
    "connection": "Cannot reach the configured judge. Check the endpoint and service.",
    "timeout": "The judge timed out. Check model capacity or adjust the timeout.",
    "rate_limit": "The judge is rate limited. Retry later or lower concurrency.",
    "provider": "The judge rejected the request. Check credentials, model and JSON-schema support.",
    "model_missing": "The configured model is not listed by the provider.",
    "invalid_output": "The judge returned an invalid or ungrounded structured assessment.",
    "refusal": "The judge declined to assess this record.",
    "not_assessable": "The judge reported that this record could not be assessed.",
    "input_limit": "This record exceeds the semantic input budget. Reduce text or reference context.",
    "busy": "The semantic judge is busy. Retry when another run finishes.",
}


@dataclass(frozen=True)
class Settings:
    base_url: str
    model: str
    api_key: str = field(default="", repr=False)
    timeout: float = 25
    retries: int = 1
    concurrency: int = 2
    max_input_tokens: int = 16000
    max_output_tokens: int = 2400
    max_records: int = 20
    temperature: float = 0
    provider: str = "openai-compatible"
    reasoning_effort: str | None = None
    reliability_threshold: float = .9

    @property
    def remote(self) -> bool:
        no_proxy_hosts = {"localhost", "127.0.0.1", "::1"}
        # A local gateway can itself forward to the cloud; local deployment is an operator assertion.
        return self.provider != "ollama-local" or urlsplit(self.base_url).hostname not in no_proxy_hosts

    @property
    def host(self) -> str | None:
        return urlsplit(self.base_url).hostname


def settings_from_env() -> Settings:
    def number(name, parse, default, low, high):
        value = parse(os.environ.get("GW4_JUDGE_" + name, str(default)))
        if not low <= value <= high:
            raise ValueError(name)
        return value

    try:
        base = os.environ.get("GW4_JUDGE_BASE_URL", "").strip().rstrip("/")
        model = os.environ.get("GW4_JUDGE_MODEL", "").strip()
        provider = os.environ.get("GW4_JUDGE_PROVIDER", "openai-compatible")
        effort = os.environ.get("GW4_JUDGE_REASONING_EFFORT", "").strip() or None
        if not base or not model:
            raise JudgeError("unconfigured")
        settings = Settings(
            base, model, os.environ.get("GW4_JUDGE_API_KEY", ""),
            number("TIMEOUT", float, 25, 1, 120),
            number("RETRIES", int, 1, 0, 2),
            number("CONCURRENCY", int, 2, 1, 8),
            number("MAX_INPUT_TOKENS", int, 16000, 4096, 64000),
            number("MAX_OUTPUT_TOKENS", int, 2400, 512, 8192),
            number("MAX_RECORDS", int, 20, 1, 50),
            number("TEMPERATURE", float, 0, 0, 1),
            provider,
            effort,
            number("RELIABILITY_THRESHOLD", float, .9, .5, 1),
        )
        url = urlsplit(base)
        port = url.port
        local = url.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            provider not in {"openai-compatible", "ollama-local"}
            or not url.hostname or url.username is not None or url.password is not None
            or url.query or url.fragment or url.scheme not in {"http", "https"} or port == 0
            or (url.scheme != "https" and not local)
            or (provider == "ollama-local" and not local)
            or (provider == "ollama-local" and any(part in model.lower() for part in (":cloud", "-cloud")))
            or (effort is not None and (provider != "ollama-local" or effort != "none"))
        ):
            raise ValueError("endpoint")
        return settings
    except ValueError:
        raise JudgeError("configuration") from None


@dataclass(frozen=True)
class Reply:
    content: str
    usage: dict[str, int]


class Provider(Protocol):
    settings: Settings

    def assess(self, system: str, evidence: str, schema: dict, counters: dict) -> Reply: ...

    def check(self) -> None: ...


@lru_cache(maxsize=4)
def _request_slots(concurrency: int) -> BoundedSemaphore:
    return BoundedSemaphore(concurrency)


class ChatProvider:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None):
        self.settings = settings
        self.transport = transport

    def _request(self, path: str, body: dict | None, counters: dict) -> dict:
        cfg = self.settings
        headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}
        slots = _request_slots(cfg.concurrency)
        if not slots.acquire(timeout=cfg.timeout):
            raise JudgeError("busy")
        try:
            with httpx.Client(timeout=cfg.timeout, trust_env=False, transport=self.transport) as client:
                for attempt in range(1 + (cfg.retries if body is not None else 0)):
                    counters["requests"] += 1
                    started = monotonic()
                    try:
                        with client.stream(
                            "POST" if body is not None else "GET", cfg.base_url + path,
                            headers=headers, json=body,
                        ) as response:
                            if response.status_code == 429:
                                code = "rate_limit"
                            elif response.status_code >= 500:
                                code = "provider"
                            elif response.status_code != 200:
                                raise JudgeError("provider")
                            else:
                                data = bytearray()
                                for chunk in response.iter_bytes(chunk_size=4096):
                                    data.extend(chunk)
                                    if len(data) > 262144:
                                        raise JudgeError("invalid_output")
                                    if monotonic() - started > cfg.timeout:
                                        raise JudgeError("timeout")
                                result = json.loads(data)
                                if not isinstance(result, dict):
                                    raise JudgeError("invalid_output")
                                return result
                    except httpx.TimeoutException:
                        code = "timeout"
                    except httpx.RequestError:
                        code = "connection"
                    except (ValueError, UnicodeError, RecursionError):
                        raise JudgeError("invalid_output") from None
                    if body is None or attempt == cfg.retries:
                        raise JudgeError(code)
                    sleep(0.2 * (attempt + 1))
        finally:
            slots.release()
        raise AssertionError("Unreachable")

    def check(self) -> None:
        data = self._request("/models", None, {"requests": 0}).get("data")
        if not isinstance(data, list):
            raise JudgeError("invalid_output")
        if not any(isinstance(item, dict) and item.get("id") == self.settings.model for item in data):
            raise JudgeError("model_missing")

    def model_digest(self) -> str | None:
        if self.settings.remote or not self.settings.base_url.endswith("/v1"):
            return None
        # Only the operator-configured local Ollama metadata endpoint is queried.
        from urllib.parse import urljoin

        try:
            url = urljoin(self.settings.base_url + "/", "../api/tags")
            with httpx.Client(timeout=min(3, self.settings.timeout), trust_env=False, transport=self.transport) as client:
                response = client.get(url)
                response.raise_for_status()
                for item in response.json()["models"]:
                    value = item.get("digest")
                    if item.get("name") == self.settings.model and isinstance(value, str) and len(value) == 64 and all(
                        c in "0123456789abcdef" for c in value
                    ):
                        return value
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return None

    def assess(self, system: str, evidence: str, schema: dict, counters: dict) -> Reply:
        # Conservative UTF-8 budget plus framing overhead; not a provider token measurement.
        serialized = system + evidence + json.dumps(schema, ensure_ascii=False)
        if len(serialized.encode("utf-8")) + 256 > self.settings.max_input_tokens:
            raise JudgeError("input_limit")
        result = self._request("/chat/completions", {
            "model": self.settings.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": evidence}],
            "temperature": self.settings.temperature,
            "max_tokens": self.settings.max_output_tokens,
            **({"reasoning_effort": self.settings.reasoning_effort} if self.settings.reasoning_effort else {}),
            "response_format": {"type": "json_schema", "json_schema": {
                "name": "gw4_assessment", "strict": True, "schema": schema,
            }},
        }, counters)
        try:
            choice = result["choices"][0]
            message = choice["message"]
            if message.get("refusal") or choice.get("finish_reason") == "content_filter":
                raise JudgeError("refusal")
            content = message["content"]
            if choice.get("finish_reason") not in (None, "stop") or not isinstance(content, str):
                raise JudgeError("invalid_output", reason="incomplete_completion")
        except (KeyError, IndexError, TypeError, AttributeError):
            raise JudgeError("invalid_output") from None
        usage = result.get("usage")
        return Reply(content, {
            key: value for key, value in (usage.items() if isinstance(usage, dict) else ())
            if key in {"prompt_tokens", "completion_tokens", "total_tokens"} and type(value) is int and value >= 0
        })


def provider_status(check: bool = False) -> dict:
    try:
        settings = settings_from_env()
    except JudgeError as exc:
        return {"status": exc.args[0], "message": ERRORS[exc.args[0]]}
    status = {
        "provider": settings.provider, "model": settings.model, "host": settings.host,
        "remote": settings.remote, "maximum_records": settings.max_records,
        "status": "configured", "message": "Configured; connectivity has not been checked.",
    }
    if check:
        try:
            ChatProvider(settings).check()
            status.update(status="reachable", message="Model is listed; structured inference is not verified by this check.")
        except JudgeError as exc:
            status.update(status=exc.args[0], message=ERRORS[exc.args[0]])
    return status
