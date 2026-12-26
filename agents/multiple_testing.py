"""CONFLUENCE AI V1.6 Multiple-Testing, Trial Registry & Overfitting Diagnostics (Phase M).

Storage: `E:\\CONFLUENCE-DATA\\research_memory\\trial_registry.jsonl` (relative to configured data_root).

NON-NEGOTIABLE STATISTICAL INTEGRITY INVARIANTS:
  - Separately tracks all 7 trial categories so infrastructure failures without strategy evaluation
    NEVER inflate statistical trial counts (`actual_strategy_evaluations`).
  - Deflated Sharpe Ratio (Bailey & Lopez de Prado, 2014) accounts for sample length, skewness,
    kurtosis, and evaluated trial count, discloses trial-dependence assumptions, NEVER fabricates
    effective independent trial counts, and returns `unavailable` / `insufficient_evidence` when
    statistical assumptions fail.
  - Holm-Bonferroni adjusted tests define the explicit null hypothesis (H0: mean return <= 0),
    apply Newey-West HAC autocorrelation adjustment for serial dependence, and return `unavailable`
    when sample size is insufficient.
  - Never touches protected holdout partitions during parameter-neighborhood or multiple-testing analysis.
"""

from __future__ import annotations

import json
import math
import os
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

import numpy as np
from pydantic import BaseModel, Field

from engine.storage import ResearchStorage

TrialEventType = Literal[
    "proposed_candidate",
    "attempted_experiment",
    "actual_strategy_evaluation",
    "repeated_regression_check",
    "validation_query",
    "failed_infrastructure_attempt",
]

