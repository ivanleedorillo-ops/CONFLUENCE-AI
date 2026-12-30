"""Review sealed Operation 07 proposals in isolation. No production memory writes."""

from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from agents.evidence_memory_v3 import ResearchEvidenceRecordV3
from agents.evidence_review_rc4 import ReviewedMemoryProposalRc4
from engine.research.lineage import fingerprint


def review_operation07(directory: Path):
    proof = json.loads(
        (directory / "operation07_deliverables_verification.json").read_bytes()
    )["documents"]

    def sealed(name):
        file = directory / ("operation07_" + name)
        raw = file.read_bytes()
        if sha256(raw).hexdigest() != proof[file.name]:
            raise ValueError("Operation evidence drift")
        return raw

    def load(key):
        return json.loads(sealed(key + ".json"))

    manifest = load("frozen_campaign_manifest")
    manifest_sha = sha256(sealed("frozen_campaign_manifest.json")).hexdigest()
    trials = {t["trial_id"]: t for t in manifest["primary_trials"]}
    qualification = load("statistical_qualification")["per_trial"]
    benchmark = load("benchmark_comparison")["results"]
    leaderboard = {row["trial_id"]: row for row in load("trial_results")["leaderboard"]}
    invocations = {
        r["invocation_id"]: r
        for r in map(
            json.loads, sealed("replay_invocation_registry.jsonl").splitlines()
        )
    }
    usage = load("nvidia_usage_reconciliation")
    catalog = load("catalog_verification")
    closure = load("grant_closure_report")
    records = []
    seen = set()
    for line in sealed("research_memory_proposals.jsonl").splitlines():
        rec = ResearchEvidenceRecordV3.model_validate_json(line)
        provenance = rec.dataset_provenance
        trial_id = provenance["trial_id"]
        if (
            trial_id in seen
            or provenance["manifest_sha256"] != manifest_sha
            or provenance["holdout_accessed"] is not False
        ):
            raise ValueError("Invalid proposal provenance")
        seen.add(trial_id)
        if (
            rec.quarantined
            or rec.admission_status != "PROPOSED_PENDING_REVIEW"
            or rec.operation_id != "OPERATION_07_LIVE_AI_TARGETED_RESEARCH"
        ):
            raise ValueError("Ineligible proposal")
        stamp = datetime.fromisoformat(
            rec.permitted_temporal_scope["evidence_available_utc"]
        )
        created = datetime.fromisoformat(rec.created_at_utc)
        if not stamp.tzinfo or not created.tzinfo:
            raise ValueError("Invalid evidence time")
        if rec.category == "OPERATIONAL_LESSON":
            refs = [
                catalog["request_id"],
                usage["unresolved"][0]["request_id"],
                sha256(sealed("nvidia_usage_reconciliation.json")).hexdigest(),
            ]
            metrics = dict(
                catalog_http=catalog["http_status"],
                unknown_tokens=usage["usage"]["unresolved_tokens"],
                received_messages=0,
            )
            if (
                closure["grant"]["status"] != "revoked"
                or trial_id in leaderboard
                or usage["success"]
            ):
                raise ValueError("Unverified operational claim")
            notes = "Catalog listing verified. Timeout after dispatch left unresolved usage. No inference or market finding established."
            disposition = "REVIEWED_ELIGIBLE_FOR_ADMISSION"
            config_hash = sha256(sealed("t12_frozen_configuration.json")).hexdigest()
            coverage = None
        else:
            trial = trials[trial_id]
            config_hash = trial["config_sha256"]
            if (
                config_hash != fingerprint(trial["config"])
                or provenance["configuration_sha256"] != config_hash
                or provenance["source_sha256"] != trial["config"]["data"]["sha256"]
            ):
                raise ValueError("Invalid configuration binding")
            refs = []
            coverage = {}
            for partition in ("training", "validation"):
                key = trial_id + ":" + partition
                invocation = invocations[key]
                if (
                    invocation["holdout_rows_accessed"]
                    or invocation["config_sha256"] != config_hash
                ):
                    raise ValueError("Invalid replay scope")
                raw = (
                    directory / f"operation07_evidence_{trial_id}_{partition}.json"
                ).read_bytes()
                evidence = json.loads(raw)
                if (
                    evidence["result_digest"] != invocation["result_hash"]
                    or evidence["partition"] != partition
                ):
                    raise ValueError("Invalid result digest")
                refs.append(key + ":" + sha256(raw).hexdigest())
                coverage[partition] = benchmark[trial_id][partition]["coverage_pct"]
            val = benchmark[trial_id]["validation"]
            row = leaderboard[trial_id]
            metrics = dict(
                total_trades=row["validation_trades"],
                net_profit_usd=row["validation_net_usd"],
                expectancy_usd=row["validation_expectancy_usd"],
                max_drawdown_pct=row["validation_dd_pct"],
                coverage_pct=val["coverage_pct"],
                excess_vs_scaled_long=val["excess_vs_scaled_long"],
                exposure_pct=val["exposure_pct"],
            )
            result = qualification[trial_id]
            if result["disposition"] != row["classification"] or row[
                "classification"
            ] not in {"REJECTED", "INCONCLUSIVE"}:
                raise ValueError("Inconsistent qualification")
            disposition = (
                "REVIEWED_SCOPE_RESTRICTED"
                if row["classification"] == "REJECTED"
                else "REVIEWED_INSUFFICIENT_EVIDENCE"
            )
            notes = f"{trial_id} {trial['instrument']} {trial['timeframe']} {trial['entry_mode']}. Previously exposed development. Failed gates: {', '.join(result['failed'])}. Descriptive only."
        if rec.evidence_references != refs or rec.verified_metrics != metrics:
            raise ValueError("Unverified proposal metrics or references: " + trial_id)
        if any(
            token in line.lower()
            for token in (b"nvapi-", b"bearer ", b"password", b"private_key")
        ):
            raise ValueError("Sensitive evidence")
        review = ReviewedMemoryProposalRc4(
            review_id="rev-" + rec.memory_proposal_id,
            original_proposal_id=rec.memory_proposal_id,
            original_proposal_sha256=sha256(line).hexdigest(),
            operation_id=rec.operation_id,
            hypothesis_id=rec.hypothesis_id,
            strategy_id=rec.strategy_id,
            original_category=rec.category,
            review_disposition=disposition,
            evidence_references_verified=True,
            metrics_match_source_evidence=True,
            exposure_disclosed=True,
            temporal_scope_valid=True,
            no_unsupported_causal_claims=True,
            no_secrets_or_holdout_leak=True,
            review_notes=[notes],
            eligible_for_future_operator_admission=disposition
            == "REVIEWED_ELIGIBLE_FOR_ADMISSION",
        )
        record = {
            **rec.model_dump(),
            **review.model_dump(),
            "configuration_sha256": config_hash,
            "coverage": coverage,
        }
        record["effective_available_utc"] = max(stamp, created).isoformat()
        records.append(record)
    if seen != set(trials):
        raise ValueError("Incomplete review")
    return records
