"""Outils de l'agent Analyste-Impact : enveloppes sans état autour du code existant (src/analysis).

Règles :
- les chiffres viennent toujours du code testé, jamais du modèle ;
- les chemins sont limités à data/ et outputs/ (liste blanche, exercice 5 du TP) ;
- une écriture de résultats exige confirmed=True ET un jeton de confirmation humaine valide (confirmation.py) :
  le contrôle est dans l'outil, donc il tient aussi quand l'outil est appelé directement par MCP.
Les outils sont exposés par le serveur MCP avec le préfixe ana_ (voir mcp_server.py).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd

from src.agents import confirmation as cf
from src.analysis import export as ex
from src.population import build_population as bp

ALLOWED_DIRS = ("data", "outputs", "docs")
KEY_METRICS = [
    "poverty_headcount", "poverty_gap", "gini", "mean_equiv_consumption",
    "coverage_eligible", "exclusion_error", "inclusion_error",
    "fiscal_cost_annual", "budget_utilization", "poverty_gap_reduction_per_mad",
]
BUDGET_BASES = ("weighted", "sample")
REAL_POP = "data/processed/population.csv"
REAL_PW = "data/processed/person_weights.csv"


def safe_path(path: str | Path) -> Path:
    """Refuse tout chemin hors de data/, outputs/ et docs/ (y compris via ../)."""
    p = Path(path)
    root = Path.cwd().resolve()
    resolved = (root / p).resolve()
    for d in ALLOWED_DIRS:
        try:
            resolved.relative_to(root / d)
            return resolved.relative_to(root)
        except ValueError:
            continue
    raise ValueError(f"Chemin refusé (hors de {', '.join(ALLOWED_DIRS)}) : {path}")


def _check_basis(budget_basis: str) -> dict | None:
    if budget_basis not in BUDGET_BASES:
        return {"ok": False, "error": f"budget_basis invalide : {budget_basis!r}. Valeurs permises : {list(BUDGET_BASES)} "
                                      "('sample' pour les fichiers mock, 'weighted' pour les vraies données)."}
    return None


def _person_weights(population_path: str, person_weights_path: str | None):
    """Poids par personne : celui demandé, sinon le vrai fichier SEULEMENT avec la vraie population, sinon aucun
    (la base personne est alors approximée). Évite de mélanger la mock avec de vrais poids."""
    path = person_weights_path
    if path is None and str(safe_path(population_path)).replace("\\", "/") == REAL_POP:
        path = REAL_PW
    if path and safe_path(path).exists():
        return _read(path)
    return None


def _read(path: str | Path) -> pd.DataFrame:
    return ex._read(safe_path(path))


def check_population(path: str = "data/processed/population.csv") -> dict:
    """Contrôle le schéma de population.csv et renvoie ses totaux."""
    pop = _read(path)
    try:
        bp.validate_contract(pop)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return {
        "ok": True,
        "rows": int(len(pop)),
        "weight_sum": float(pop["household_weight"].sum()),
        "eligible": int(pop["eligible_baseline"].sum()),
    }


def check_simulation(simulation_path: str, population_path: str = "data/processed/population.csv") -> dict:
    """Valide simulation_results.csv contre population.csv (contrat D15)."""
    from src.analysis import validate as v

    sim, pop = _read(simulation_path), _read(population_path)
    try:
        v.validate_simulation_results(sim, pop)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "rows": int(len(sim)), "runs": sorted(sim["run_id"].unique().tolist()),
            "scenarios": sorted(sim["scenario_id"].unique().tolist())}


PERSON_ONLY = ("poverty_headcount", "poverty_gap", "gini", "mean_equiv_consumption")


def _summarize(scenario: pd.DataFrame) -> dict:
    """Moyenne sur les réplications des indicateurs clés, par scénario.
    Pauvreté, écart, Gini, consommation : base personne, clés inchangées. Les autres indicateurs existent en base
    ménage ET personne : chaque base est conservée et suffixée (_menage, _personne), pour ne jamais en écraser une."""
    df = scenario[scenario["metric"].isin(KEY_METRICS)].copy()
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    out: dict = {}
    n_bases = df.groupby(["scenario_id", "metric"])["weighting_basis"].nunique()
    for (sc, metric, basis), g in df.groupby(["scenario_id", "metric", "weighting_basis"]):
        basis = str(basis)
        if metric in PERSON_ONLY:
            if not basis.startswith("personne"):
                continue
            key = metric
        elif n_bases[(sc, metric)] > 1:
            key = f"{metric}_{'personne' if basis.startswith('personne') else 'menage'}"
        else:
            key = metric
        out.setdefault(sc, {})[key] = None if g["value"].isna().all() else round(float(g["value"].mean()), 6)
    return out


def run_status(simulation_path: str) -> dict:
    """Statut du run, lu dans le run_metadata*.json situé à côté de la simulation (déterministe, pas décidé par le
    modèle) : 'reportable' (reportable == true), 'not_reportable', ou 'unknown' (aucun ou plusieurs fichiers, illisible)."""
    folder = safe_path(simulation_path).parent
    files = [folder / "run_metadata.json"] if (folder / "run_metadata.json").exists() else sorted(folder.glob("run_metadata_*.json"))
    if len(files) != 1:
        return {"status": "unknown", "metadata_file": None,
                "reason": "aucun run_metadata trouvé à côté de la simulation" if not files else "plusieurs run_metadata trouvés"}
    try:
        meta = json.loads(files[0].read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"status": "unknown", "metadata_file": files[0].name, "reason": "run_metadata illisible"}
    ok = isinstance(meta, dict) and meta.get("reportable") is True
    return {"status": "reportable" if ok else "not_reportable", "metadata_file": files[0].name,
            "mode": meta.get("mode") if isinstance(meta, dict) else None}


def compute_metrics(simulation_path: str, population_path: str = REAL_POP,
                    person_weights_path: str | None = None,
                    annual_budget: float | None = None, budget_basis: str = "weighted") -> dict:
    """Calcule les indicateurs SANS rien écrire. Renvoie un résumé par scénario."""
    bad = _check_basis(budget_basis)
    if bad:
        return bad
    sim, pop = _read(simulation_path), _read(population_path)
    pw = _person_weights(population_path, person_weights_path)
    try:
        scenario, groups = ex.build_outputs(sim, pop, pw, annual_budget, budget_basis)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    small = groups[groups["notes"].fillna("").str.contains("effectif faible")]
    return {
        "ok": True,
        "scenario_rows": int(len(scenario)),
        "group_rows": int(len(groups)),
        "small_groups": sorted({f"{r.subgroup_dimension}={r.subgroup_value}" for r in small.itertuples()}),
        "person_basis": "coef_indiv" if pw is not None else "approximation household_weight x taille",
        "run_status": run_status(simulation_path),
        "summary_by_scenario": _summarize(scenario),
    }


def publish_metrics(simulation_path: str, population_path: str = REAL_POP,
                    person_weights_path: str | None = None,
                    annual_budget: float | None = None, budget_basis: str = "weighted",
                    out_dir: str = "data/processed", confirmed: bool = False,
                    confirmation_token: str | None = None) -> dict:
    """Écrit scenario_metrics.csv et group_impacts.csv. Exige confirmed=True ET un jeton de confirmation humaine."""
    bad = _check_basis(budget_basis)
    if bad:
        return bad
    if not confirmed:
        preview = compute_metrics(simulation_path, population_path, person_weights_path, annual_budget, budget_basis)
        return {"ok": False, "status": "needs_human_confirmation", "preview": preview,
                "message": "Rien n'a été écrit. Pour publier : confirmed=true ; un humain doit alors approuver."}
    out = safe_path(out_dir)
    refusal = cf.require("ana_publish_metrics", publish_metrics, {
        "simulation_path": simulation_path, "population_path": population_path,
        "person_weights_path": person_weights_path, "annual_budget": annual_budget,
        "budget_basis": budget_basis, "out_dir": out_dir}, confirmation_token)
    if refusal:
        return refusal
    sim, pop = _read(simulation_path), _read(population_path)
    pw = _person_weights(population_path, person_weights_path)
    try:
        scenario, groups = ex.build_outputs(sim, pop, pw, annual_budget, budget_basis)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    cf.consume(confirmation_token)  # usage unique, juste avant l'écriture
    metadata = {"mode": "réel (agent Analyste, confirmé par un humain)", "annual_budget": annual_budget,
                "budget_basis": budget_basis if annual_budget is not None else None,
                "inputs": {"simulation_results": {"path": str(safe_path(simulation_path)),
                                                  "sha256": ex._sha256(safe_path(simulation_path))}}}
    paths = ex.write_outputs(scenario, groups, out, "", metadata)
    return {"ok": True, "status": "written", "files": {k: str(v) for k, v in paths.items()}}


def read_decisions(max_chars: int = 6000) -> dict:
    """Mémoire : lit le registre des décisions (lecture seule)."""
    p = safe_path("docs/pending_decisions.md")
    text = p.read_text(encoding="utf-8")
    return {"ok": True, "truncated": len(text) > max_chars, "text": text[:max_chars]}


# nom MCP -> fonction : le nœud gate du graphe en a besoin pour émettre le jeton après l'accord humain
SENSITIVE_TOOLS = {"ana_publish_metrics": publish_metrics}

RUN_METADATA_FIELDS = ("schema_version", "created_utc", "mode", "reportable", "target", "n_months", "n_replications",
                       "base_seed", "replication_seeds", "annual_budget_mad", "budget_basis",
                       "transfer_consumption_share")
BUDGET_ACCOUNT_FIELDS = ("annual_budget", "intended_total", "paid_total", "unmet_allocation", "budget_utilization",
                         "scale_factor", "scaled", "rule", "basis")


def _scenario_account(scenario: dict | None) -> dict:
    """Compte budgétaire d'un scénario (None pour S0) + budget non dépensé et bénéficiaires, lus dans les diagnostics."""
    scenario = scenario or {}
    acc, diag = scenario.get("budget_account"), scenario.get("diagnostics") or {}
    out = {f: acc.get(f) for f in BUDGET_ACCOUNT_FIELDS if f in acc} if acc else {}
    out["unused_budget"] = diag.get("unused_budget")
    out["n_recipients"] = diag.get("n_recipients")
    return out


