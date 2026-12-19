#!/usr/bin/env python3
"""Run one build step and record how it went in data/build_status.json, so a failed rebuild cannot look healthy.

    python scripts/run_step.py <component> [--out data/x.json ...] -- <command ...>

For each component the status file keeps: the latest attempt (time, ok or failed, exit code), the last success, and
`using_previous_artifact`: true when the latest attempt failed (or exited 0 without rewriting a declared --out file)
while an older copy of its output is still being published. health_check.py turns any such component into a problem,
and the page shows a degraded banner. Exits with the command's own exit code, so workflow steps keep their behaviour.
Standard library only.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RETRY_IF_FASTER_THAN_S = 180
RETRY_WAIT_S = 20
STATUS = Path(os.environ.get("BUILD_STATUS_FILE", ROOT / "data" / "build_status.json"))


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def record(component: str, code: int, outs: list[Path], started: float, note: str | None = None) -> dict:
    try:
        status = json.loads(STATUS.read_text())
    except Exception:  # noqa: BLE001
        status = {"rows": [], "meta": {}}
    rows = {r["component"]: r for r in status.get("rows", [])}
    row = rows.get(component, {"component": component, "last_success": None})
    stale_outs = [str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p) for p in outs if p.exists() and p.stat().st_mtime < started]
    missing = [str(p) for p in outs if not p.exists()]
    ok = code == 0 and not stale_outs and not missing
    t = now_iso()
    row.update({"last_attempt": t, "ok": ok, "exit_code": code, "outputs": [str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else str(p) for p in outs]})
    if ok:
        row["last_success"] = t
    reason = note or (f"exit code {code}" if code else f"did not rewrite {', '.join(stale_outs or missing)}" if (stale_outs or missing) else None)
    row["reason"] = None if ok else reason
    # an older copy is still published when the attempt failed and its output exists from before this run
    row["using_previous_artifact"] = (not ok) and any(p.exists() for p in outs) if outs else (not ok)
    rows[component] = row
    status = {"rows": sorted(rows.values(), key=lambda r: r["component"]),
              "meta": {"generator": "scripts/run_step.py", "updated_at": t}}
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, separators=(",", ":")) + "\n")
    tmp.replace(STATUS)
    return row


def main(argv: list[str]) -> int:
    if "--" not in argv or len(argv) < 3:
        print(__doc__)
        return 2
    cut = argv.index("--")
    head, cmd = argv[:cut], argv[cut + 1:]
    component, outs, i = head[0], [], 1
    while i < len(head):
        if head[i] == "--out" and i + 1 < len(head):
            outs.append((ROOT / head[i + 1]).resolve()); i += 2
        else:
            i += 1
    started = dt.datetime.now().timestamp() - 1
    try:
        t0 = time.time()
        code = subprocess.call(cmd)
        # One retry for a quick failure (a dropped connection or a source that answered late); a slow failure is not
        # retried, so the step stays inside its workflow time limit.
        if code != 0 and time.time() - t0 < RETRY_IF_FASTER_THAN_S:
            print(f"{component}: failed (exit code {code}); retrying once in {RETRY_WAIT_S}s")
            time.sleep(RETRY_WAIT_S)
            code = subprocess.call(cmd)
    except OSError as exc:
        code, note = 127, f"could not start: {exc}"
        record(component, code, outs, started, note)
        return code
    row = record(component, code, outs, started)
    if not row["ok"]:
        print(f"::warning::{component}: {row['reason']}" + ("; the previous copy is still published" if row["using_previous_artifact"] else ""))
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
