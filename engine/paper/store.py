"""Atomic session state, event receipts and immutable journal, independent of the research worker."""

import json
import shutil
import sqlite3
import time
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from agents.process_lock import WorkerLockManager
from engine.storage import ResearchStorage

from .account import advance, halt, initial, interrupt, limits
from .risk import Contract, Policy

DDL = """
CREATE TABLE IF NOT EXISTS sessions(
 id TEXT PRIMARY KEY, frozen TEXT NOT NULL, state TEXT NOT NULL, revision INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS events(
 session TEXT, revision INTEGER, receipt TEXT, equity REAL, dd REAL, PRIMARY KEY(session,revision));
CREATE TABLE IF NOT EXISTS trades(session TEXT, trade INTEGER, body TEXT, PRIMARY KEY(session,trade));
CREATE TRIGGER IF NOT EXISTS retain BEFORE DELETE ON trades BEGIN SELECT RAISE(ABORT,'immutable'); END;
CREATE TRIGGER IF NOT EXISTS original BEFORE UPDATE ON trades BEGIN SELECT RAISE(ABORT,'immutable'); END;
CREATE TABLE IF NOT EXISTS reviews(session TEXT, trade INTEGER, PRIMARY KEY(session,trade));
CREATE TABLE IF NOT EXISTS stops(session TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS event_reviews(
 session TEXT, category TEXT, evidence TEXT, at_ms INTEGER, body TEXT,
 PRIMARY KEY(session,category,evidence));
"""


def encode(obj):
    return json.dumps(obj, allow_nan=False, sort_keys=True, separators=(",", ":"))


def fingerprint(s):
    return sha256(
        encode(
            [
                s[k]
                for k in ("session", "policy", "spec", "freeze", "source", "protocol")
            ]
        ).encode()
    ).hexdigest()


def connect(root):
    root = Path(root)
    if not root.is_dir() or shutil.disk_usage(root).free < 128 * 1024**2:
        raise OSError("Local storage unavailable")
    folder = root / "forward"
    folder.mkdir(exist_ok=True)
    db = sqlite3.connect(folder / "paper.sqlite", timeout=2)
    db.execute("pragma journal_mode=WAL")
    db.execute("pragma synchronous=FULL")
    db.executescript(DDL)
    return db


class MonitorLock(WorkerLockManager):
    LOCK_REL_PATH = Path("checkpoints/forward.lock")


@contextmanager
def writer(root):
    db = connect(root)
    lock = MonitorLock(ResearchStorage(root))
    try:
        lock.try_reclaim_dead_lock()
        token = lock.acquire(worker_id="forward")
        try:
            yield db
        finally:
            db.rollback()
            lock.release(token.owner_id)
    finally:
        db.close()


