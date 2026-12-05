"""Outils de l'agent Analyste-Impact : enveloppes sans état autour du code existant (src/analysis).

Règles :
- les chiffres viennent toujours du code testé, jamais du modèle ;
- les chemins sont limités à data/ et outputs/ (liste blanche, exercice 5 du TP) ;
- une écriture de résultats exige confirmed=True ET l'accord humain côté boucle (voir agent.py).
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from src.analysis import export as ex
from src.population import build_population as bp

ALLOWED_DIRS = ("data", "outputs", "docs")
KEY_METRICS = [
    "poverty_headcount", "poverty_gap", "gini", "mean_equiv_consumption",
    "coverage_eligible", "exclusion_error", "inclusion_error",
    "fiscal_cost_annual", "budget_utilization", "poverty_gap_reduction_per_mad",
]
SENSITIVE_TOOLS = {"publish_metrics"}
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


def _summarize(scenario: pd.DataFrame) -> dict:
    """Moyenne sur les réplications des indicateurs clés, par scénario (base personne pour la pauvreté)."""
    df = scenario[scenario["metric"].isin(KEY_METRICS)].copy()
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    out: dict = {}
    for (sc, metric, basis), g in df.groupby(["scenario_id", "metric", "weighting_basis"]):
        if metric in ("poverty_headcount", "poverty_gap", "gini", "mean_equiv_consumption") and not str(basis).startswith("personne"):
            continue
        if g["value"].isna().all():
            out.setdefault(sc, {})[metric] = None
        else:
            out.setdefault(sc, {})[metric] = round(float(g["value"].mean()), 6)
    return out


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
        "summary_by_scenario": _summarize(scenario),
    }


def publish_metrics(simulation_path: str, population_path: str = REAL_POP,
                    person_weights_path: str | None = None,
                    annual_budget: float | None = None, budget_basis: str = "weighted",
                    out_dir: str = "data/processed", confirmed: bool = False) -> dict:
    """Écrit scenario_metrics.csv et group_impacts.csv. Exige une confirmation humaine."""
    bad = _check_basis(budget_basis)
    if bad:
        return bad
    if not confirmed:
        preview = compute_metrics(simulation_path, population_path, person_weights_path, annual_budget, budget_basis)
        return {"ok": False, "status": "needs_human_confirmation", "preview": preview,
                "message": "Rien n'a été écrit. Relancer avec confirmed=true après accord humain."}
    out = safe_path(out_dir)
    sim, pop = _read(simulation_path), _read(population_path)
    pw = _person_weights(population_path, person_weights_path)
    try:
        scenario, groups = ex.build_outputs(sim, pop, pw, annual_budget, budget_basis)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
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
