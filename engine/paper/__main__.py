"""Operator terminal. No scheduling or inference on import."""

import argparse
import json
import os
from pathlib import Path


def constrain(cores, mb):
    if not 1 <= cores <= min(4, os.cpu_count() or 1) or not 512 <= mb <= 4096:
        raise ValueError("Use 1-4 cores and 512-4096 MiB")
    for key in (
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
    ):
        os.environ[key] = str(cores)
    if os.name == "nt":
        import ctypes as c

        k = c.WinDLL("kernel32", use_last_error=True)
        k.GetCurrentProcess.restype = c.c_void_p
        h = c.c_void_p(k.GetCurrentProcess())
        k.CreateJobObjectW.restype = c.c_void_p
        job = c.c_void_p(k.CreateJobObjectW(None, None))
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, Win64. Hard process commit ceiling.
        if c.sizeof(c.c_void_p) != 8 or not job:
            raise OSError("Windows x64 job required")
        info = c.create_string_buffer(144)
        c.c_uint32.from_buffer(info, 16).value = 0x100
        c.c_size_t.from_buffer(info, 112).value = mb * 1024**2
        if not (
            k.SetPriorityClass(h, 0x4000)
            and k.SetProcessAffinityMask(h, (1 << cores) - 1)
            and k.SetInformationJobObject(job, 9, info, len(info))
            and k.AssignProcessToJobObject(job, h)
        ):
            raise c.WinError(c.get_last_error())
    else:
        import resource

        os.nice(10)
        os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:cores])
        resource.setrlimit(resource.RLIMIT_AS, (mb * 1024**2,) * 2)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "command", choices=["probe", "observe", "recover", "review", "report", "stop"]
    )
    cli.add_argument("--root", required=True, type=Path)
    cli.add_argument("--session")
    cli.add_argument("--terminal-path", type=Path)
    cli.add_argument("--trade", type=int)
    cli.add_argument(
        "--variant",
        choices=[
            "atr",
            "entry",
            "long_only",
            "short_only",
            "target",
            "time",
            "spread",
            "regime",
            "execution",
        ],
        default="atr",
    )
    cli.add_argument("--approve")
    cli.add_argument("--cores", type=int, default=1)
    cli.add_argument("--memory", type=int, default=2048)
    args = cli.parse_args()
    if not args.root.is_dir() or not args.root.is_absolute():
        cli.error("Mounted absolute data root required")
    if args.terminal_path and (
        not args.terminal_path.is_absolute()
        or args.terminal_path.name.lower() != "terminal64.exe"
        or not args.terminal_path.is_file()
    ):
        cli.error("Expected an installed terminal64.exe")
    if args.command == "review":
        constrain(args.cores, args.memory)
    from agents.budget_ledger import SharedBudgetLedger
    from engine.storage import ResearchStorage

    from .feed import observe
    from .store import Session, connect, recover, writer

    storage = ResearchStorage(args.root)
    if args.command == "review":
        from .research import investigate

        return investigate(
            storage, args.session, args.trade, args.approve, args.variant
        )
    if args.command in ("report", "stop"):
        db = connect(args.root)
        try:
            session = Session(db, args.session)
            if args.command == "report":
                return session.report()
            with db:
                db.execute("insert or ignore into stops values(?)", (session.id,))
            return dict(stop_requested=session.id)
        finally:
            db.close()
    with writer(args.root) as db:
        if args.command == "recover":
            blocked = recover(db)
            budget = SharedBudgetLedger(storage).snapshot()
            return dict(
                review_required=blocked,
                automatic_resume=False,
                budget_healthy=budget["healthy"],
                unresolved=budget.get("unresolved_requests_count"),
            )
        if args.command == "probe":
            result = observe(
                args.root,
                terminal_path=str(args.terminal_path) if args.terminal_path else None,
            )
            if "tick_history" in result:
                result["tick_history"]["rows"] = len(result["tick_history"]["rows"])
            result["frames"] = {k: len(v) for k, v in result["frames"].items()}
            if "quarantined_frames" in result:
                result["quarantined_frames"] = {
                    k: len(v) for k, v in result["quarantined_frames"].items()
                }
            return result
        from .risk import Policy

        session = Session.start(db, Policy(entries=0, risk=0), approval=args.approve)
        print(
            json.dumps({"id": session.id, "freeze_ms": session.s["freeze"]}), flush=True
        )
        try:
            observe(
                args.root,
                session,
                terminal_path=str(args.terminal_path) if args.terminal_path else None,
            )
        finally:
            if not session.s["halt"]:
                session.record("shutdown")
        report = session.report()
        folder = args.root / "reports"
        folder.mkdir(exist_ok=True)
        with (folder / f"observation-{session.id}.json").open(
            "x", encoding="utf8"
        ) as output:
            json.dump(report, output, indent=2, allow_nan=False)
        return report


if __name__ == "__main__":
    print(json.dumps(main(), indent=2, allow_nan=False))