class Session:
    def __init__(self, db, session):
        self.db = db
        self.id = session
        self.reload()

    @classmethod
    def start(cls, db, policy, spec=None, *, replay_ms=None, approval=None):
        source = "replay" if replay_ms is not None else "mt5-observation"
        if replay_ms is None and (
            policy != Policy(entries=0, risk=0) or approval != "APPROVE-OBSERVATION-4H"
        ):
            raise PermissionError("Only separately approved observation is supported")
        freeze = replay_ms if replay_ms is not None else time.time_ns() // 1000000
        state = initial(uuid4().hex, policy, spec, freeze, source)
        limits(state, policy)
        with db:
            if (
                replay_ms is None
                and db.execute("""select 1 from sessions where
                 json_extract(state,'$.source')='mt5-observation' and json_extract(state,'$.halt') is null""").fetchone()
            ):
                raise PermissionError("Reconcile existing session")
            db.execute(
                "insert into sessions values(?,?,?,0)",
                (state["session"], fingerprint(state), encode(state)),
            )
        return cls(db, state["session"])

    def reload(self):
        self.frozen, raw, self.rev = self.db.execute(
            "select frozen,state,revision from sessions where id=?", (self.id,)
        ).fetchone()
        self.s = json.loads(raw)
        if fingerprint(self.s) != self.frozen:
            raise ValueError("Session configuration drift")
        self._policy = Policy(**self.s["policy"])
        self._spec = Contract(**self.s["spec"]) if self.s["spec"] else None

    @property
    def policy(self):
        return self._policy

    @property
    def spec(self):
        return self._spec

    def record(
        self,
        reason,
        quote=None,
        received=None,
        bars=(),
        review=None,
        context=None,
        mock_cycle=None,
        *,
        bar=None,
        final=False,
    ):
        if mock_cycle is not None:
            from .events import review_signal

            if (
                review
                or not quote
                or received != quote.ms
                or self.s["source"] != "replay"
            ):
                raise ValueError("Mock cycles require a replay quote")
            review = review_signal(self, quote, bars, *mock_cycle)
        try:
            with self.db:
                self.db.execute("begin immediate")
                if (
                    fingerprint(self.s) != self.frozen
                    or any(
                        self.policy.model_dump().get(k) != v
                        for k, v in self.s["policy"].items()
                    )
                    or (self.spec and self.spec.model_dump() != self.s["spec"])
                ):
                    raise ValueError("Frozen strategy")
                s = self.s
                if self.db.execute(
                    "select 1 from stops where session=?", (self.id,)
                ).fetchone():
                    halt(s, "emergency")
                receipt = dict(reason=reason, received=received, context=context)
                observation = s["source"] == "mt5-observation"
                if observation and not quote:
                    from .observation import resources

                    receipt.update(
                        ended_ms=time.time_ns() // 1000000, resources=resources()
                    )
                    s["ended_ms"] = receipt["ended_ms"]
                s["observations"] = s.get("observations", 0) + int(quote is not None)
                if received is not None:
                    s["last_received"] = received
                if context:
                    for code in context["flags"]:
                        key = "feed:" + code
                        s["warnings"][key] = s["warnings"].get(key, 0) + 1
                closed = []
                if bar is not None:
                    from .protected import step

                    if quote or bars or review or context or observation:
                        raise ValueError("Exclusive protected replay input required")
                    receipt.update(bar=bar.model_dump(), final=final)
                    closed = step(s, self.policy, self.spec, bar, received, final=final)
                elif quote:
                    receipt.update(
                        quote=quote.model_dump(),
                        bars=bars,
                        review=review.model_dump() if review else None,
                    )
                    if observation and (
                        received is None
                        or quote.ms <= s["freeze"]
                        or received <= s["freeze"]
                        or not 0 <= received - quote.ms <= self.policy.max_age * 1000
                        or not 0 < quote.ask - quote.bid <= self.policy.max_spread
                        or (
                            context
                            and context.get("clock")
                            and not context["clock"]["normalized_utc"]
                        )
                        or s["halt"]
                        or (s["last"] and quote.ms <= s["last"]["ms"])
                        or {
                            "stale_or_clock_skew",
                            "quarantined_clock",
                            "out_of_order",
                            "duplicate",
                            "abnormal_spread",
                            "poll_gap",
                        }
                        & set((context or {}).get("flags", []))
                    ):
                        receipt["quarantined"] = True
                    else:
                        closed = advance(
                            s, self.policy, self.spec, quote, received, bars, review
                        )
                    if observation:
                        s["quarantined"] = s.get("quarantined", 0) + int(
                            receipt.get("quarantined", False)
                        )
                        s["elapsed_ns"] = (context or {}).get("elapsed_ns")
                else:
                    interrupt(s, reason)
                receipt.update(
                    decision=s["pending"], halt=s["halt"], rejections=s["rejected"]
                )
                for trade in closed:
                    self.db.execute(
                        "insert into trades values(?,?,?)",
                        (self.id, trade["trade_id"], encode(trade)),
                    )
                    self.db.execute(
                        "insert into reviews values(?,?)", (self.id, trade["trade_id"])
                    )
                changed = self.db.execute(
                    "update sessions set state=?, revision=revision+1 where id=? and revision=?",
                    (encode(s), self.id, self.rev),
                ).rowcount
                if not changed:
                    raise RuntimeError("Concurrent writer")
                self.db.execute(
                    "insert into events values(?,?,?,?,?)",
                    (self.id, self.rev + 1, encode(receipt), s["equity"], s["dd"]),
                )
            self.rev += 1
            return closed
        except Exception:
            self.reload()
            raise

    def report(self):
        s = self.s
        if s["source"] == "mt5-observation":
            from .observation import summarize

            return summarize(self)
        trades = [
            json.loads(r[0])
            for r in self.db.execute(
                "select body from trades where session=? order by trade", (self.id,)
            )
        ]
        n = len(trades)
        wins = sum(max(t["net"], 0) for t in trades)
        losses = sum(max(-t["net"], 0) for t in trades)
        net = s["equity"] - self.policy.balance
        reviews = self.db.execute(
            "select count(*) from reviews where session=?", (self.id,)
        ).fetchone()[0]
        last = s.get("last_received", s["freeze"])
        reports = []
        dbpath = self.db.execute("pragma database_list").fetchone()[2]
        if dbpath:
            for name in (
                Path(dbpath).parent.parent / "experiments" / "post_trade"
            ).glob("*/proposal.json"):
                proposal = json.loads(name.read_text(encoding="utf8"))
                if proposal["session"] == self.id:
                    path = name.with_name("finding.json")
                    reports.append(
                        dict(
                            hypothesis="hyp-" + proposal["id"][:16],
                            status="tested" if path.exists() else "proposed",
                            result=json.loads(path.read_text(encoding="utf8"))
                            if path.exists()
                            else None,
                        )
                    )
        return dict(
            s,
            reviews_queued=reviews,
            risk_limit_events=[s["halt"]]
            if s["halt"]
            in {"daily", "weekly", "drawdown", "aggregate", "cooldown", "emergency"}
            else [],
            infrastructure_failures={
                k: v
                for k, v in s["warnings"].items()
                if k
                in {
                    "disconnected",
                    "restart_reconciliation_required",
                    "feed_interrupted",
                }
            },
            data_quality_limitations=s["warnings"],
            historical_experiments=[r for r in reports if r["result"]],
            hypotheses=[r["hypothesis"] for r in reports],
            verified_lessons=[
                {
                    "id": r["hypothesis"],
                    "scope": "training_proxy_only",
                    "outcome": r["result"]["outcome"],
                }
                for r in reports
                if r["result"] and r["result"]["outcome"] != "inconclusive"
            ],
            duration_seconds=max(0, last - s["freeze"]) / 1000,
            trade_count=n,
            closed=trades,
            rejections=sum(s["rejected"].values()),
            starting_equity=self.policy.balance,
            net=net,
            excess_vs_cash=net,
            closed_gross=sum(t["gross"] for t in trades),
            win_rate=sum(t["net"] > 0 for t in trades) / n if n else None,
            profit_factor=wins / losses if losses else None,
            expectancy=(wins - losses) / n if n else None,
            average_r=sum(t["realized_r"] for t in trades) / n if n else None,
            api_requests=0,
            confirmed_tokens=0,
            unresolved_tokens=0,
        )


def recover(db):
    if db.execute("pragma quick_check").fetchone()[0] != "ok":
        raise RuntimeError("Journal integrity check failed")
    sessions = []
    for (sid,) in db.execute("select id from sessions").fetchall():
        session = Session(db, sid)
        if (
            session.s["halt"] is None
            or session.s["pending"]
            or (session.s["positions"] and not session.s["uncertain"])
        ):
            session.record("restart_reconciliation_required")
            sessions.append(sid)
    return sessions