def read_run_metadata(path: str, population_path: str = REAL_POP) -> dict:
    """Lit run_metadata.json de la Personne 2 (lecture seule). REFUSE tout run dont reportable n'est pas exactement
    true : un run de développement n'est jamais une source de résultats. Renvoie budget, graines, comptes
    budgétaires par scénario, et compare le sha256 de la population du run à celle présente ici."""
    p = safe_path(path)
    if not p.exists():
        return {"ok": False, "error": f"Fichier introuvable : {p.as_posix()}"}
    try:
        meta = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        return {"ok": False, "error": f"JSON invalide dans {p.as_posix()} : {e}"}
    if not isinstance(meta, dict) or "reportable" not in meta:
        return {"ok": False, "error": "Champ 'reportable' absent : run refusé par prudence."}
    if meta["reportable"] is not True:
        return {"ok": False, "status": "not_reportable", "mode": meta.get("mode"), "warning": meta.get("warning"),
                "error": "Run non reportable (reportable != true) : aucun chiffre de ce run ne doit être cité comme résultat. "
                         "ana_compute_metrics et ana_check_simulation restent utilisables pour tester la chaîne."}
    out = {k: meta.get(k) for k in RUN_METADATA_FIELDS if k in meta}
    out["config_status"] = {k: (v or {}).get("status") for k, v in (meta.get("configs") or {}).items()}
    out["budget_accounts"] = {run_id: {sc: _scenario_account(v) for sc, v in (run.get("scenarios") or {}).items()}
                              for run_id, run in (meta.get("runs") or {}).items()}
    out["validation_passed"] = (meta.get("validation") or {}).get("passed_for_every_replication")
    expected = (meta.get("population") or {}).get("sha256")
    pop_file = safe_path(population_path)
    local = hashlib.sha256(pop_file.read_bytes()).hexdigest() if pop_file.exists() else None
    out["population_sha256_run"], out["population_sha256_local"] = expected, local
    out["population_matches_local"] = None if (expected is None or local is None) else expected == local
    out["warnings"] = [] if out["population_matches_local"] is not False else [
        "La population du run n'a pas le même sha256 que le fichier local : ne pas analyser avant d'avoir aligné les versions."]
    out["warnings"] += [f"configs.{k}.status = {v}" for k, v in out["config_status"].items() if v and v not in ("validated", "approved")]
    out["ok"] = True
    return out
