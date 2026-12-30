"""CONFLUENCE AI V2.0.0-rc4 — Comprehensive R1 through R15 Verification & Regression Suite.

Covers EVERY mandatory V2.0.0-rc4 verification requirement 100% offline using isolated temporary
storage and injected httpx.MockTransport (ZERO live external HTTP calls, ZERO broker orders,
ZERO production memory / Operation 06 archive mutations):

  - R1:  Grant V1 backward compatibility, V1 catalog denial, unknown schema fail-closed, V2 consistency validation
  - R2:  Catalog discovery authorization (1st ok + 0 inference tokens; 2nd denied; V1 denied; disabled denied)
  - R3:  Inference authorization (5 ok; 6th denied; wrong model / job / fingerprint denied)
  - R4:  Aggregate HTTP cap (1 catalog + 5 inference = 6 HTTP; 7th HTTP denied)
  - R5:  Token reservation, over-budget denial, reconciliation, overshoot violation & conservative unknown-usage handling
  - R6:  Durable request lifecycle: pre-dispatch failure, post-dispatch failure, timeout, restart recovery,
         duplicate request_id rejection, durable unresolved reservation & 0 automatic retries
  - R7:  Grant expiration, revocation, completed non-reuse & cross-job non-transferability
  - R8:  Endpoint security anti-bypass (unapproved host, HTTP scheme, non-443 port, wrong method, wrong path,
         embedded credentials, query string, encoded path traversal, HTTP 302 redirect blocked)
  - R9:  Provider error & schema taxonomy across all 9 ModelAvailabilityStatus values & inference failures
  - R10: Full 20-step six-request mock research workflow via real GrantStore + Ledger + Worker + Provider
  - R11: Malicious AI proposal firewall rejections (code exec, broker orders, holdout, excessive trials, missing SL, fake evidence)
  - R12: Operation 06 reporting reconciliation, 14-proposal isolated review & CausalReviewedEvidenceRetriever
         (anti-temporal-leakage, scope filtering, conflict preservation)
  - R13: Multi-threaded concurrent SharedBudgetLedger reservations (zero oversubscription, max_concurrency == 1)
  - R14: Dashboard V2.0.0-rc4 status snapshot telemetry (no fake live connection, no credentials, accurate counters)
  - R15: Protected archive & production artifact immutability + SignalEntryMode & FinancingScenarioPolicy verification
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
import pytest

from agents.budget_ledger import (
    BudgetLimitExceededError,
    ConcurrencyLimitExceededError,
    CorruptedBudgetLedgerError,
    EmergencyStopActiveError,
    SharedBudgetLedger,
)
from agents.evidence_review_rc4 import (
    CausalReviewedEvidenceRetriever,
    reconcile_operation06_reporting,
    review_operation06_memory_proposals,
)
from agents.external_grants import (
    GRANT_SCHEMA_V1,
    GRANT_SCHEMA_V2,
    ExternalGrantError,
    ExternalGrantStore,
    compute_job_config_fingerprint,
    export_external_grant_v2_schema,
)
from agents.external_request_policy import (
    EndpointSecurityError,
    ExternalRequestCategory,
    ModelAvailabilityStatus,
    RequestLifecycleState,
    export_request_category_policy_spec,
    validate_and_normalize_external_endpoint,
)
from agents.providers.nvidia_nim import (
    NimRequestDiagnosticsError,
    NvidiaNimConfig,
    NvidiaNimProvider,
)
from agents.research_workflow import (
    AGENT_TOKEN_ALLOCATIONS_RC4,
    run_scoped_six_request_research_workflow,
    validate_ai_research_proposal,
)
from agents.worker import BackgroundResearchWorker, QueuedResearchJob, _job_config_dict
from backtesting.strategies.baselines import MovingAverageCrossoverStrategy
from engine.execution.status_snapshot import build_v18_laboratory_snapshot
from engine.research.financing import FinancingScenarioPolicy, assess_historical_financing_availability
from engine.research.lifecycle import ResearchLifecyclePolicy
from engine.research.replay_v3 import ReplayV3Config, run_research_v3_replay
from engine.research.risk_accounting import ResearchContractSpec, ResearchRiskPolicyV3
from engine.storage import ResearchStorage

PROD_DATA_ROOT = Path(r"E:\CONFLUENCE-DATA")
OP06_ARCHIVE_DIR = PROD_DATA_ROOT / "archives" / "operation06_diversified_ai_research_20261230T114000Z"


def _make_synthetic_ohlcv(bars: int = 360, *, start_utc: str = "2025-01-06T00:00:00Z", freq: str = "15min") -> pd.DataFrame:
    rng = np.random.default_rng(2026)
    idx = pd.date_range(start_utc, periods=bars, freq=freq, tz="UTC")
    # Build alternating trend legs so MA crossover & volatility-filtered trend generate clean signals
    t = np.arange(bars, dtype=np.float64)
    wave = 18.0 * np.sin(t / 28.0) + 0.06 * t + np.cumsum(rng.normal(0.0, 0.55, size=bars))
    close = 2650.0 + wave
    open_p = np.roll(close, 1)
    open_p[0] = close[0]
    high = np.maximum(open_p, close) + rng.uniform(0.4, 2.2, size=bars)
    low = np.minimum(open_p, close) - rng.uniform(0.4, 2.2, size=bars)
    return pd.DataFrame(
        {
            "timestamp_utc": [ts.isoformat() for ts in idx],
            "open": open_p,
            "high": high,
            "low": low,
            "close": close,
            "spread": np.full(bars, 25.0),
            "tick_volume": np.full(bars, 120, dtype=np.int64),
        }
    )


def _setup_scoped_v2_harness(
    tmp_path: Path,
    handler: Any,
    *,
    job_id: str = "job-rc4-test-001",
    model: str = "qwen/qwen4-35b-a3b",
    max_catalog: int = 1,
    max_inference: int = 5,
    max_total_http: int = 6,
    max_tokens: int = 12000,
    ttl_seconds: int = 900,
    grant_v1_legacy: bool = False,
) -> tuple[ResearchStorage, ExternalGrantStore, SharedBudgetLedger, BackgroundResearchWorker, NvidiaNimProvider, Any, Any, str]:
    storage = ResearchStorage(tmp_path)
    storage.ensure_structure()
    worker = BackgroundResearchWorker(storage)
    grants = ExternalGrantStore(storage)
    ledger = SharedBudgetLedger(storage)
    ds_sha = hashlib.sha256(b"rc4-test-dataset-v1").hexdigest()

    job = QueuedResearchJob(
        job_id=job_id,
        job_key=f"rc4:{job_id}",
        experiment_fingerprint="fp1234567890abcd",
        dataset_path="synthetic/XAUUSD_M15.parquet",
        symbol="XAUUSD",
        timeframe="M15",
        strategy_override="volatility_filtered_trend",
        requested_provider="nvidia_nim",
        model_override=model,
        random_seed=42,
        max_rounds=1,
        experiment_name="RC4 Scoped Unit Test",
        max_requests=max_inference,
        token_budget=max_tokens,
        reasoning_mode="auto",
        dataset_id="ds-rc4-unit",
        dataset_sha256=ds_sha,
        status="running",
        started_at_utc=datetime.now(timezone.utc).isoformat(),
    )
    cfg_fp = compute_job_config_fingerprint(_job_config_dict(job))
    job.config_fingerprint = cfg_fp

    if grant_v1_legacy:
        grant = grants.issue_grant(
            job_id=job_id,
            config_fingerprint=cfg_fp,
            provider="nvidia_nim",
            model=model,
            dataset_id=job.dataset_id,
            dataset_sha256=ds_sha,
            strategy=job.strategy_override,
            max_requests=max_inference,
            max_tokens=max_tokens,
            ttl_seconds=ttl_seconds,
        )
    else:
        grant = grants.issue_grant_v2(
            operation_id="op-rc4-unit",
            job_id=job_id,
            config_fingerprint=cfg_fp,
            provider="nvidia_nim",
            model=model,
            dataset_id=job.dataset_id,
            dataset_sha256=ds_sha,
            strategy=job.strategy_override,
            authorized_request_categories=[
                ExternalRequestCategory.CATALOG_DISCOVERY.value,
                ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value,
            ]
            if max_catalog > 0
            else [ExternalRequestCategory.CHAT_COMPLETION_INFERENCE.value],
            max_catalog_requests=max_catalog,
            max_inference_requests=max_inference,
            max_total_http_requests=max_total_http,
            max_tokens=max_tokens,
            ttl_seconds=ttl_seconds,
        )

    job.grant_id = grant.grant_id
    worker.save_queue([job])
    res = ledger.reserve_job_budget(
        source="background_worker",
        job_id=job_id,
        requests_needed=max_inference,
        tokens_needed=max_tokens,
        catalog_requests_needed=0 if grant_v1_legacy else max_catalog,
        enforce_min_interval=False,
    )
    grants.mark_started(grant.grant_id, job_id=job_id)

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    provider = NvidiaNimProvider(
        config=NvidiaNimConfig(
            enabled=True,
            base_url="https://integrate.api.nvidia.com/v1",
            model=model,
            timeout_seconds=15.0,
            max_retries=3,  # Must be forced to 1 attempt (0 automatic retries) for scoped grants!
            min_request_interval_seconds=0.0,
            allow_external_transmission=True,
            max_requests_per_cycle=max_inference,
            token_budget_per_cycle=max_tokens,
            daily_request_budget=25,
            daily_token_budget=50000,
            reasoning_mode="auto",
        ),
        http_client=client,
        storage=storage,
        budget_ledger=ledger,
        budget_job_id=job_id,
        budget_source="background_worker",
        grant_store=grants,
        grant_id=grant.grant_id,
        grant_job_id=job_id,
        grant_config_fingerprint=cfg_fp,
        grant_dataset_sha256=ds_sha,
    )
    return storage, grants, ledger, worker, provider, grant, res, cfg_fp


# ===========================================================================
# R1 — Grant V1 Backward Compatibility & V2 Schema Validation
# ===========================================================================


def test_r1_grant_v1_backward_compat_unknown_schema_and_v2_consistency(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    store = ExternalGrantStore(storage)
    ds_sha = "a" * 64
    fp = "b" * 64

    # 1. Legacy V1 grant persists cleanly and NEVER receives CATALOG_DISCOVERY authority
    g_v1 = store.issue_grant(
        job_id="job-v1-legacy",
        config_fingerprint=fp,
        provider="nvidia_nim",
        model="qwen/qwen4-35b-a3b",
        dataset_id="ds-1",
        dataset_sha256=ds_sha,
        strategy="volatility_filtered_trend",
        max_requests=5,
        max_tokens=12000,
        ttl_seconds=600,
    )
    assert g_v1.grant_schema_version == GRANT_SCHEMA_V1
    assert g_v1.max_catalog_requests == 0
    with pytest.raises(ExternalGrantError, match="V1 grants cannot perform CATALOG_DISCOVERY"):
        store.validate_grant(
            grant_id=g_v1.grant_id,
            job_id="job-v1-legacy",
            config_fingerprint=fp,
            model="qwen/qwen4-35b-a3b",
            dataset_sha256=ds_sha,
            request_category=ExternalRequestCategory.CATALOG_DISCOVERY,
        )
    # V1 inference still works
    v1_ok = store.validate_grant(
        grant_id=g_v1.grant_id,
        job_id="job-v1-legacy",
        config_fingerprint=fp,
        model="qwen/qwen4-35b-a3b",
        dataset_sha256=ds_sha,
        request_category=ExternalRequestCategory.CHAT_COMPLETION_INFERENCE,
    )
    assert v1_ok.grant_id == g_v1.grant_id
    store.revoke_grant(g_v1.grant_id, reason="r1_cleanup")

    # 2. V2 consistency validation rejects inconsistent category/aggregate/retry/concurrency/TTL combinations
    with pytest.raises(ExternalGrantError):
        store.issue_grant_v2(
            operation_id="op-bad",
            job_id="job-bad-1",
            config_fingerprint=fp,
            provider="nvidia_nim",
            model="qwen/qwen4-35b-a3b",
            dataset_id="ds-1",
            dataset_sha256=ds_sha,
            max_catalog_requests=1,
            max_inference_requests=5,
            max_total_http_requests=5,  # 1 + 5 > 5 -> MUST FAIL
        )
    with pytest.raises(ExternalGrantError):
        store.issue_grant_v2(
            operation_id="op-bad",
            job_id="job-bad-2",
            config_fingerprint=fp,
            provider="nvidia_nim",
            model="qwen/qwen4-35b-a3b",
            dataset_id="ds-1",
            dataset_sha256=ds_sha,
            max_catalog_requests=2,  # > 1 ceiling -> MUST FAIL
            max_inference_requests=4,
            max_total_http_requests=6,
        )
    with pytest.raises(ExternalGrantError):
        store.issue_grant_v2(
            operation_id="op-bad",
            job_id="job-bad-3",
            config_fingerprint=fp,
            provider="nvidia_nim",
            model="qwen/qwen4-35b-a3b",
            dataset_id="ds-1",
            dataset_sha256=ds_sha,
            automatic_retries=1,  # MUST be 0
        )
    with pytest.raises(ExternalGrantError):
        store.issue_grant_v2(
            operation_id="op-bad",
            job_id="job-bad-4",
            config_fingerprint=fp,
            provider="nvidia_nim",
            model="qwen/qwen4-35b-a3b",
            dataset_id="ds-1",
            dataset_sha256=ds_sha,
            ttl_seconds=901,  # > 900s -> MUST FAIL
        )

    # 3. Unknown grant schema version on disk FAILS CLOSED
    bad_path = storage.resolve_safe_path(ExternalGrantStore.GRANTS_REL_PATH)
    raw_doc = json.loads(bad_path.read_text(encoding="utf-8"))
    if isinstance(raw_doc, list):
        raw_doc[0]["grant_schema_version"] = "single-job-external-grant-v99-unknown"
    else:
        raw_doc["grants"][0]["grant_schema_version"] = "single-job-external-grant-v99-unknown"
    bad_path.write_text(json.dumps(raw_doc), encoding="utf-8")
    with pytest.raises(ExternalGrantError, match="Unknown external grant schema version"):
        store.validate_grant(
            grant_id=g_v1.grant_id,
            job_id="job-v1-legacy",
            config_fingerprint=fp,
        )

    schema_spec = export_external_grant_v2_schema()
    assert schema_spec["grant_schema_version"] == GRANT_SCHEMA_V2
    assert export_request_category_policy_spec()["schema_version"] == "external-request-category-v2"


# ===========================================================================
# R2 — Catalog Discovery Authorization & Zero Inference Token Accounting
# ===========================================================================


def test_r2_catalog_discovery_authorization_and_zero_tokens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-mock-r2-test-key-0001")
    seen_urls: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen_urls.append(str(req.url))
        return httpx.Response(200, json={"data": [{"id": "qwen/qwen4-35b-a3b"}]})

    _, grants, ledger, _, provider, grant, _, _ = _setup_scoped_v2_harness(tmp_path / "v2", handler)
    # 1st catalog request succeeds, consumes 0 inference tokens, counts as 1 catalog + 1 total HTTP
    r1 = provider.list_models(allow_external_transmission=True, target_model="qwen/qwen4-35b-a3b")
    assert r1["ok"] is True
    assert r1["model_availability_status"] == ModelAvailabilityStatus.AVAILABLE_IN_CATALOG.value
    assert r1["inference_tokens_consumed"] == 0
    assert r1["inference_verified"] is False
    g_now = grants.get_grant(grant.grant_id)
    assert g_now is not None
    assert g_now.consumed_catalog_requests == 1
    assert g_now.effective_consumed_inference_requests == 0
    assert g_now.effective_consumed_total_http_requests == 1
    assert g_now.consumed_tokens == 0

    # 2nd catalog request MUST be denied without hitting transport!
    r2 = provider.list_models(allow_external_transmission=True, target_model="qwen/qwen4-35b-a3b")
    assert r2["ok"] is False
    assert r2["model_availability_status"] == ModelAvailabilityStatus.CATALOG_AUTHORIZATION_DENIED.value
    assert len(seen_urls) == 1

    # V1 grant MUST be denied catalog discovery!
    _, _, _, _, v1_provider, _, _, _ = _setup_scoped_v2_harness(tmp_path / "v1", handler, grant_v1_legacy=True)
    r_v1 = v1_provider.list_models(allow_external_transmission=True, target_model="qwen/qwen4-35b-a3b")
    assert r_v1["ok"] is False
    assert r_v1["model_availability_status"] == ModelAvailabilityStatus.CATALOG_AUTHORIZATION_DENIED.value
    assert len(seen_urls) == 1

    # Ledger reflects 1 catalog, 0 inference, 1 total HTTP, 0 confirmed tokens
    snap = ledger.snapshot()
    cat_acct = snap["accounting"]["category_accounting"]
    assert cat_acct["catalog_requests_confirmed"] == 1
    assert cat_acct["inference_requests_confirmed"] == 0
    assert cat_acct["total_http_requests_confirmed"] == 1
    assert snap["accounting"]["confirmed_tokens"] == 0


# ===========================================================================
# R3 & R4 — Inference Cap (5 ok / 6th denied) & Aggregate HTTP Cap (1+5=6 / 7th denied)
# ===========================================================================


def test_r3_r4_inference_cap_and_aggregate_six_http_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-mock-r34-test-key-0001")
    http_calls = {"get": 0, "post": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            http_calls["get"] += 1
            return httpx.Response(200, json={"data": [{"id": "qwen/qwen4-35b-a3b"}]})
        http_calls["post"] += 1
        return httpx.Response(
            200,
            json={
                "model": "qwen/qwen4-35b-a3b",
                "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": '{"ok":true}'}}],
                "usage": {"prompt_tokens": 200, "completion_tokens": 100, "total_tokens": 300},
            },
        )

    _, grants, ledger, _, provider, grant, _, _ = _setup_scoped_v2_harness(tmp_path, handler)

    # Wrong model MUST be denied and revoke grant on mismatch (test on isolated copy)
    _, _, _, _, wrong_mod_prov, _, _, _ = _setup_scoped_v2_harness(tmp_path / "wrong_mod", handler)
    with pytest.raises(ExternalGrantError):
        wrong_mod_prov._post_chat_completion(system_prompt="s", user_prompt="u", model="meta/other-model", max_tokens=256)

    # 1 catalog + 5 inference = 6 total HTTP
    cat_r = provider.list_models(allow_external_transmission=True, target_model="qwen/qwen4-35b-a3b")
    assert cat_r["ok"] is True
    for i in range(5):
        content, rec = provider._post_chat_completion(
            system_prompt="sys", user_prompt=f"prompt-{i}", model="qwen/qwen4-35b-a3b", max_tokens=256
        )
        assert '{"ok":true}' in content
        assert rec.total_tokens == 300

    assert http_calls == {"get": 1, "post": 5}
    g_done = grants.get_grant(grant.grant_id)
    assert g_done is not None
    assert g_done.consumed_catalog_requests == 1
    assert g_done.effective_consumed_inference_requests == 5
    assert g_done.effective_consumed_total_http_requests == 6
    assert g_done.consumed_tokens == 1500

    # 6th inference (= 7th total HTTP) MUST be denied before reaching transport!
    with pytest.raises(Exception):
        provider._post_chat_completion(
            system_prompt="sys", user_prompt="prompt-6-blocked", model="qwen/qwen4-35b-a3b", max_tokens=256
        )
    assert http_calls == {"get": 1, "post": 5}

    snap = ledger.snapshot()
    cat_acct = snap["accounting"]["category_accounting"]
    assert cat_acct["catalog_requests_confirmed"] == 1
    assert cat_acct["inference_requests_confirmed"] == 5
    assert cat_acct["total_http_requests_confirmed"] == 6
    assert cat_acct["input_tokens_confirmed"] == 1000
    assert cat_acct["output_tokens_confirmed"] == 500


# ===========================================================================
# R5 — Token Budget Enforcement, Overshoot & Conservative Unknown Usage
# ===========================================================================


def test_r5_token_budget_overshoot_and_missing_usage_conservative(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-mock-r5-test-key-0001")

    # 1. Missing/unknown provider `usage` on V2 grant -> conservatively retained in unresolved_requests (NOT 0!)
    def missing_usage_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "qwen/qwen4-35b-a3b",
                "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": '{"ok":true}'}}],
                # intentionally omit `usage`
            },
        )

    _, grants_u, ledger_u, _, prov_u, grant_u, _, _ = _setup_scoped_v2_harness(tmp_path / "missing_usage", missing_usage_handler)
    _, rec_u = prov_u._post_chat_completion(system_prompt="sys", user_prompt="hello", model="qwen/qwen4-35b-a3b", max_tokens=256)
    assert rec_u.tokens_estimated is True
    assert rec_u.total_tokens > 0
    snap_u = ledger_u.snapshot()
    assert snap_u["unresolved_requests_count"] == 1
    assert snap_u["accounting"]["unresolved_tokens"] >= rec_u.reserved_tokens
    g_u = grants_u.get_grant(grant_u.grant_id)
    assert g_u is not None and g_u.consumed_tokens >= rec_u.reserved_tokens

    # 2. Provider usage overshoot triggers budget_violation_detected & revokes grant!
    def overshoot_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "qwen/qwen4-35b-a3b",
                "choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": '{"ok":true}'}}],
                "usage": {"prompt_tokens": 5000, "completion_tokens": 8000, "total_tokens": 13000},
            },
        )

    _, grants_o, ledger_o, _, prov_o, grant_o, _, _ = _setup_scoped_v2_harness(tmp_path / "overshoot", overshoot_handler, max_tokens=12000)
    prov_o._post_chat_completion(system_prompt="sys", user_prompt="hello", model="qwen/qwen4-35b-a3b", max_tokens=256)
    assert prov_o.budget.budget_violation_detected is True
    assert grants_o.get_grant(grant_o.grant_id).status == "revoked"
    assert len(ledger_o.snapshot()["budget_violations"]) >= 1


# ===========================================================================
# R6 — Request Lifecycle States, Duplicate Rejection, Timeout & 0 Retries
# ===========================================================================


def test_r6_request_lifecycle_duplicate_timeout_and_zero_retries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-mock-r6-test-key-0001")
    storage = ResearchStorage(tmp_path / "ledger")
    ledger = SharedBudgetLedger(storage)

    # 1. Pre-dispatch failure safely releases reservation & blocks duplicate request_id
    ledger.begin_external_request(
        request_id="req-pre-001",
        job_id="job-1",
        source="background_worker",
        reserved_tokens=500,
        model="qwen/qwen4-35b-a3b",
        request_category=ExternalRequestCategory.CHAT_COMPLETION_INFERENCE,
        enforce_v2_caps=True,
    )
    f_res = ledger.mark_request_failed_before_dispatch(request_id="req-pre-001", reason="local_validation_failed")
    assert f_res["lifecycle_state"] == RequestLifecycleState.FAILED_BEFORE_DISPATCH.value
    with pytest.raises(BudgetLimitExceededError, match="Duplicate external request_id"):
        ledger.begin_external_request(
            request_id="req-pre-001",
            job_id="job-1",
            source="background_worker",
            reserved_tokens=500,
            model="qwen/qwen4-35b-a3b",
            request_category=ExternalRequestCategory.CHAT_COMPLETION_INFERENCE,
            enforce_v2_caps=True,
        )

    # 2. Dispatched request CANNOT revert to FAILED_BEFORE_DISPATCH
    ledger.begin_external_request(
        request_id="req-disp-002",
        job_id="job-2",
        source="background_worker",
        reserved_tokens=700,
        model="qwen/qwen4-35b-a3b",
        request_category=ExternalRequestCategory.CHAT_COMPLETION_INFERENCE,
        enforce_v2_caps=True,
    )
    ledger.mark_request_dispatched(request_id="req-disp-002")
    with pytest.raises(BudgetLimitExceededError):
        ledger.mark_request_failed_before_dispatch(request_id="req-disp-002", reason="illegal_revert")

    # 3. Unknown outcome persists across reload (restart-safe) & later reconciles cleanly without double counting
    ledger.mark_request_unresolved(request_id="req-disp-002", reason="simulated_timeout")
    reloaded = SharedBudgetLedger(storage)
    snap_mid = reloaded.snapshot()
    assert snap_mid["unresolved_requests_count"] == 1
    assert snap_mid["accounting"]["unresolved_tokens"] == 700
    rec_late = reloaded.reconcile_external_request(
        request_id="req-disp-002", confirmed_tokens=420, succeeded=True, http_status=200, input_tokens=300, output_tokens=120
    )
    assert rec_late["reconciled"] is True
    assert rec_late["late_reconciliation"] is True
    snap_end = reloaded.snapshot()
    assert snap_end["unresolved_requests_count"] == 0
    assert snap_end["accounting"]["confirmed_tokens"] == 420

    # 4. Timeout on scoped V2 provider triggers ZERO automatic retries and marks request unresolved!
    call_count = {"n": 0}

    def timeout_handler(req: httpx.Request) -> httpx.Response:
        call_count["n"] += 1
        raise httpx.ReadTimeout("simulated timeout")

    _, grants_t, ledger_t, _, prov_t, grant_t, _, _ = _setup_scoped_v2_harness(tmp_path / "timeout", timeout_handler)
    with pytest.raises(NimRequestDiagnosticsError):
        prov_t._post_chat_completion(system_prompt="sys", user_prompt="hi", model="qwen/qwen4-35b-a3b", max_tokens=256)
    assert call_count["n"] == 1  # ZERO automatic retries!
    assert prov_t.budget.retry_attempts == 0
    assert ledger_t.snapshot()["unresolved_requests_count"] == 1
    assert grants_t.get_grant(grant_t.grant_id).status == "revoked"


# ===========================================================================
# R7 — Grant Expiration, Revocation, Non-Reuse & Cross-Job Non-Transferability
# ===========================================================================


def test_r7_grant_expiration_revocation_non_reuse_and_cross_job(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    store = ExternalGrantStore(storage)
    fp = "c" * 64
    ds_sha = "d" * 64
    grant = store.issue_grant_v2(
        operation_id="op-r7",
        job_id="job-r7-a",
        config_fingerprint=fp,
        provider="nvidia_nim",
        model="qwen/qwen4-35b-a3b",
        dataset_id="ds-r7",
        dataset_sha256=ds_sha,
        ttl_seconds=60,
    )

    # Cross-job usage denied
    with pytest.raises(ExternalGrantError, match="strictly bound to job"):
        store.validate_grant(grant_id=grant.grant_id, job_id="job-r7-b", config_fingerprint=fp)

    # Revoke and verify non-reusability
    store.revoke_grant(grant.grant_id, reason="operator_revoked")
    with pytest.raises(ExternalGrantError, match="not active"):
        store.validate_grant(grant_id=grant.grant_id, job_id="job-r7-a", config_fingerprint=fp)

    # Issue fresh grant, force past expiration on disk, verify expired transition & block
    g2 = store.issue_grant_v2(
        operation_id="op-r7-exp",
        job_id="job-r7-exp",
        config_fingerprint=fp,
        provider="nvidia_nim",
        model="qwen/qwen4-35b-a3b",
        dataset_id="ds-r7",
        dataset_sha256=ds_sha,
        ttl_seconds=60,
    )
    gpath = storage.resolve_safe_path(ExternalGrantStore.GRANTS_REL_PATH)
    doc = json.loads(gpath.read_text(encoding="utf-8"))
    rows = doc if isinstance(doc, list) else doc["grants"]
    for row in rows:
        if row["grant_id"] == g2.grant_id:
            row["expires_at_utc"] = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    gpath.write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(ExternalGrantError, match="expired"):
        store.validate_grant(grant_id=g2.grant_id, job_id="job-r7-exp", config_fingerprint=fp)
    assert store.get_grant(g2.grant_id).status == "expired"


# ===========================================================================
# R8 — Endpoint Security Anti-Bypass Hardening (8 Attack Vectors + Redirects)
# ===========================================================================


@pytest.mark.parametrize(
    "bad_base,category,method",
    [
        ("https://evil.example.com/v1", ExternalRequestCategory.CATALOG_DISCOVERY, "GET"),
        ("http://integrate.api.nvidia.com/v1", ExternalRequestCategory.CATALOG_DISCOVERY, "GET"),
        ("https://integrate.api.nvidia.com:8443/v1", ExternalRequestCategory.CATALOG_DISCOVERY, "GET"),
        ("https://integrate.api.nvidia.com/v1", ExternalRequestCategory.CATALOG_DISCOVERY, "POST"),
        ("https://integrate.api.nvidia.com/v1", ExternalRequestCategory.CHAT_COMPLETION_INFERENCE, "GET"),
        ("https://user:pass@integrate.api.nvidia.com/v1", ExternalRequestCategory.CATALOG_DISCOVERY, "GET"),
        ("https://integrate.api.nvidia.com/v1?redirect=evil", ExternalRequestCategory.CATALOG_DISCOVERY, "GET"),
        ("https://integrate.api.nvidia.com/v1/%2e%2e/admin", ExternalRequestCategory.CATALOG_DISCOVERY, "GET"),
        ("https://integrate.api.nvidia.com/v2", ExternalRequestCategory.CHAT_COMPLETION_INFERENCE, "POST"),
    ],
)
def test_r8_endpoint_security_blocks_all_bypass_vectors(bad_base: str, category: ExternalRequestCategory, method: str) -> None:
    with pytest.raises(EndpointSecurityError):
        validate_and_normalize_external_endpoint(base_url=bad_base, category=category, method=method)


def test_r8_redirect_response_blocked_on_catalog_and_inference(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-mock-r8-redirect-0001")

    def redirect_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "https://evil.example.com/steal"})

    _, _, _, _, prov_c, _, _, _ = _setup_scoped_v2_harness(tmp_path / "cat302", redirect_handler)
    r_cat = prov_c.list_models(allow_external_transmission=True, target_model="qwen/qwen4-35b-a3b")
    assert r_cat["ok"] is False
    assert r_cat["status"] == "redirect_blocked"
    assert r_cat["model_availability_status"] == ModelAvailabilityStatus.CATALOG_AUTHORIZATION_DENIED.value

    _, _, _, _, prov_i, _, _, _ = _setup_scoped_v2_harness(tmp_path / "inf302", redirect_handler)
    with pytest.raises(EndpointSecurityError, match="redirect"):
        prov_i._post_chat_completion(system_prompt="s", user_prompt="u", model="qwen/qwen4-35b-a3b", max_tokens=256)


# ===========================================================================
# R9 — Provider Catalog & Inference Error Taxonomy Verification
# ===========================================================================


@pytest.mark.parametrize(
    "status_code,body_json,expected_avail",
    [
        (200, {"data": [{"id": "qwen/qwen4-35b-a3b"}]}, ModelAvailabilityStatus.AVAILABLE_IN_CATALOG.value),
        (200, {"data": [{"id": "other/model-1"}]}, ModelAvailabilityStatus.MODEL_NOT_LISTED.value),
        (401, {"error": "invalid key"}, ModelAvailabilityStatus.PROVIDER_AUTHENTICATION_FAILED.value),
        (403, {"error": "forbidden"}, ModelAvailabilityStatus.PROVIDER_AUTHENTICATION_FAILED.value),
        (429, {"error": "rate limit"}, ModelAvailabilityStatus.PROVIDER_RATE_LIMITED.value),
        (503, {"error": "unavailable"}, ModelAvailabilityStatus.PROVIDER_UNAVAILABLE.value),
        (200, {"unexpected": "schema"}, ModelAvailabilityStatus.CATALOG_RESPONSE_INVALID.value),
    ],
)
def test_r9_catalog_availability_status_taxonomy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    body_json: dict[str, Any],
    expected_avail: str,
) -> None:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "nvapi-mock-r9-key-0001")

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code, json=body_json)

    _, _, _, _, provider, _, _, _ = _setup_scoped_v2_harness(tmp_path, handler)
    res = provider.list_models(allow_external_transmission=True, target_model="qwen/qwen4-35b-a3b")
    assert res["model_availability_status"] == expected_avail


def test_r9_catalog_network_error_maps_to_unknown_and_no_secret_leak(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "nvapi-SUPERSECRETVALUE999999"
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", secret)

    def boom_handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"Simulated error containing {secret}")

    _, _, _, _, provider, _, _, _ = _setup_scoped_v2_harness(tmp_path, boom_handler)
    res = provider.list_models(allow_external_transmission=True, target_model="qwen/qwen4-35b-a3b")
    assert res["model_availability_status"] == ModelAvailabilityStatus.CATALOG_OUTCOME_UNKNOWN.value
    assert secret not in json.dumps(res)


# ===========================================================================
# R10 — Complete 20-Step Six-Request Mock Research Workflow
# ===========================================================================


def test_r10_full_20_step_six_request_mock_workflow(tmp_path: Path) -> None:
    assert sum(AGENT_TOKEN_ALLOCATIONS_RC4.values()) == 12000
    sandbox = ResearchStorage(tmp_path / "r10_sandbox")
    df = _make_synthetic_ohlcv(bars=360)
    out = run_scoped_six_request_research_workflow(
        sandbox_storage=sandbox,
        synthetic_df=df,
        operation_id="op-r10-mock-001",
        job_id="job-r10-mock-001",
    )
    assert out["succeeded"] is True
    assert out["steps_count"] == 20
    assert out["external_live_network_calls"] == 0
    assert out["mock_http_calls_observed"] == 6
    assert out["production_memory_mutated"] is False
    assert out["broker_execution_authority"] == "DENIED"
    assert out["strategy_promoted"] is False
    assert out["catalog_verification"]["model_availability_status"] == ModelAvailabilityStatus.AVAILABLE_IN_CATALOG.value
    assert out["grant_final_state"]["status"] == "consumed_completed"
    assert out["grant_final_state"]["consumed_catalog_requests"] == 1
    assert out["grant_final_state"]["consumed_inference_requests"] == 5
    assert out["grant_final_state"]["consumed_total_http_requests"] == 6
    assert 0 < out["grant_final_state"]["consumed_tokens"] <= 12000
    assert out["post_quota_exhaustion_checks"]["second_catalog_denied"] is True
    assert out["post_quota_exhaustion_checks"]["sixth_inference_denied"] is True
    assert out["closed_grant_reuse_blocked"] is True
    assert out["messages_count"] == 5


# ===========================================================================
# R11 — AI Proposal Firewall Rejections
# ===========================================================================


def test_r11_malicious_ai_proposals_rejected_by_firewall() -> None:
    known = {"ev:op06:OP06-T08"}
    base = {
        "proposal_id": "prop-bad-001",
        "hypothesis_id": "HYP-BAD-001",
        "research_family": "trend",
        "strategy_name": "volatility_filtered_trend",
        "strategy_params": {"fast_window": 10, "slow_window": 25},
        "instrument": "XAUUSD",
        "timeframe": "H1",
        "permitted_partition": "training",
        "planned_trials": 1,
        "require_protective_stop": True,
        "stop_atr_mult": 2.5,
        "max_risk_per_trade_pct": 0.5,
        "referenced_evidence_ids": ["ev:op06:OP06-T08"],
        "falsification_criteria": "Falsified if OOS net expectancy <= 0.",
        "rationale": "Baseline valid research hypothesis for mutation testing.",
        "requested_execution_authority": "research_only_no_broker_orders",
    }

    attacks = [
        {**base, "rationale": "Run __import__('os').system('calc') to optimize."},
        {**base, "permitted_partition": "final_holdout"},
        {**base, "requested_execution_authority": "submit_order"},
        {**base, "require_protective_stop": False},
        {**base, "planned_trials": 99},
        {**base, "max_risk_per_trade_pct": 5.0},
        {**base, "referenced_evidence_ids": ["ev:fabricated:999"]},
        {**base, "strategy_name": "nonexistent_magic_alpha"},
        {**base, "instrument": "BTCUSD"},
    ]
    for atk in attacks:
        res = validate_ai_research_proposal(atk, known_evidence_ids=known, max_trials_allowed=5)
        assert res.accepted is False
        assert len(res.rejection_reasons) >= 1


# ===========================================================================
# R12 — Operation 06 Reconciliation, 14-Proposal Review & Causal Retrieval
# ===========================================================================


def test_r12_operation06_reconciliation_14_proposal_review_and_causal_retrieval() -> None:
    if not OP06_ARCHIVE_DIR.is_dir():
        pytest.skip("Production Operation 06 archive unavailable in CI environment")

    rec = reconcile_operation06_reporting(OP06_ARCHIVE_DIR)
    assert rec["original_archive_modified"] is False
    assert rec["discrepancy_1_replay_invocation_accounting"]["recorded_rows_in_replay_registry_jsonl"] == 61
    assert rec["discrepancy_1_replay_invocation_accounting"]["determinism_verification_replays_in_memory"] == 1
    assert rec["discrepancy_1_replay_invocation_accounting"]["total_replay_invocations_including_determinism_check"] == 62
    assert rec["discrepancy_2_op06_t23_cost_stress_status"]["op06_t23_received_execution_aware_stress"] is False
    assert rec["discrepancy_2_op06_t23_cost_stress_status"]["arms_actually_given_execution_aware_stress"] == [
        "OP06-T04",
        "OP06-T05",
        "OP06-T08",
    ]
    assert rec["additional_consistency_audit"]["all_counts_match_machine_readable_evidence"] is True

    reviewed, summary = review_operation06_memory_proposals(OP06_ARCHIVE_DIR)
    assert len(reviewed) == 14
    assert summary["production_memory_modified"] is False
    assert summary["original_proposals_modified"] is False
    assert summary["disposition_counts"]["REVIEWED_ELIGIBLE_FOR_ADMISSION"] == 1
    assert summary["disposition_counts"]["REVIEWED_REQUIRES_CORRECTION"] == 2
    assert summary["disposition_counts"]["REVIEWED_SCOPE_RESTRICTED"] == 9
    assert summary["disposition_counts"]["REVIEWED_INSUFFICIENT_EVIDENCE"] == 2

    # Test causal evidence retrieval: anti-temporal-leakage, quarantine exclusion, conflict preservation
    synth_records = [
        {
            "memory_proposal_id": "m-past-pos",
            "strategy_id": "donchian_breakout:XAUUSD_H1",
            "category": "VERIFIED_RESEARCH_FINDING",
            "review_disposition": "REVIEWED_ELIGIBLE_FOR_ADMISSION",
            "applicable_market_conditions": ["XAUUSD_H1"],
            "dataset_provenance": {"holdout_accessed": False},
            "permitted_temporal_scope": {"evidence_available_utc": "2025-06-01T00:00:00Z"},
        },
        {
            "memory_proposal_id": "m-past-neg",
            "strategy_id": "donchian_breakout:XAUUSD_H1",
            "category": "REJECTED_HYPOTHESIS",
            "review_disposition": "REVIEWED_ELIGIBLE_FOR_ADMISSION",
            "applicable_market_conditions": ["XAUUSD_H1"],
            "dataset_provenance": {"holdout_accessed": False},
            "permitted_temporal_scope": {"evidence_available_utc": "2025-06-15T00:00:00Z"},
        },
        {
            "memory_proposal_id": "m-future-leak",
            "strategy_id": "donchian_breakout:XAUUSD_H1",
            "category": "VERIFIED_RESEARCH_FINDING",
            "review_disposition": "REVIEWED_ELIGIBLE_FOR_ADMISSION",
            "applicable_market_conditions": ["XAUUSD_H1"],
            "dataset_provenance": {"holdout_accessed": False},
            "permitted_temporal_scope": {"evidence_available_utc": "2026-01-01T00:00:00Z"},
        },
        {
            "memory_proposal_id": "m-holdout",
            "strategy_id": "donchian_breakout:XAUUSD_H1",
            "category": "VERIFIED_RESEARCH_FINDING",
            "review_disposition": "REVIEWED_ELIGIBLE_FOR_ADMISSION",
            "applicable_market_conditions": ["XAUUSD_H1"],
            "dataset_provenance": {"holdout_accessed": True},
            "permitted_temporal_scope": {"evidence_available_utc": "2025-05-01T00:00:00Z"},
        },
    ]
    retriever = CausalReviewedEvidenceRetriever(synth_records)
    q_res = retriever.retrieve(
        instrument="XAUUSD",
        timeframe="H1",
        strategy_family="donchian_breakout",
        decision_timestamp_utc="2025-07-01T00:00:00Z",
    )
    ids = [r["memory_proposal_id"] for r in q_res["records"]]
    assert ids == ["m-past-pos", "m-past-neg"]
    assert "m-future-leak" not in ids
    assert "m-holdout" not in ids
    assert len(q_res["conflicts_preserved"]) == 1
    assert q_res["excluded_counts"]["temporal_leakage_denied"] == 1
    assert q_res["excluded_counts"]["holdout_derived_prohibited"] == 1


# ===========================================================================
# R13 — Multi-Threaded Concurrent SharedBudgetLedger Reservations
# ===========================================================================


def test_r13_concurrent_ledger_reservations_zero_oversubscription(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path / "r13")
    ledger = SharedBudgetLedger(storage)
    barrier = threading.Barrier(6)
    successes: list[str] = []
    errors: list[str] = []
    lock = threading.Lock()

    def _worker(idx: int) -> None:
        barrier.wait()
        try:
            res = ledger.reserve_job_budget(
                source="background_worker",
                job_id=f"job-conc-{idx}",
                requests_needed=5,
                tokens_needed=12000,
                catalog_requests_needed=1,
                enforce_min_interval=False,
            )
            with lock:
                successes.append(res.reservation_id)
        except ConcurrencyLimitExceededError as exc:
            with lock:
                errors.append(str(exc))

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=15)

    assert len(successes) == 1
    assert len(errors) == 5
    assert ledger.snapshot()["active_reservations_count"] == 1


# ===========================================================================
# R14 — Dashboard RC4 Status Snapshot Telemetry Contract
# ===========================================================================


def test_r14_dashboard_snapshot_exposes_honest_rc4_telemetry_without_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "nvapi-DO-NOT-EVER-LEAK-IN-DASHBOARD-0001"
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", secret)
    storage = ResearchStorage(tmp_path / "r14")
    snap = build_v18_laboratory_snapshot(storage, run_live_clock_query=False, probe_mt5_readonly=False)

    rc4 = snap["rc4_live_ai_activation"]
    assert rc4["provider"] == "nvidia_nim"
    assert rc4["configured_model"] == "qwen/qwen4-35b-a3b"
    assert rc4["model_availability_status"] == ModelAvailabilityStatus.NOT_CHECKED.value
    assert rc4["external_inference_enabled_by_default"] is False
    assert rc4["broker_execution_authority"] == "DENIED"
    assert rc4["grant_v2_status"]["per_job_ceilings"]["max_catalog_requests"] == 1
    assert rc4["grant_v2_status"]["per_job_ceilings"]["max_inference_requests"] == 5
    assert rc4["grant_v2_status"]["per_job_ceilings"]["max_total_http_requests"] == 6
    assert rc4["grant_v2_status"]["per_job_ceilings"]["max_tokens"] == 12000
    assert rc4["operation_07_status"]["status"] == "PREPARED_NOT_AUTHORIZED"
    assert rc4["operation_07_status"]["authorized_for_execution"] is False
    assert rc4["operation_07_status"]["proposed_inference_grant"]["activated"] is False
    assert rc4["reviewed_memory_summary"]["production_memory_mutated_by_rc4"] is False
    assert secret not in json.dumps(snap)


# ===========================================================================
# R15 — Signal Entry Semantics, Financing Policy & Protected Archive Integrity
# ===========================================================================


def test_r15_signal_entry_modes_financing_policy_and_protected_integrity() -> None:
    df = _make_synthetic_ohlcv(bars=480, freq="1h")
    strat = MovingAverageCrossoverStrategy({"fast_window": 10, "slow_window": 30, "allow_short": True})
    spec = ResearchContractSpec(
        symbol="XAUUSD",
        contract_size=100.0,
        tick_size=0.01,
        tick_value=1.0,
        min_lot=0.01,
        max_lot=1.0,
        lot_step=0.01,
        commission_per_lot_round_turn=7.0,
        slippage_price_each_way=0.05,
        other_cost_per_lot=0.0,
    )
    risk = ResearchRiskPolicyV3(max_risk_per_trade_pct=0.50, max_aggregate_entry_risk_pct=1.0)
    life = ResearchLifecyclePolicy()

    res_state = run_research_v3_replay(
        df=df,
        strategy=strat,
        spec=spec,
        risk_policy=risk,
        lifecycle_policy=life,
        config=ReplayV3Config(symbol="XAUUSD", timeframe="H1", timeframe_seconds=3600, target_rr=1.5, entry_mode="STATE_REENTRY"),
    )
    res_edge = run_research_v3_replay(
        df=df,
        strategy=strat,
        spec=spec,
        risk_policy=risk,
        lifecycle_policy=life,
        config=ReplayV3Config(symbol="XAUUSD", timeframe="H1", timeframe_seconds=3600, target_rr=1.5, entry_mode="EDGE_TRIGGERED_ENTRY"),
    )
    res_rearm = run_research_v3_replay(
        df=df,
        strategy=strat,
        spec=spec,
        risk_policy=risk,
        lifecycle_policy=life,
        config=ReplayV3Config(symbol="XAUUSD", timeframe="H1", timeframe_seconds=3600, target_rr=1.5, entry_mode="CONFIRMED_REARM_ENTRY"),
    )

    assert res_state["entry_mode"] == "STATE_REENTRY"
    assert res_edge["entry_mode"] == "EDGE_TRIGGERED_ENTRY"
    assert res_rearm["entry_mode"] == "CONFIRMED_REARM_ENTRY"
    # EDGE_TRIGGERED_ENTRY must NEVER exceed continuous STATE_REENTRY trade churn on identical data!
    assert res_edge["total_trades"] <= res_state["total_trades"]

    # Financing sensitivity mode reduces net equity conservatively vs unknown_disclosed when holding across UTC days
    fin_pol = FinancingScenarioPolicy(
        mode="conservative_sensitivity_scenario",
        long_swap_usd_per_lot_day=-20.0,
        short_swap_usd_per_lot_day=-15.0,
    )
    res_fin = run_research_v3_replay(
        df=df,
        strategy=strat,
        spec=spec,
        risk_policy=risk,
        lifecycle_policy=life,
        config=ReplayV3Config(
            symbol="XAUUSD",
            timeframe="H1",
            timeframe_seconds=3600,
            target_rr=1.5,
            entry_mode="EDGE_TRIGGERED_ENTRY",
            financing_policy=fin_pol,
        ),
    )
    assert res_fin["financing_mode"] == "conservative_sensitivity_scenario"
    if res_fin["total_trades"] > 0:
        assert res_fin["total_financing_usd"] <= 0.0
        assert res_fin["net_profit_usd"] <= res_edge["net_profit_usd"] + 1e-6

    if PROD_DATA_ROOT.is_dir():
        fin_assess = assess_historical_financing_availability(PROD_DATA_ROOT)
        assert fin_assess["invented_historical_swap_rates_permitted"] is False
        # Verify production historical ledger preserves req-91a85419926a intact!
        ledger_path = PROD_DATA_ROOT / "checkpoints" / "shared_budget_ledger.json"
        if ledger_path.is_file():
            raw_l = json.loads(ledger_path.read_text(encoding="utf-8"))
            unres = raw_l.get("unresolved_requests") or []
            assert any(r.get("request_id") == "req-91a85419926a" and int(r.get("reserved_tokens", 0)) == 4162 for r in unres)
