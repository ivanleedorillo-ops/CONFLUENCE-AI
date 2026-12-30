"""Single-request bounds for scoped research inference. No network probes or retries."""

import asyncio
import hashlib
import json
import math
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Event

import httpx


@dataclass(frozen=True)
class RequestProfile:
    name: str
    connect: float
    write: float
    pool: float
    read_idle: float
    absolute: float
    output: int
    response_bytes: int = 65536

    def __post_init__(self):
        phases = (self.connect, self.write, self.pool, self.read_idle)
        max_abs = 210 if self.name in ("research_v52", "research_extended") else 120
        if not all(math.isfinite(x) and 0 < x <= self.absolute <= max_abs for x in phases):
            raise ValueError("Invalid request deadlines")
        if (
            type(self.output) is not int
            or type(self.response_bytes) is not int
            or not 1 <= self.output <= 4096
            or not 1 <= self.response_bytes <= 262144
        ):
            raise ValueError("Invalid response limits")


MINIMAL = RequestProfile("minimal", 10, 10, 5, 60, 90, 64, 8192)
RESEARCH = RequestProfile("research", 10, 15, 5, 90, 120, 2048)
RESEARCH_V52 = RequestProfile("research_v52", 10, 10, 5, 150, 165, 2048)
CATALOG = RequestProfile("catalog", 10, 10, 5, 25, 30, 1, 262144)
APPROVED_CHAT_PROFILES = (MINIMAL, RESEARCH, RESEARCH_V52)
ROLE_LIMITS = {
    "market_analyst": 2000,
    "strategy_researcher": 3000,
    "risk_analyst": 2000,
    "backtest_reviewer": 3000,
    "research_coordinator": 2000,
}
CAPABILITIES = {
    "model": "qwen/qwen4-35b-a3b",
    "format": "chat/completions",
    "reasoning": {"chat_template_kwargs": {"enable_thinking": False}},
    "output_parameter": "max_tokens",
    "streaming": "UNKNOWN",
    "structured_output": "UNKNOWN",
    "usage_reporting": "UNKNOWN",
    "context_limit": "UNKNOWN",
    "provenance": "Operation 07 catalog listing and archived request configuration. Offline serialization only.",
}


def estimate_input(system, user):
    # One token per UTF-8 byte plus a fixed allowance for role wrappers, template and generation prefix.
    # This is an estimate, not a tokenizer guarantee. Reconcile actual usage and stop on overshoot.
    return len((system or "").encode()) + len(user.encode()) + 128


