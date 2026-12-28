"""Read-only Windows clock diagnostics. The independent comparison is opt-in."""

from datetime import UTC, datetime
import json
import re
import subprocess


def _read(args):
    try:
        run = subprocess.run(
            args, capture_output=True, text=True, errors="replace", timeout=12
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return type(exc).__name__
    return (run.stdout or run.stderr).strip()


def diagnose(*, compare=False):
    timezone = _read(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "(Get-TimeZone).Id",
        ]
    )
    service = _read(
        [
            "powershell.exe",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "(Get-Service W32Time).Status.ToString()",
        ]
    )
    status = _read(["w32tm", "/query", "/status"])
    fields = dict(line.split(": ", 1) for line in status.splitlines() if ": " in line)
    independent = None
    if compare:
        independent = _read(
            [
                "w32tm",
                "/stripchart",
                "/computer:time.windows.com",
                "/dataonly",
                "/samples:3",
                "/period:1",
            ]
        )
    offsets = [float(x) for x in re.findall(r"([+-]\d+\.\d+)s", independent or "")]
    return dict(
        utc=datetime.now(UTC).isoformat(),
        timezone=timezone,
        service=service,
        source=fields.get("Source"),
        last_successful_sync=fields.get("Last Successful Sync Time"),
        leap=fields.get("Leap Indicator"),
        stratum=fields.get("Stratum"),
        raw_status=status,
        independent=independent,
        offset_seconds=offsets,
        broker_utc="unverified",
        broker_uncertainty_seconds=None,
        correction_applied=False,
    )


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--compare",
        action="store_true",
        help="Query time.windows.com for three offsets",
    )
    print(json.dumps(diagnose(compare=parser.parse_args().compare), indent=2))
