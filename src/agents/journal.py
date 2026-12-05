"""Journal JSONL des appels d'outils et des décisions (traçabilité, mémoire des agents)."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

JOURNAL_PATH = Path("outputs/agents/journal.jsonl")


def _short(value, limit: int = 300):
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def log_event(kind: str, name: str, args: dict | None = None, status: str = "ok", summary=None,
              agent: str = "analyste", path: Path | None = None) -> dict:
    """Ajoute une ligne au journal. `kind` : tool_call, decision ou human_approval."""
    event = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "agent": agent,
        "kind": kind,
        "name": name,
        "args": json.loads(json.dumps(args or {}, ensure_ascii=False, default=str)),
        "status": status,
        "summary": summary if isinstance(summary, str) else _short(summary),
    }
    target = path or Path(os.environ.get("AGENTS_JOURNAL", JOURNAL_PATH))
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def read_journal(path: Path | None = None, last: int = 20) -> list[dict]:
    target = path or Path(os.environ.get("AGENTS_JOURNAL", JOURNAL_PATH))
    if not target.exists():
        return []
    lines = target.read_text(encoding="utf-8").splitlines()
    return [json.loads(x) for x in lines[-last:]]
