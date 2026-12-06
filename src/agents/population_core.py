"""Outils de l'agent Générateur-Population : enveloppes autour de src/population (code existant, inchangé).

Règles (mêmes principes que core.py) :
- les chiffres viennent du code testé, jamais du modèle ;
- aucun chemin n'est fourni par le modèle : les fichiers sont ceux du projet (liste blanche par construction) ;
- build_population ÉCRASE population.csv : sans confirmed=True ET jeton de confirmation humaine valide (confirmation.py),
  il n'écrit rien, même appelé directement par MCP ;
- avant d'écraser, l'ancien population.csv est copié dans data/interim/.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from src.agents import confirmation as cf
from src.population import build_population as bp
from src.population import compare_rgph as cr
from src.population import inspect_data as idata
from src.population import sensitivities as sens

RAW_DIR = Path("data/raw")
BACKUP_DIR = Path("data/interim")
INSPECTION_JSON = idata.DEFAULT_OUT / "encdm_2014_inspection.json"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def list_raw_files() -> dict:
    """Liste (lecture seule) les fichiers présents dans data/raw : nom, taille."""
    if not RAW_DIR.exists():
        return {"ok": False, "error": "data/raw introuvable."}
    files = [{"path": p.as_posix(), "size_mb": round(p.stat().st_size / 1e6, 2)}
             for p in sorted(RAW_DIR.rglob("*")) if p.is_file() and p.name not in (".gitkeep",)]
    return {"ok": True, "files": files,
            "encdm_menage_present": bp.MENAGE_SAV.exists(), "encdm_individus_present": bp.INDIV_SAV.exists(),
            "rgph_menage_present": cr.find_rgph_household_file(cr.RGPH_DIR) is not None if cr.RGPH_DIR.exists() else False}


def inspect_data(min_cell: int = 500) -> dict:
    """Inspecte l'ENCDM 2014 (rapport outputs/inspection/). N'écrit que le rapport ; ne touche ni population.csv ni data/raw."""
    if not 1 <= int(min_cell) <= 100_000:
        return {"ok": False, "error": "min_cell doit être entre 1 et 100000."}
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        code = idata.main(["--min-cell", str(int(min_cell))])
    if code == 2:
        return {"ok": False, "error": buf.getvalue().strip() or "fichiers ENCDM introuvables."}
    payload = json.loads(INSPECTION_JSON.read_text(encoding="utf-8"))
    hh, ind = payload.get("households", {}), payload.get("individuals", {})
    errors, warnings = hh.get("errors", []) + ind.get("errors", []), hh.get("warnings", []) + ind.get("warnings", [])
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "report": (idata.DEFAULT_OUT / "encdm_2014_inspection.md").as_posix()}


def compare_rgph() -> dict:
    """Compare les parts ENCDM et RGPH (milieu, région, taille). Écrit outputs/inspection/rgph_vs_encdm.md."""
    rgph = cr.find_rgph_household_file(cr.RGPH_DIR) if cr.RGPH_DIR.exists() else None
    for p in (cr.ENC_FILE, rgph):
        if p is None or not Path(p).exists():
            return {"ok": False, "error": f"Fichier introuvable : {p}. Voir data/raw/README.md."}
    res = cr.run(cr.ENC_FILE, Path(rgph), cr.OUT)
    out = {"ok": True, "report": cr.OUT.as_posix(), "enc_households_weighted": round(float(res["enc_w"])),
           "rgph_households_weighted": round(float(res["rg_w"])),
           "flag_threshold_points": cr.GAP_FLAG_PP, "max_gap_points": {}}
    for k in ("Milieu de résidence", "Région", "Taille du ménage"):
        gap, unmatched = res[k]
        out["max_gap_points"][k] = None if gap is None else round(gap, 2)
        if unmatched:
            out.setdefault("unmatched", {})[k] = list(unmatched)
    return out


def _load_sources():
    """Lecture des fichiers SAV (isolée pour pouvoir être remplacée dans les tests)."""
    import pyreadstat

    for path in (bp.MENAGE_SAV, bp.INDIV_SAV):
        if not path.exists():
            raise FileNotFoundError(f"Fichier introuvable : {path}. Voir data/raw/README.md.")
    menage, meta = pyreadstat.read_sav(str(bp.MENAGE_SAV), usecols=[
        "N_ménage", "coef_ménage", "coef_indiv", "Milieu", "Région_12", "Taille_ménage", "Pauvre", "Vulnérable", "DAM"])
    indiv, _ = pyreadstat.read_sav(str(bp.INDIV_SAV), usecols=["N_ménage", "Age"])
    return menage, indiv, meta.variable_value_labels.get("Région_12")


def _compute() -> dict:
    """Construit et valide population + poids personne EN MÉMOIRE (aucune écriture)."""
    menage, indiv, labels = _load_sources()
    log = bp.BuildLog()
    log.step("Lecture du fichier Ménage (9 variables utiles)", len(menage), len(menage), bp.MENAGE_SAV.name)
    log.step("Lecture du fichier Individus (2 variables utiles)", len(indiv), len(indiv), bp.INDIV_SAV.name)
    pop = bp.build_population(menage, indiv, labels, log)
    n_indiv = bp._key(indiv["N_ménage"]).value_counts()
    mismatch = int((bp._key(menage["N_ménage"]).map(n_indiv).fillna(0).to_numpy() != pop["household_size"].to_numpy()).sum())
    bp.validate_contract(pop)
    n_poor = int(bp.flag_yes(menage["Pauvre"]).sum())
    bp.validate_against_survey(pop, n_poor, mismatch)
    pw = bp.build_person_weights(menage)
    bp.validate_person_weights(pw, pop)
    if abs(pw["person_weight"].sum() - bp.EXPECTED_PERSON_WEIGHT_SUM) > 1:
        raise ValueError(f"Somme de coef_indiv : {pw['person_weight'].sum():,.0f} au lieu de {bp.EXPECTED_PERSON_WEIGHT_SUM:,}")
    log.step("Validation du contrat et des chiffres de contrôle", len(pop), len(pop), "lignes, poids, enfants, Pauvre, éligibles")
    stats = {"rows": int(len(pop)), "weight_sum": round(float(pop["household_weight"].sum())),
             "poor": n_poor, "eligible": int(pop["eligible_baseline"].sum()),
             "children_under_15": int(pop["children_count"].sum()),
             "person_weight_sum": round(float(pw["person_weight"].sum())), "size_mismatch": mismatch}
    return {"pop": pop, "pw": pw, "log": log, "stats": stats}


def _same_as_existing(pop: pd.DataFrame) -> bool | None:
    """True si la population reconstruite égale le fichier existant (tolérance 1e-9) ; None si non comparable."""
    if not bp.OUT_CSV.exists():
        return None
    old = pd.read_csv(bp.OUT_CSV, dtype={"household_id": str})
    if list(old.columns) != list(pop.columns) or len(old) != len(pop):
        return False
    for c in pop.columns:
        if pd.api.types.is_numeric_dtype(old[c]) and pd.api.types.is_numeric_dtype(pop[c]):
            if not ((old[c].astype(float) - pop[c].astype(float)).abs() <= 1e-9).all():
                return False
        elif not (old[c].astype(str).to_numpy() == pop[c].astype(str).to_numpy()).all():
            return False
    return True


def build_population(confirmed: bool = False, confirmation_token: str | None = None) -> dict:
    """Reconstruit population.csv et person_weights.csv depuis l'ENCDM 2014. ÉCRASE les fichiers : exige confirmed=True
    ET un jeton de confirmation humaine."""
    try:
        built = _compute()
    except (ValueError, FileNotFoundError) as e:
        return {"ok": False, "error": str(e)}
    pop, pw, log, stats = built["pop"], built["pw"], built["log"], built["stats"]
    stats["identical_to_existing_population_csv"] = _same_as_existing(pop)
    stats["existing_population_csv"] = bp.OUT_CSV.exists()
    if not confirmed:
        return {"ok": False, "status": "needs_human_confirmation", "preview": stats,
                "message": "Rien n'a été écrit. Pour écrire : confirmed=true ; un humain doit alors approuver."}
    refusal = cf.require("pop_build_population", build_population, {}, confirmation_token)
    if refusal:
        refusal["preview"] = stats
        return refusal
    cf.consume(confirmation_token)  # usage unique, juste avant l'écriture
    backup = None
    if bp.OUT_CSV.exists():
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        backup = BACKUP_DIR / f"population_backup_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}.csv"
        shutil.copy2(bp.OUT_CSV, backup)
    bp.OUT_CSV.parent.mkdir(parents=True, exist_ok=True)
    pop.to_csv(bp.OUT_CSV, index=False, encoding="utf-8")
    pw.to_csv(bp.PERSON_WEIGHTS_CSV, index=False, encoding="utf-8")
    log.step("Export de population.csv", len(pop), len(pop), str(bp.OUT_CSV))
    log.step("Export de person_weights.csv (coef_indiv, fichier interne, D14)", len(pw), len(pw), str(bp.PERSON_WEIGHTS_CSV))
    fmt = lambda n: f"{int(n):,}".replace(",", " ")  # même format que build_population.py (journal identique)
    log.write(bp.LOG_MD, {
        "Lignes": fmt(stats["rows"]),
        "Somme de household_weight": fmt(stats["weight_sum"]),
        "Ménages Pauvre (drapeau HCP)": fmt(stats["poor"]),
        "Ménages éligibles (Pauvre ou Vulnérable)": fmt(stats["eligible"]),
        "Enfants de moins de 15 ans": fmt(stats["children_under_15"]),
        "Somme de coef_indiv (personnes représentées)": fmt(stats["person_weight_sum"]),
        "Ménages dont la taille != nombre d'individus": stats["size_mismatch"],
    })
    return {"ok": True, "status": "written", "stats": stats,
            "files": {"population": bp.OUT_CSV.as_posix(), "person_weights": bp.PERSON_WEIGHTS_CSV.as_posix(),
                      "log": bp.LOG_MD.as_posix()},
            "backup": backup.as_posix() if backup else None, "population_sha256": _sha256(bp.OUT_CSV)}


def build_sensitivity_population(variant: str = "pauvre_seul") -> dict:
    """Construit une variante de sensibilité de population.csv dans data/processed/sensitivity/ (population.csv n'est jamais modifié)."""
    try:
        r = sens.build_variant(variant)
    except (ValueError, FileNotFoundError) as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "variant": variant, "stats": r["stats"], "files": {"population": r["csv"].as_posix(), "metadata": r["metadata"].as_posix()}}


# nom MCP -> fonction : le nœud gate du graphe en a besoin pour émettre le jeton après l'accord humain
SENSITIVE_TOOLS = {"pop_build_population": build_population}
