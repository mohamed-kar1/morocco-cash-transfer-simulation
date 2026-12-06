"""Approbation humaine des demandes d'écriture, hors du modèle (PowerShell, depuis la racine du projet).

    python -m src.agents.confirm list              # demandes en attente
    python -m src.agents.confirm approve ID        # autorise UNE écriture (jeton valable 15 min, usage unique)
    python -m src.agents.confirm deny ID
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys

from src.agents import confirmation as cf
from src.agents.journal import log_event


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    for name in ("approve", "deny"):
        sub.add_parser(name).add_argument("token")
    args = ap.parse_args(argv)

    if args.cmd == "list":
        now = cf._now()
        rows = [(t, e) for t, e in cf._load().items() if e["status"] == "pending" and e["expires_at"] > now]
        if not rows:
            print("Aucune demande en attente.")
        for t, e in rows:
            exp = dt.datetime.fromtimestamp(e["expires_at"]).strftime("%H:%M:%S")
            print(f"{t}  {e['tool']}  expire à {exp}\n    arguments : {e['args']}")
        return 0
    try:
        e = cf.approve(args.token, by="cli") if args.cmd == "approve" else cf.deny(args.token, by="cli")
    except (KeyError, ValueError) as err:
        print(f"Refusé : {err}", file=sys.stderr)
        return 1
    log_event("human_approval", e["tool"], e["args"], status="approved" if args.cmd == "approve" else "denied",
              agent="cli")
    print(f"{'Approuvé' if args.cmd == 'approve' else 'Refusé'} : {e['tool']} ({args.token}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
