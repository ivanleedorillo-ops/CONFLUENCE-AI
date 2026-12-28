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
"""


def encode(obj):
    return json.dumps(obj, allow_nan=False, sort_keys=True, separators=(",", ":"))


def fingerprint(s):
    return sha256(
        encode(
            [s[k] for k in ("session", "policy", "spec", "freeze", "source")]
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

    def record(self, reason, quote=None, received=None, bars=(), review=None):
        try:
            with self.db:
                self.db.execute("begin immediate")
                if (
                    fingerprint(self.s) != self.frozen
                    or self.policy.model_dump() != self.s["policy"]
                    or (self.spec and self.spec.model_dump() != self.s["spec"])
                ):
                    raise ValueError("Frozen strategy")
                s = self.s
                if self.db.execute(
                    "select 1 from stops where session=?", (self.id,)
                ).fetchone():
                    halt(s, "emergency")
                receipt = dict(reason=reason, received=received)
                closed = []
                if quote:
                    receipt.update(
                        quote=quote.model_dump(),
                        bars=bars,
                        review=review.model_dump() if review else None,
                    )
                    closed = advance(
                        s, self.policy, self.spec, quote, received, bars, review
                    )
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
        return dict(
            s,
            reviews_queued=reviews,
            risk_limit_events=[s["halt"]] if s["halt"] else [],
            historical_experiments=[],
            hypotheses=[],
            verified_lessons=[],
            duration_seconds=(s["last"]["ms"] - s["freeze"]) / 1000 if s["last"] else 0,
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
