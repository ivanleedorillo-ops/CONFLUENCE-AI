"""Optional NVIDIA NIM API provider adapter with strict safety gates and local fallback.

Safety invariants:
  - Disabled by default unless NVIDIA_NIM_ENABLED=true AND NVIDIA_NIM_API_KEY is set in env.
  - Never transmits research data externally unless allow_external_transmission=True is explicitly granted.
  - Never logs or serializes API keys.
  - Implements rate limiting, timeouts, exponential backoff retries, and usage logging.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any

import httpx


class ExternalTransmissionBlockedError(PermissionError):
    """Raised when attempting an external LLM API call without explicit authorization."""


@dataclass
class NimUsageRecord:
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    latency_ms: float
    status_code: int


@dataclass
class NvidiaNimConfig:
    enabled: bool = False
    base_url: str = "https://integrate.api.nvidia.com/v1"
    model: str = "meta/llama-3.1-70b-instruct"
    timeout_seconds: float = 30.0
    max_retries: int = 3
    backoff_base_seconds: float = 0.5
    min_request_interval_seconds: float = 0.5
    allow_external_transmission: bool = False

    @classmethod
    def from_env(cls, *, allow_external_transmission: bool = False) -> "NvidiaNimConfig":
        enabled_env = os.environ.get("NVIDIA_NIM_ENABLED", "false").strip().lower() in ("1", "true", "yes")
        return cls(
            enabled=enabled_env,
            base_url=os.environ.get("NVIDIA_NIM_BASE_URL", "https://integrate.api.nvidia.com/v1").rstrip("/"),
            model=os.environ.get("NVIDIA_NIM_MODEL", "meta/llama-3.1-70b-instruct"),
            allow_external_transmission=allow_external_transmission,
        )


class NvidiaNimProvider:
    """Optional NVIDIA NIM chat-completions client with safe local fallback."""

    def __init__(
        self,
        config: NvidiaNimConfig | None = None,
        *,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.config = config or NvidiaNimConfig.from_env(allow_external_transmission=False)
        self._client = http_client
        self._last_request_monotonic: float = 0.0
        self.usage_log: list[NimUsageRecord] = field(default_factory=list) if False else []

    def _api_key(self) -> str | None:
        key = os.environ.get("NVIDIA_NIM_API_KEY", "").strip()
        return key or None

    def is_available(self) -> bool:
        return bool(
            self.config.enabled
            and self.config.allow_external_transmission
            and self._api_key() is not None
        )

    def complete_json_or_fallback(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        fallback_fn: Any,
    ) -> tuple[dict[str, Any], str]:
        """Attempt NVIDIA NIM ONLY if explicitly enabled and authorized; otherwise run local deterministic fallback."""
        if not self.config.enabled or self._api_key() is None:
            return fallback_fn(), "local_deterministic"

        if not self.config.allow_external_transmission:
            raise ExternalTransmissionBlockedError(
                "Refusing to send research data to NVIDIA NIM without explicit allow_external_transmission=True authorization."
            )

        api_key = self._api_key()
        assert api_key is not None

        # Respect minimum interval rate limit
        elapsed = time.monotonic() - self._last_request_monotonic
        if self._last_request_monotonic > 0 and elapsed < self.config.min_request_interval_seconds:
            time.sleep(self.config.min_request_interval_seconds - elapsed)

        url = f"{self.config.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.config.model,
            "temperature": 0.1,
            "max_tokens": 1024,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

        own_client = self._client is None
        client = self._client or httpx.Client(timeout=self.config.timeout_seconds)
        try:
            for attempt in range(self.config.max_retries):
                t0 = time.monotonic()
                try:
                    self._last_request_monotonic = t0
                    resp = client.post(url, headers=headers, json=payload)
                    latency_ms = round((time.monotonic() - t0) * 1000.0, 2)

                    if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.config.max_retries - 1:
                        time.sleep(self.config.backoff_base_seconds * (2**attempt))
                        continue

                    resp.raise_for_status()
                    body = resp.json()
                    usage = body.get("usage", {})
                    self.usage_log.append(
                        NimUsageRecord(
                            model=self.config.model,
                            prompt_tokens=int(usage.get("prompt_tokens", 0)),
                            completion_tokens=int(usage.get("completion_tokens", 0)),
                            total_tokens=int(usage.get("total_tokens", 0)),
                            latency_ms=latency_ms,
                            status_code=resp.status_code,
                        )
                    )
                    content = body["choices"][0]["message"]["content"]
                    return {"raw_model_response": content, "usage": usage}, "nvidia_nim"
                except httpx.HTTPError:
                    if attempt < self.config.max_retries - 1:
                        time.sleep(self.config.backoff_base_seconds * (2**attempt))
                        continue
                    # Graceful deterministic fallback on transient provider failure
                    return fallback_fn(), "local_deterministic"
        finally:
            if own_client:
                client.close()

        return fallback_fn(), "local_deterministic"