_EULER_MASCHERONI = 0.5772156649015329


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _norm_ppf(p: float) -> float:
    """Acklam's rational approximation for standard normal inverse CDF (no external SciPy dependency)."""
    if not (0.0 < p < 1.0):
        raise ValueError(f"Probability p must lie in (0, 1), got {p}.")
    a = [
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    ]
    b = [
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    ]
    c = [
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    ]
    d = [
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    ]
    plow = 0.02425
    phigh = 1.0 - plow
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return (
            (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q
            / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
        )
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
        (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
    )


def compute_deflated_sharpe_ratio(
    returns: list[float] | np.ndarray,
    *,
    num_evaluated_trials: int,
    cross_trial_sharpe_std: float | None = None,
    min_observations: int = 60,
) -> dict[str, Any]:
    """Compute Bailey & Lopez de Prado (2014) Deflated Sharpe Ratio with strict assumption gating.

    Returns `status='insufficient_evidence'` / `'unavailable'` whenever statistical inputs fail.
    NEVER fabricates an effective independent trial count (`N_eff`).
    """
    arr = np.asarray(returns, dtype=np.float64)
    arr = arr[np.isfinite(arr)]
    n = int(len(arr))
    if n < min_observations:
        return {
            "status": "insufficient_evidence",
            "dsr_probability": None,
            "reason": f"Sample length ({n}) < minimum required observations ({min_observations}).",
            "sample_length": n,
            "num_evaluated_trials": int(num_evaluated_trials),
        }
    if int(num_evaluated_trials) < 1:
        return {
            "status": "unavailable",
            "dsr_probability": None,
            "reason": "num_evaluated_trials must be >= 1.",
            "sample_length": n,
            "num_evaluated_trials": int(num_evaluated_trials),
        }

    mean_r = float(np.mean(arr))
    std_r = float(np.std(arr, ddof=1))
    if not math.isfinite(std_r) or std_r <= 1e-12:
        return {
            "status": "unavailable",
            "dsr_probability": None,
            "reason": "Zero or non-finite return standard deviation.",
            "sample_length": n,
            "num_evaluated_trials": int(num_evaluated_trials),
        }

    sr_non_ann = mean_r / std_r
    z = (arr - mean_r) / std_r
    skew = float(np.mean(z**3))
    kurt = float(np.mean(z**4))  # Regular Pearson kurtosis (normal = 3.0)

    # Expected maximum Sharpe ratio benchmark SR0 under M evaluated trials
    m_trials = int(num_evaluated_trials)
    if m_trials == 1:
        sr0 = 0.0
        dependence_note = "Single evaluated trial (N=1); benchmark SR0 = 0.0 (no multiple-testing inflation)."
    else:
        if cross_trial_sharpe_std is None or not math.isfinite(cross_trial_sharpe_std) or cross_trial_sharpe_std <= 0:
            return {
                "status": "unavailable",
                "dsr_probability": None,
                "reason": (
                    "Multiple trials (N > 1) require observed cross-trial non-annualized Sharpe standard deviation; "
                    "refusing to fabricate cross-trial dispersion or effective independent trial counts."
                ),
                "sample_length": n,
                "num_evaluated_trials": m_trials,
                "observed_non_annualized_sharpe": round(sr_non_ann, 6),
                "skewness": round(skew, 4),
                "kurtosis": round(kurt, 4),
            }
        # Extreme-value expectation assuming independent trials (conservative upper bound when trials correlate)
        sr0 = float(cross_trial_sharpe_std) * (
            (1.0 - _EULER_MASCHERONI) * _norm_ppf(1.0 - 1.0 / m_trials)
            + _EULER_MASCHERONI * _norm_ppf(1.0 - 1.0 / (m_trials * math.e))
        )
        dependence_note = (
            f"Uses raw evaluated trial count N={m_trials} under an independent-trial upper-bound assumption; "
            "correlated parameter trials have lower effective count, which is NOT fabricated."
        )

    denom_inner = 1.0 - skew * sr_non_ann + ((kurt - 1.0) / 4.0) * (sr_non_ann**2)
    if not math.isfinite(denom_inner) or denom_inner <= 1e-12:
        return {
            "status": "unavailable",
            "dsr_probability": None,
            "reason": "Non-positive Lo (2002) non-normal Sharpe variance denominator.",
            "sample_length": n,
            "num_evaluated_trials": m_trials,
            "skewness": round(skew, 4),
            "kurtosis": round(kurt, 4),
        }

    z_stat = ((sr_non_ann - sr0) * math.sqrt(n - 1)) / math.sqrt(denom_inner)
    dsr_prob = _norm_cdf(z_stat)
    return {
        "status": "available",
        "dsr_probability": round(dsr_prob, 6),
        "z_statistic": round(z_stat, 4),
        "observed_non_annualized_sharpe": round(sr_non_ann, 6),
        "benchmark_sr0": round(sr0, 6),
        "sample_length": n,
        "num_evaluated_trials": m_trials,
        "skewness": round(skew, 4),
        "kurtosis": round(kurt, 4),
        "trial_dependence_disclosure": dependence_note,
    }


def _newey_west_se(arr: np.ndarray, max_lag: int | None = None) -> float:
    """Newey-West HAC standard error of the sample mean (addresses serial dependence in returns)."""
    n = len(arr)
    mean_r = float(np.mean(arr))
    u = arr - mean_r
    lag = max_lag if max_lag is not None else max(1, int(math.floor(4.0 * ((n / 100.0) ** (2.0 / 9.0)))))
    lag = min(lag, max(1, n - 2))
    gamma0 = float(np.dot(u, u) / n)
    var_lrv = gamma0
    for k in range(1, lag + 1):
        w = 1.0 - (k / (lag + 1.0))
        cov_k = float(np.dot(u[k:], u[:-k]) / n)
        var_lrv += 2.0 * w * cov_k
    if var_lrv <= 0.0:
        var_lrv = max(gamma0, 0.0)
    return math.sqrt(var_lrv / n) if var_lrv > 0.0 else 0.0


def compute_holm_adjusted_tests(
    candidate_return_series: dict[str, list[float]],
    *,
    alpha: float = 0.05,
    min_observations: int = 30,
) -> dict[str, Any]:
    """Holm-Bonferroni step-down multiple-testing adjustment using Newey-West HAC one-sided t/z tests.

    Null hypothesis H0: expected per-period/per-trade return <= 0 (alternative H1: > 0).
    """
    raw_rows: list[dict[str, Any]] = []
    unavailable_rows: list[dict[str, Any]] = []

    for cid, series in sorted(candidate_return_series.items()):
        arr = np.asarray(series, dtype=np.float64)
        arr = arr[np.isfinite(arr)]
        n = int(len(arr))
        if n < min_observations:
            unavailable_rows.append(
                {
                    "candidate_id": cid,
                    "status": "insufficient_evidence",
                    "sample_size": n,
                    "raw_p_value": None,
                    "holm_adjusted_p_value": None,
                    "reject_null": False,
                    "reason": f"Sample size ({n}) < minimum ({min_observations}).",
                }
            )
            continue
        se_hac = _newey_west_se(arr)
        if not math.isfinite(se_hac) or se_hac <= 1e-12:
            unavailable_rows.append(
                {
                    "candidate_id": cid,
                    "status": "unavailable",
                    "sample_size": n,
                    "raw_p_value": None,
                    "holm_adjusted_p_value": None,
                    "reject_null": False,
                    "reason": "Zero or non-finite Newey-West HAC standard error.",
                }
            )
            continue
        mean_r = float(np.mean(arr))
        z_hac = mean_r / se_hac
        # One-sided upper-tail p-value for H0: mean <= 0
        p_raw = max(0.0, min(1.0, 1.0 - _norm_cdf(z_hac)))
        raw_rows.append(
            {
                "candidate_id": cid,
                "status": "available",
                "sample_size": n,
                "mean_return": round(mean_r, 6),
                "hac_z_stat": round(z_hac, 4),
                "raw_p_value": round(p_raw, 6),
            }
        )

    m = len(raw_rows)
    if m == 0:
        return {
            "status": "unavailable",
            "null_hypothesis": "H0: expected return <= 0 (one-sided Newey-West HAC test)",
            "alpha": alpha,
            "tested_candidates": 0,
            "results": unavailable_rows,
            "serial_dependence_method": "Newey-West Bartlett-kernel HAC standard errors",
        }

    # Sort ascending by raw_p_value and apply Holm step-down monotonic adjustment
    raw_rows.sort(key=lambda r: (r["raw_p_value"], r["candidate_id"]))
    running_max = 0.0
    for idx, row in enumerate(raw_rows):
        adj = min(1.0, row["raw_p_value"] * (m - idx))
        running_max = max(running_max, adj)
        row["holm_adjusted_p_value"] = round(running_max, 6)
        row["reject_null"] = bool(running_max < alpha)

    return {
        "status": "available",
        "null_hypothesis": "H0: expected return <= 0 (one-sided Newey-West HAC test)",
        "alpha": alpha,
        "tested_candidates": m,
        "rejected_count": sum(1 for r in raw_rows if r["reject_null"]),
        "results": raw_rows + unavailable_rows,
        "serial_dependence_method": "Newey-West Bartlett-kernel HAC standard errors (asymptotic normal approximation).",
    }


def compute_walk_forward_degradation(walk_forward: dict[str, Any] | None) -> dict[str, Any]:
    """Compute walk-forward OOS-to-IS degradation ratio with explicit zero/negative-denominator handling."""
    if not isinstance(walk_forward, dict) or not walk_forward.get("folds"):
        return {"status": "unavailable", "degradation_ratio": None, "reason": "No walk-forward folds supplied."}
    folds = walk_forward["folds"]
    is_vals = [float(f["in_sample_net_profit"]) for f in folds if "in_sample_net_profit" in f]
    oos_vals = [float(f["out_of_sample_net_profit"]) for f in folds if "out_of_sample_net_profit" in f]
    if not is_vals or not oos_vals:
        return {"status": "unavailable", "degradation_ratio": None, "reason": "Missing fold IS/OOS net profits."}
    mean_is = sum(is_vals) / len(is_vals)
    mean_oos = sum(oos_vals) / len(oos_vals)
    if mean_is <= 1e-9:
        return {
            "status": "unavailable_non_positive_is_mean",
            "degradation_ratio": None,
            "mean_is_net_profit": round(mean_is, 4),
            "mean_oos_net_profit": round(mean_oos, 4),
            "reason": "Mean in-sample net profit <= 0; OOS/IS degradation ratio is mathematically undefined.",
        }
    return {
        "status": "available",
        "degradation_ratio": round(mean_oos / mean_is, 4),
        "mean_is_net_profit": round(mean_is, 4),
        "mean_oos_net_profit": round(mean_oos, 4),
        "positive_oos_folds": int(walk_forward.get("positive_oos_folds", 0)),
        "n_folds": len(folds),
    }


def evaluate_parameter_neighborhood_stability(
    neighbor_net_profits: dict[str, float],
    *,
    baseline_key: str,
) -> dict[str, Any]:
    """Assess whether positive performance persists across nearby parameter perturbations (anti-knife-edge check)."""
    if not neighbor_net_profits or baseline_key not in neighbor_net_profits:
        return {"status": "unavailable", "reason": "Baseline or neighbor evaluations missing."}
    vals = list(neighbor_net_profits.values())
    pos_frac = sum(1 for v in vals if v > 0.0) / len(vals)
    base_val = float(neighbor_net_profits[baseline_key])
    med_val = float(np.median(vals))
    return {
        "status": "available",
        "evaluated_neighbors": len(vals),
        "baseline_net_profit": round(base_val, 4),
        "neighborhood_median_net_profit": round(med_val, 4),
        "neighborhood_min_net_profit": round(min(vals), 4),
        "neighborhood_max_net_profit": round(max(vals), 4),
        "positive_neighbor_fraction": round(pos_frac, 4),
        "knife_edge_warning": bool(base_val > 0 and pos_frac < 0.50),
    }


class TrialRegistryEvent(BaseModel):
    schema_version: int = 1
    trial_event_id: str = Field(default_factory=lambda: f"trl-{uuid.uuid4().hex[:12]}")
    event_type: TrialEventType
    symbol: str
    timeframe: str
    evaluation_protocol: str
    exclusive_cutoff_utc: str | None = None
    strategy_spec_id: str | None = None
    canonical_experiment_fingerprint: str | None = None
    experiment_id: str | None = None
    dataset_sha256: str | None = None
    touches_validation: bool = False
    touches_protected_holdout: bool = False
    notes: str | None = None
    recorded_at_utc: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class TrialRegistryStore:
    """Append-only immutable trial counter registry preventing cherry-picking and infrastructure inflation."""

    REGISTRY_REL_PATH = Path("research_memory/trial_registry.jsonl")
    LOCK_REL_PATH = Path("research_memory/.trial_registry.lock")

    def __init__(self, storage: ResearchStorage) -> None:
        self.storage = storage
        self.storage.ensure_structure()
        self.registry_path = self.storage.resolve_safe_path(self.REGISTRY_REL_PATH)
        self.lock_path = self.storage.resolve_safe_path(self.LOCK_REL_PATH)

    @contextmanager
    def _lock(self, timeout_seconds: float = 10.0) -> Iterator[None]:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout_seconds
        acquired = False
        while time.monotonic() < deadline:
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, str(os.getpid()).encode("utf-8"))
                    os.fsync(fd)
                finally:
                    os.close(fd)
                acquired = True
                break
            except FileExistsError:
                try:
                    if (time.time() - self.lock_path.stat().st_mtime) >= 30.0:
                        self.lock_path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                time.sleep(0.01)
        if not acquired:
            raise TimeoutError(f"Timed out acquiring trial registry lock [{self.lock_path}].")
        try:
            yield
        finally:
            try:
                self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def record_event(
        self,
        *,
        event_type: TrialEventType,
        symbol: str,
        timeframe: str,
        evaluation_protocol: str,
        exclusive_cutoff_utc: str | None = None,
        strategy_spec_id: str | None = None,
        canonical_experiment_fingerprint: str | None = None,
        experiment_id: str | None = None,
        dataset_sha256: str | None = None,
        touches_validation: bool = False,
        touches_protected_holdout: bool = False,
        notes: str | None = None,
    ) -> TrialRegistryEvent:
        if touches_protected_holdout:
            raise PermissionError("Refusing parameter-tuning trial event claiming protected holdout access.")
        ev = TrialRegistryEvent(
            event_type=event_type,
            symbol=symbol.upper(),
            timeframe=timeframe.upper(),
            evaluation_protocol=evaluation_protocol,
            exclusive_cutoff_utc=exclusive_cutoff_utc,
            strategy_spec_id=strategy_spec_id,
            canonical_experiment_fingerprint=canonical_experiment_fingerprint,
            experiment_id=experiment_id,
            dataset_sha256=dataset_sha256,
            touches_validation=bool(touches_validation),
            touches_protected_holdout=False,
            notes=notes[:300] if notes else None,
        )
        with self._lock():
            self.registry_path.parent.mkdir(parents=True, exist_ok=True)
            with self.registry_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(ev.model_dump(), sort_keys=True, default=str) + "\n")
                handle.flush()
        return ev

    def read_all(self) -> list[TrialRegistryEvent]:
        with self._lock():
            if not self.registry_path.is_file():
                return []
            out: list[TrialRegistryEvent] = []
            with self.registry_path.open("r", encoding="utf-8") as handle:
                for line in handle:
                    s = line.strip()
                    if s:
                        out.append(TrialRegistryEvent(**json.loads(s)))
            return out

    def summarize_counts(
        self,
        *,
        symbol: str | None = None,
        timeframe: str | None = None,
        evaluation_protocol: str | None = None,
    ) -> dict[str, Any]:
        events = self.read_all()
        if symbol:
            events = [e for e in events if e.symbol == symbol.upper()]
        if timeframe:
            events = [e for e in events if e.timeframe == timeframe.upper()]
        if evaluation_protocol:
            events = [e for e in events if e.evaluation_protocol == evaluation_protocol]

        counts = {
            "proposed_candidates": sum(1 for e in events if e.event_type == "proposed_candidate"),
            "attempted_experiments": sum(1 for e in events if e.event_type == "attempted_experiment"),
            "actual_strategy_evaluations": sum(1 for e in events if e.event_type == "actual_strategy_evaluation"),
            "unique_parameter_configurations": len(
                {e.strategy_spec_id for e in events if e.event_type == "actual_strategy_evaluation" and e.strategy_spec_id}
            ),
            "repeated_regression_checks": sum(1 for e in events if e.event_type == "repeated_regression_check"),
            "validation_queries": sum(
                1 for e in events if e.event_type == "validation_query" or (e.event_type == "actual_strategy_evaluation" and e.touches_validation)
            ),
            "failed_infrastructure_attempts": sum(1 for e in events if e.event_type == "failed_infrastructure_attempt"),
            "protected_holdout_queries": 0,
        }
        return {
            "scope": {"symbol": symbol, "timeframe": timeframe, "evaluation_protocol": evaluation_protocol},
            "counts": counts,
            "statistical_n_trials": counts["unique_parameter_configurations"],
            "inflation_guard_note": (
                "Infrastructure failures without deterministic strategy evaluation and repeated regression checks "
                "are tracked separately and do NOT inflate statistical N_trials."
            ),
        }
