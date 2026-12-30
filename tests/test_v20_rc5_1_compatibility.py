"""CONFLUENCE AI V2.0.0-rc5.1 — Deterministic JSON Response Normalization, Archived Op07A Replay & Projection Tests."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from agents.minimal_inference import (
    SYSTEM,
    USER,
    minimal_body,
    validate_minimal,
    validate_minimal_detailed,
    verify_minimal,
)
from agents.providers.bounded_transport import MINIMAL, estimate_input
from agents.providers.nvidia_nim import _extract_json_object
from agents.response_normalizer import normalize_json_response
from engine.execution.status_snapshot import build_v18_laboratory_snapshot
from engine.storage import ResearchStorage
from test_v20_rc4_live_ai_activation import _setup_scoped_v2_harness

ARCHIVED_OP07A_FENCED = '```json\n{\n  "status": "READY",\n  "value": 7\n}\n```'


def test_rc5_1_accepts_raw_json_and_single_complete_json_fence() -> None:
    raw_res = normalize_json_response('  {"status":"READY","value":7}  ')
    assert raw_res.ok is True
    assert raw_res.classification == "RAW_JSON_ACCEPTED"
    assert raw_res.parsed == {"status": "READY", "value": 7}

    fenced_res = normalize_json_response(ARCHIVED_OP07A_FENCED)
    assert fenced_res.ok is True
    assert fenced_res.classification == "SINGLE_JSON_FENCE_NORMALIZED"
    assert fenced_res.parsed == {"status": "READY", "value": 7}

    plain_fence = normalize_json_response('```\n{"status":"READY","value":7}\n```')
    assert plain_fence.ok is True
    assert plain_fence.classification == "SINGLE_JSON_FENCE_NORMALIZED"

    upper_fence = normalize_json_response('```JSON\n{"status":"READY","value":7}\n```')
    assert upper_fence.ok is True
    assert upper_fence.classification == "SINGLE_JSON_FENCE_NORMALIZED"


def test_rc5_1_archived_op07a_offline_replay_validates_strictly() -> None:
    detailed = validate_minimal_detailed(ARCHIVED_OP07A_FENCED)
    assert detailed["valid"] is True
    assert detailed["classification"] == "SINGLE_JSON_FENCE_NORMALIZED"
    assert detailed["parsed"] == {"status": "READY", "value": 7}
    assert validate_minimal(ARCHIVED_OP07A_FENCED) == {"status": "READY", "value": 7}


@pytest.mark.parametrize(
    "bad_text",
    [
        # Leading / trailing explanatory prose (NEVER brace-hunt!)
        'Here is the JSON:\n{"status":"READY","value":7}',
        '{"status":"READY","value":7}\nDone!',
        'Sure!\n```json\n{"status":"READY","value":7}\n```',
        '```json\n{"status":"READY","value":7}\n```\nHope this helps.',
        # Incomplete / nested / multiple fences
        '```json\n{"status":"READY","value":7}',
        '```python\n{"status":"READY","value":7}\n```',
        '```json\n```json\n{"status":"READY","value":7}\n```\n```',
        '```json\n{"status":"READY","value":7}\n```\n```json\n{"status":"READY","value":7}\n```',
        # Multiple objects, top-level arrays, scalars
        '{"status":"READY","value":7}{"status":"READY","value":7}',
        '[{"status":"READY","value":7}]',
        '"READY"',
        "",
        # Duplicate keys & non-finite numeric constants
        '{"status":"READY","value":7,"value":7}',
        '{"status":"READY","value":NaN}',
        '{"status":"READY","value":Infinity}',
        '{"status":"READY","value":-Infinity}',
        # Schema/type violations (boolean masquerading as int, float, numeric string, extra key)
        '{"status":"READY","value":true}',
        '{"status":"READY","value":7.0}',
        '{"status":"READY","value":"7"}',
        '{"status":"READY","value":7,"extra":1}',
        '{"status":"FAILED","value":7}',
        # Think tags prohibited in strict mode
        '<think>hidden</think>{"status":"READY","value":7}',
    ],
)
def test_rc5_1_rejects_malformed_prose_duplicate_and_unsafe_responses(bad_text: str) -> None:
    with pytest.raises(ValueError):
        validate_minimal(bad_text)


def test_rc5_1_rejects_oversized_and_excessively_nested_json() -> None:
    deep = "{" * 40 + '"a":1' + "}" * 40
    res_deep = normalize_json_response(deep, max_depth=32)
    assert res_deep.ok is False

    big = '{"a":"' + ("x" * 10000) + '"}'
    res_big = normalize_json_response(big, max_bytes=8192)
    assert res_big.ok is False
    assert res_big.classification == "UNSUPPORTED_RESPONSE_FORMAT"


def test_rc5_1_research_agent_extractor_forbids_arbitrary_prose_extraction() -> None:
    # Must accept raw JSON and single complete JSON fence
    assert _extract_json_object('{"hypothesis_id":"H1"}') == {"hypothesis_id": "H1"}
    assert _extract_json_object('```json\n{"hypothesis_id":"H1"}\n```') == {"hypothesis_id": "H1"}
    # Must strictly reject surrounding prose (previous brace-hunting defect removed!)
    with pytest.raises(ValueError):
        _extract_json_object('Sure, here is your JSON: {"hypothesis_id":"H1"}')
    with pytest.raises(ValueError):
        _extract_json_object('{"hypothesis_id":"H1","hypothesis_id":"H2"}')


def test_rc5_1_verify_minimal_integration_with_fenced_and_raw_mock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NVIDIA_NIM_API_KEY", "offline-rc5-1-mock-key")
    assert estimate_input(SYSTEM, USER) + MINIMAL.output <= 512
    assert "Markdown code fences" in SYSTEM

    for idx, (reply_text, expected_cls) in enumerate(
        [
            ('{"status":"READY","value":7}', "RAW_JSON_ACCEPTED"),
            (ARCHIVED_OP07A_FENCED, "SINGLE_JSON_FENCE_NORMALIZED"),
        ]
    ):
        def _handler(req: httpx.Request, payload_text: str = reply_text) -> httpx.Response:
            assert json.loads(req.content) == minimal_body()
            return httpx.Response(
                200,
                json={
                    "model": "qwen/qwen4-35b-a3b",
                    "usage": {"prompt_tokens": 55, "completion_tokens": 22, "total_tokens": 77},
                    "choices": [{"finish_reason": "stop", "message": {"content": payload_text}}],
                },
            )

        _, gs, ledger, _, provider, grant, *_ = _setup_scoped_v2_harness(
            tmp_path / f"case_{idx}",
            _handler,
            max_tokens=512,
            max_inference=1,
            max_total_http=2,
            ttl_seconds=180,
        )
        provider.config.request_profile = MINIMAL
        out = verify_minimal(provider)
        assert out["response"] == {"status": "READY", "value": 7}
        assert out["normalization_classification"] == expected_cls
        assert gs.get_grant(grant.grant_id).status == "consumed_completed"
        assert ledger.snapshot()["accounting"]["confirmed_tokens"] == 77


def test_rc5_1_dashboard_snapshot_projects_operation07a_and_genesis_honestly(tmp_path: Path) -> None:
    storage = ResearchStorage(tmp_path)
    snap = build_v18_laboratory_snapshot(storage, run_live_clock_query=False, probe_mt5_readonly=False)
    assert snap["version"] == "2.0.0-rc5.3"
    rc4 = snap["rc4_live_ai_activation"]
    assert rc4["operation_07a_status"]["present"] is False
    assert rc4["operation_07a_status"]["status"] == "NOT_STARTED"
    assert rc4["operation_genesis_status"]["present"] is False
    assert rc4["operation_genesis_status"]["overall_status"] == "NOT_STARTED"
