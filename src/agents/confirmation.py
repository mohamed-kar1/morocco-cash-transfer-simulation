"""Jetons de confirmation humaine pour les outils sensibles.

Pourquoi : la validation humaine du graphe LangGraph (nœud `gate`) disparaît quand un autre orchestrateur appelle
les outils MCP directement. Le contrôle est donc aussi DANS l'outil : écrire exige un jeton qu'un humain (ou le
nœud `gate` après un accord humain) a émis. Le modèle ne peut ni créer ni approuver un jeton : `approve` et `issue`
ne sont exposés par aucun outil MCP.

Cycle de vie d'un jeton : pending -> approved -> used (usage unique), ou denied. Il expire (TTL) et n'est valable
que pour UN outil et UN jeu d'arguments (empreinte sha256) : approuver publish_metrics pour un fichier
n'autorise pas un autre fichier.

Limite assumée : le magasin est un fichier JSON local (outputs/agents/confirmations.json). Quiconque peut écrire
ce fichier peut s'approuver lui-même : on protège contre le modèle, pas contre un utilisateur malveillant de la machine.

Approbation à la main (PowerShell) : python -m src.agents.confirm list | approve ID | deny ID
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import secrets
import time
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_STORE = ROOT / "outputs" / "agents" / "confirmations.json"
TTL_SECONDS = 15 * 60
IGNORED_ARGS = ("confirmed", "confirmation_token")
_now: Callable[[], float] = time.time  # remplaçable dans les tests


def store_path() -> Path:
    return Path(os.environ.get("CONFIRMATIONS_PATH", DEFAULT_STORE))


def _load() -> dict:
    p = store_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def _save(data: dict) -> None:
    p = store_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def _norm(v):
    """48000 et 48000.0 (le schéma JSON du serveur convertit en float) doivent donner la même empreinte."""
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return int(v) if float(v).is_integer() else float(v)
    if isinstance(v, str):
        return v.replace("\\", "/")
    return v


def canonical_args(fn: Callable, args: dict) -> dict:
    """Arguments complets (valeurs par défaut incluses), sans `confirmed` ni le jeton.
    Le graphe ne voit que les arguments passés par le modèle, l'outil voit aussi les défauts : on normalise les deux."""
    sig = inspect.signature(fn)
    known = {k: v for k, v in args.items() if k in sig.parameters and k not in IGNORED_ARGS}
    bound = sig.bind_partial(**known)
    bound.apply_defaults()
    return {k: _norm(v) for k, v in bound.arguments.items() if k not in IGNORED_ARGS}


def args_hash(fn: Callable, args: dict) -> str:
    payload = json.dumps(canonical_args(fn, args), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def request(tool: str, fn: Callable, args: dict) -> str:
    """Crée (ou réutilise) une demande en attente d'approbation humaine ; renvoie son identifiant."""
    h, now = args_hash(fn, args), _now()
    data = _load()
    for tid, e in data.items():
        if e["tool"] == tool and e["args_hash"] == h and e["status"] == "pending" and e["expires_at"] > now:
            return tid
    tid = secrets.token_hex(10)  # hexadécimal : ne commence jamais par « - » (argparse le prendrait pour une option)
    data[tid] = {"tool": tool, "args_hash": h, "args": canonical_args(fn, args), "status": "pending",
                 "created_at": now, "expires_at": now + TTL_SECONDS}
    _save(data)
    return tid


def approve(token: str, by: str = "human") -> dict:
    """Approuve une demande en attente (réservé à l'humain / au nœud gate, jamais exposé en outil MCP)."""
    data = _load()
    e = data.get(token)
    if e is None:
        raise KeyError(f"Jeton inconnu : {token}")
    if e["expires_at"] <= _now():
        raise ValueError("Demande expirée : relancer l'outil pour en créer une nouvelle.")
    if e["status"] != "pending":
        raise ValueError(f"Demande déjà {e['status']}.")
    e.update(status="approved", approved_by=by, approved_at=_now(), expires_at=_now() + TTL_SECONDS)
    _save(data)
    return e


def deny(token: str, by: str = "human") -> dict:
    data = _load()
    e = data.get(token)
    if e is None:
        raise KeyError(f"Jeton inconnu : {token}")
    e.update(status="denied", denied_by=by)
    _save(data)
    return e


def issue(tool: str, fn: Callable, args: dict, by: str = "human") -> str:
    """Demande + approbation en une étape, utilisée par le nœud gate APRÈS l'accord humain."""
    token = request(tool, fn, args)
    approve(token, by=by)
    return token


def verify(tool: str, fn: Callable, args: dict, token: str | None) -> tuple[bool, str]:
    """Vérifie un jeton SANS le consommer. Renvoie (ok, raison)."""
    if not token:
        return False, "aucun jeton de confirmation fourni"
    e = _load().get(token)
    if e is None:
        return False, "jeton inconnu"
    if e["tool"] != tool:
        return False, f"jeton émis pour un autre outil ({e['tool']})"
    if e["status"] != "approved":
        return False, f"jeton non utilisable (statut : {e['status']})"
    if e["expires_at"] <= _now():
        return False, "jeton expiré"
    if e["args_hash"] != args_hash(fn, args):
        return False, "jeton émis pour d'autres arguments"
    return True, "ok"


def consume(token: str) -> None:
    """Marque le jeton comme utilisé (usage unique). À appeler juste avant l'écriture."""
    data = _load()
    data[token]["status"] = "used"
    data[token]["used_at"] = _now()
    _save(data)


def require(tool: str, fn: Callable, args: dict, token: str | None) -> dict | None:
    """None si l'écriture est autorisée (jeton valide, pas encore consommé). Sinon, la réponse de refus à renvoyer
    au modèle, avec l'identifiant d'une demande que l'humain peut approuver."""
    ok, reason = verify(tool, fn, args, token)
    if ok:
        return None
    rid = request(tool, fn, args)
    return {"ok": False, "status": "needs_human_confirmation", "reason": reason, "confirmation_request_id": rid,
            "message": (f"Rien n'a été écrit ({reason}). Un humain doit approuver la demande : "
                        f"python -m src.agents.confirm approve {rid} ; puis relancer avec confirmed=true et "
                        "confirmation_token=<cet identifiant>, avec les mêmes arguments.")}