class Incomplete(httpx.RequestError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


class BoundedResponse:
    def __init__(self, profile, expiry, cycle, campaign, cancel, streaming, output):
        if any(x is not None and not math.isfinite(x) for x in (cycle, campaign)):
            raise ValueError("Invalid campaign or cycle deadline")
        self.profile = profile
        self.expiry = datetime.fromisoformat(expiry)
        self.cancel = cancel
        self.streaming = streaming
        self.output = output
        self.start = self.last = time.monotonic()
        limits = {
            "absolute_deadline": self.start + profile.absolute,
            "grant_expired": self.start
            + (self.expiry - datetime.now(timezone.utc)).total_seconds(),
        }
        if cycle is not None:
            limits["cycle_deadline"] = cycle
        if campaign is not None:
            limits["campaign_deadline"] = campaign
        self.reason, self.deadline = min(limits.items(), key=lambda pair: pair[1])
        self.trace = dict(
            profile=profile.name,
            streaming=streaming,
            states=["PREPARED"],
            bytes=0,
            first_byte_ms=None,
            first_content_ms=None,
            max_idle_ms=0,
            deadline_source=self.reason,
            effective_seconds=round(self.deadline - self.start, 3),
        )
        self.buffer = bytearray()
        self.sha = hashlib.sha256()
        self.text = []
        self.done = self.finished = False
        self.usage = None
        self.model = None

    def check(self):
        if self.cancel and self.cancel.is_set():
            raise Incomplete("cancelled")
        if datetime.now(timezone.utc) >= self.expiry:
            raise Incomplete("grant_expired")
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise Incomplete(self.reason)
        return left

    def timeout(self):
        left = self.check()
        p = self.profile
        return httpx.Timeout(
            connect=min(p.connect, left),
            write=min(p.write, left),
            pool=min(p.pool, left),
            read=min(p.read_idle, left),
        )

    def accept(self, chunk):
        if not chunk:
            return
        self.check()
        now = time.monotonic()
        gap = (now - self.last) * 1000
        self.trace["max_idle_ms"] = max(self.trace["max_idle_ms"], round(gap, 2))
        if gap > self.profile.read_idle * 1000:
            raise Incomplete("read_idle_timeout")
        self.last = now
        if self.trace["first_byte_ms"] is None:
            self.trace["first_byte_ms"] = round((now - self.start) * 1000, 2)
            self.trace["states"].append("FIRST_BYTE_RECEIVED")
        self.trace["bytes"] += len(chunk)
        if self.trace["bytes"] > self.profile.response_bytes:
            raise Incomplete("oversized_response")
        self.sha.update(chunk)
        self.buffer.extend(chunk)
        if self.streaming:
            while b"\n" in self.buffer:
                line, _, tail = self.buffer.partition(b"\n")
                self.buffer = bytearray(tail)
                self._line(line.rstrip(b"\r"))

    def _line(self, line):
        if not line or line.startswith(b":"):
            return
        if not line.startswith(b"data:") or self.done:
            raise Incomplete("malformed_sse")
        data = line[5:].strip()
        if data == b"[DONE]":
            self.done = True
            return
        try:
            event = json.loads(data.decode("utf8"))
            choices = event["choices"]
            if not isinstance(choices, list) or len(choices) > 1:
                raise TypeError
            if event.get("model"):
                if self.model and event["model"] != self.model:
                    raise Incomplete("model_mismatch")
                self.model = event["model"]
            if event.get("usage") is not None:
                if self.usage is not None or not self.finished:
                    raise Incomplete("invalid_usage")
                self.usage = event["usage"]
            if not choices:
                if self.usage is None:
                    raise TypeError
                return
            choice = choices[0]
            delta = choice["delta"]
            if self.finished or choice.get("index", 0) != 0:
                raise TypeError
            if (
                delta.get("tool_calls")
                or delta.get("function_call")
                or delta.get("reasoning_content")
            ):
                raise Incomplete("unsupported_output")
            content = delta.get("content") or ""
            if not isinstance(content, str):
                raise TypeError
            if content:
                if not self.text:
                    self.trace["first_content_ms"] = round(
                        (time.monotonic() - self.start) * 1000, 2
                    )
                    self.trace["states"].append("PARTIAL_CONTENT_RECEIVED")
                self.text.append(content)
                if sum(len(x.encode()) for x in self.text) > self.output * 4:
                    raise Incomplete("output_limit")
            if choice.get("finish_reason") is not None:
                if choice["finish_reason"] != "stop":
                    raise Incomplete("incomplete_finish")
                self.finished = True
        except (TypeError, KeyError, ValueError, AttributeError, UnicodeError) as exc:
            raise Incomplete("invalid_sse_json") from exc

    def finish(self, status):
        self.check()
        raw = bytes(self.buffer)
        if self.streaming and status == 200:
            if raw.strip() or not self.done or not self.finished or not self.text:
                raise Incomplete("incomplete_stream")
            if not isinstance(self.usage, dict) or not self.usage.get("total_tokens"):
                raise Incomplete("missing_usage")
            raw = json.dumps(
                dict(
                    model=self.model,
                    usage=self.usage,
                    choices=[
                        dict(
                            finish_reason="stop",
                            message=dict(content="".join(self.text)),
                        )
                    ],
                )
            ).encode()
        if self.streaming and status == 200:
            try:
                parsed = json.loads("".join(self.text))
            except ValueError as exc:
                raise Incomplete("invalid_structured_json") from exc
            if not isinstance(parsed, dict):
                raise Incomplete("invalid_structured_json")
        self.trace["states"].append("RESPONSE_COMPLETED")
        return raw

    def audit(self):
        self.trace.update(
            total_ms=round((time.monotonic() - self.start) * 1000, 2),
            trailing_idle_ms=round((time.monotonic() - self.last) * 1000, 2),
            response_sha256=self.sha.hexdigest(),
        )
        return self.trace

    def start_response(self, resp):
        self.check()
        self.trace["states"].append("RESPONSE_STARTED")
        self.trace["http_status"] = resp.status_code
        if resp.headers.get("content-encoding", "identity").lower() != "identity":
            raise Incomplete("unsupported_encoding")
        if resp.status_code != 200:
            self.streaming = False

    def receive(self, client, url, headers, payload, *, method="POST"):
        headers = {**headers, "Accept-Encoding": "identity"}
        if self.streaming:
            headers["Accept"] = "text/event-stream"
        args = dict(
            headers=headers,
            json=payload,
            timeout=self.timeout(),
            follow_redirects=False,
        )
        if client is None:
            return asyncio.run(self._receive_async(url, args, method))
        # Injected synchronous transports are restricted to MockTransport by the provider.
        with client.stream(method, url, **args) as resp:
            self.start_response(resp)
            for chunk in resp.iter_bytes():
                self.accept(chunk)
            return resp, self.finish(resp.status_code)

    async def _receive_async(self, url, args, method):
        async def read():
            async with httpx.AsyncClient(
                verify=True, follow_redirects=False, trust_env=False
            ) as client:
                async with client.stream(method, url, **args) as resp:
                    self.start_response(resp)
                    async for chunk in resp.aiter_bytes():
                        self.accept(chunk)
                    return resp, self.finish(resp.status_code)

        task = asyncio.create_task(read())
        try:
            while not task.done():
                await asyncio.wait(
                    {task}, timeout=min(self.check(), 0.1 if self.cancel else 120)
                )
            return task.result()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
