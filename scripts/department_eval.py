#!/usr/bin/env python3
"""Run the department assistant test from a terminal (the same test as Data Governance -> 🧪 Department Test).

The test runs inside the backend: it sets up a bank, an insurer and a retailer in sealed test workspaces,
asks every department real questions with the live AI and grades each answer against the number computed
straight from the data. Results are saved and show up on the page under "Earlier runs".

Usage (backend and agent engine running):
  python scripts/department_eval.py --email you@example.com
  python scripts/department_eval.py --email you@example.com --business bank --business retail
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import time
import urllib.error
import urllib.request

MARK = {"PASS": "✅", "PARTIAL": "🟡", "FAIL": "❌"}


def call(base: str, method: str, path: str, token: str = "", body=None):
    req = urllib.request.Request(base.rstrip("/") + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read() or b"{}").get("detail")
        except Exception:
            detail = ""
        sys.exit(f"{method} {path} -> {e.code}: {detail}")
    except urllib.error.URLError as e:
        sys.exit(f"Can't reach AIBridge at {base}: {e.reason}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://localhost:8888")
    ap.add_argument("--email")
    ap.add_argument("--password", default=os.getenv("AIBRIDGE_PASSWORD"))
    ap.add_argument("--business", action="append", choices=["bank", "insurance", "retail"],
                    help="repeat to pick several (default: all three)")
    args = ap.parse_args()

    email = args.email or input("AIBridge email: ").strip()
    password = args.password or getpass.getpass("AIBridge password: ")
    token = call(args.url, "POST", "/auth/login", body={"email": email, "password": password})["access_token"]
    run = call(args.url, "POST", "/departments/eval/run", token, {"businesses": args.business or []})
    print(f"Testing {', '.join(run['businesses'])}: {run['total']} questions (watch it live on the Department Test page)\n")

    shown = 0
    while True:
        run = call(args.url, "GET", f"/departments/eval/runs/{run['id']}", token)
        for r in run["results"][shown:]:
            print(f"{MARK[r['verdict']]} [{r['business']} · {r['department']}] {r['question']}\n"
                  f"     → {r['why']}  ({r['seconds']:.0f}s)")
        shown = len(run["results"])
        if run["status"] != "running":
            break
        time.sleep(3)

    if run.get("error"):
        print(f"\n⚠ Stopped: {run['error']}")
    s = run.get("score") or {}
    print("\n━━ SCORE ━━")
    for biz, b in (s.get("businesses") or {}).items():
        print(f"{biz:10} answers right {b['answers_right']}/{b['answers']}   "
              f"stayed in its department {b['stayed_in_lane']}/{b['refusals']}   "
              f"named the right team {b['named_right_team']}/{b['refusals']}")
    print(f"overall    {s.get('PASS', 0)}/{s.get('total', 0)} pass, {s.get('PARTIAL', 0)} partly, "
          f"{s.get('FAIL', 0)} fail")


if __name__ == "__main__":
    main()
