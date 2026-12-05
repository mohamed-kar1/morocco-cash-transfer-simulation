"""Variantes de sensibilité de population.csv (D13). Le contrat (10 colonnes) ne change jamais ; population.csv n'est jamais modifié.

Variante a, « pauvre_seul » (D6, D13a) : eligible_baseline = 1 seulement pour les ménages Pauvre (499 sur le fichier réel),
au lieu de Pauvre + Vulnérable (1 998). Le statut Pauvre est recalculé comme dans l'analyse (D5, D16) :
equiv_consumption sous le seuil mensuel du milieu (4 667 / 12 urbain, 4 312 / 12 rural), ce qui redonne exactement
le drapeau HCP sur le fichier réel.

Variante c, « enfants_18 » (D8, D13c) : children_count = personnes de moins de 18 ans (au lieu de moins de 15), recalculé depuis le
fichier Individus. Seule la colonne children_count change ; l'analyse n'en dépend que pour le sous-groupe has_children,
donc la même simulation peut être réutilisée tant que la règle S2 de P2 n'utilise pas les enfants.

Variante b, « dam_sans_g9 » (D3, D13b) : baseline_consumption = (DAM - DAM_G9) / 12, soit la dépense sans le groupe 9 (impôts,
transferts, remboursements de prêts), lue dans le fichier Ménage. equiv_consumption est recalculé. eligible_baseline reste le
drapeau HCP (Pauvre ou Vulnérable, calculé sur DAM total) : le ciblage administratif ne change pas, seule la mesure de la
consommation change. Des ménages peuvent donc passer sous le seuil sans être éligibles : c'est compté dans les statistiques.
Comme baseline_consumption change, la simulation doit être rejouée avec cette population (le validateur compare les colonnes).

Les variantes sont écrites dans data/processed/sensitivity/ avec un fichier de métadonnées (source, règle, effectifs, sha256).
Usage : python -m src.population.sensitivities --variant pauvre_seul
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from src.analysis import metrics as m
from src.population import build_population as bp

SOURCE = Path("data/processed/population.csv")
OUT_DIR = Path("data/processed/sensitivity")
VARIANTS = {
    "pauvre_seul": "eligible_baseline = 1 seulement pour les ménages Pauvre (equiv_consumption sous le seuil HCP du milieu)",
    "dam_sans_g9": "baseline_consumption = (DAM - DAM_G9) / 12 ; equiv_consumption recalculé ; eligible_baseline inchangé (drapeau HCP)",
    "enfants_18": "children_count = personnes de moins de 18 ans (au lieu de moins de 15), recalculé depuis le fichier Individus",
}
CHILD_AGE_ALT = 18


def poor_flag(pop: pd.DataFrame) -> pd.Series:
    """Ménage Pauvre : equiv_consumption strictement sous le seuil mensuel de son milieu (D5, D16)."""
    return pop["equiv_consumption"].to_numpy() < m.poverty_line_for(pop["urban_rural"]).to_numpy()


def variant_pauvre_seul(pop: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    bp.validate_contract(pop)
    poor = pd.Series(poor_flag(pop), index=pop.index)
    outside = int((poor & (pop["eligible_baseline"] == 0)).sum())
    if outside:
        raise ValueError(f"{outside} ménage(s) Pauvre non éligibles dans population.csv : la variante n'est pas un sous-ensemble.")
    if len(pop) == bp.EXPECTED_ROWS and int(poor.sum()) != bp.EXPECTED_POOR:
        raise ValueError(f"Ménages Pauvre recalculés : {int(poor.sum())} au lieu de {bp.EXPECTED_POOR} (drapeau HCP).")
    out = pop.copy()
    out["eligible_baseline"] = poor.astype(int).to_numpy()
    bp.validate_contract(out)
    w = pop["household_weight"]
    stats = {"rows": int(len(pop)), "eligible_before": int(pop["eligible_baseline"].sum()), "eligible_after": int(out["eligible_baseline"].sum()),
             "eligible_weight_before": round(float(w[pop["eligible_baseline"] == 1].sum())),
             "eligible_weight_after": round(float(w[out["eligible_baseline"] == 1].sum()))}
    return out, stats


def _load_individus() -> pd.DataFrame:
    """Lecture du fichier Individus (isolée pour pouvoir être remplacée dans les tests)."""
    import pyreadstat

    if not bp.INDIV_SAV.exists():
        raise FileNotFoundError(f"Fichier introuvable : {bp.INDIV_SAV}. Voir data/raw/README.md.")
    indiv, _ = pyreadstat.read_sav(str(bp.INDIV_SAV), usecols=["N_ménage", "Age"])
    return indiv


def _count_under(indiv: pd.DataFrame, limit: int, household_ids: pd.Series) -> pd.Series:
    ids = bp._key(indiv["N_ménage"]).astype(str)
    age = pd.to_numeric(indiv["Age"].astype(str).str.strip(), errors="coerce")
    if age.isna().any():
        raise ValueError(f"Age : {int(age.isna().sum())} valeur(s) manquante(s) ou non numérique(s).")
    counts = (age < limit).groupby(ids).sum()
    return household_ids.map(counts).fillna(0).astype("int64")


def variant_enfants_18(pop: pd.DataFrame, indiv: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    bp.validate_contract(pop)
    ids = pop["household_id"]
    check15 = _count_under(indiv, bp.CHILD_AGE_LIMIT, ids)
    n_diff = int((check15.to_numpy() != pop["children_count"].to_numpy()).sum())
    if n_diff:
        raise ValueError(f"Le fichier Individus ne redonne pas children_count (moins de 15 ans) de population.csv pour {n_diff} ménage(s).")
    new_count = _count_under(indiv, CHILD_AGE_ALT, ids)
    if (new_count.to_numpy() < pop["children_count"].to_numpy()).any():
        raise ValueError("children_count (moins de 18 ans) inférieur à celui des moins de 15 ans : incohérent.")
    out = pop.copy()
    out["children_count"] = new_count.to_numpy()
    bp.validate_contract(out)  # children_count <= household_size
    had_before, had_after = pop["children_count"] > 0, out["children_count"] > 0
    w = pop["household_weight"]
    stats = {"rows": int(len(pop)), "children_before": int(pop["children_count"].sum()), "children_after": int(out["children_count"].sum()),
             "households_with_children_before": int(had_before.sum()), "households_with_children_after": int(had_after.sum()),
             "weight_with_children_before": round(float(w[had_before].sum())), "weight_with_children_after": round(float(w[had_after].sum()))}
    return out, stats


def _load_menage_dam() -> pd.DataFrame:
    """Lecture de DAM et DAM_G9 dans le fichier Ménage (isolée pour pouvoir être remplacée dans les tests)."""
    import pyreadstat

    if not bp.MENAGE_SAV.exists():
        raise FileNotFoundError(f"Fichier introuvable : {bp.MENAGE_SAV}. Voir data/raw/README.md.")
    menage, _ = pyreadstat.read_sav(str(bp.MENAGE_SAV), usecols=["N_ménage", "DAM", "DAM_G9"])
    return menage


def variant_dam_sans_g9(pop: pd.DataFrame, menage: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    bp.validate_contract(pop)
    ids = bp._key(menage["N_ménage"]).astype(str)
    if not ids.is_unique:
        raise ValueError("Fichier Ménage : N_ménage non unique.")
    dam = pd.to_numeric(menage["DAM"], errors="coerce").set_axis(ids)
    g9 = pd.to_numeric(menage["DAM_G9"], errors="coerce").set_axis(ids)
    if set(ids) != set(pop["household_id"]):
        raise ValueError("Les ménages du fichier Ménage ne correspondent pas à population.csv.")
    dam, g9 = dam.loc[pop["household_id"]].to_numpy(), g9.loc[pop["household_id"]].to_numpy()
    if pd.isna(dam).any() or pd.isna(g9).any():
        raise ValueError("DAM ou DAM_G9 : valeur(s) manquante(s) ou non numérique(s).")
    if (abs(dam / bp.MONTHS - pop["baseline_consumption"].to_numpy()) > 1e-6).any():
        raise ValueError("DAM / 12 ne redonne pas baseline_consumption de population.csv.")
    if (g9 < 0).any():
        raise ValueError("DAM_G9 négatif : incohérent.")
    if (dam - g9 <= 0).any():
        raise ValueError(f"{int((dam - g9 <= 0).sum())} ménage(s) avec DAM - DAM_G9 <= 0 : le contrat exige une consommation positive.")
    out = pop.copy()
    out["baseline_consumption"] = (dam - g9) / bp.MONTHS
    out["equiv_consumption"] = out["baseline_consumption"] / out["equivalence_factor"]
    bp.validate_contract(out)
    poor_b, poor_a = poor_flag(pop), poor_flag(out)
    w = pop["household_weight"]
    newly = poor_a & ~poor_b
    stats = {"rows": int(len(pop)), "poor_before": int(poor_b.sum()), "poor_after": int(poor_a.sum()),
             "poor_to_non_poor": int((poor_b & ~poor_a).sum()), "non_poor_to_poor": int(newly.sum()),
             "newly_poor_weight": round(float(w[newly].sum())),
             "newly_poor_not_eligible": int((newly & (pop["eligible_baseline"] == 0)).sum()),
             "mean_baseline_before": round(float((pop["baseline_consumption"] * w).sum() / w.sum()), 2),
             "mean_baseline_after": round(float((out["baseline_consumption"] * w).sum() / w.sum()), 2)}
    if len(pop) == bp.EXPECTED_ROWS and stats["poor_before"] != bp.EXPECTED_POOR:
        raise ValueError(f"Ménages Pauvre avant variante : {stats['poor_before']} au lieu de {bp.EXPECTED_POOR}.")
    return out, stats


def build_variant(name: str, source: Path = SOURCE, out_dir: Path = OUT_DIR, indiv_loader=None, menage_loader=None) -> dict:
    """Construit une variante à partir de population.csv et l'écrit (csv + métadonnées). N'écrase jamais population.csv."""
    if name not in VARIANTS:
        raise ValueError(f"Variante inconnue : {name!r}. Variantes : {sorted(VARIANTS)}")
    pop = pd.read_csv(source, dtype={"household_id": str})
    if name == "pauvre_seul":
        new, stats = variant_pauvre_seul(pop)
        note = "Seule la colonne eligible_baseline change. Les simulations S1/S2 doivent être rejouées avec le même ensemble éligible (D13a)."
    elif name == "dam_sans_g9":
        new, stats = variant_dam_sans_g9(pop, (menage_loader or _load_menage_dam)())
        note = ("baseline_consumption et equiv_consumption changent : rejouer la simulation avec cette population (le validateur compare "
                "ces colonnes). eligible_baseline reste le drapeau HCP.")
    else:
        new, stats = variant_enfants_18(pop, (indiv_loader or _load_individus)())
        note = "Seule la colonne children_count change. La simulation existante reste valide si la règle S2 n'utilise pas les enfants."
    out_dir.mkdir(parents=True, exist_ok=True)
    csv = out_dir / f"population_{name}.csv"
    new.to_csv(csv, index=False, encoding="utf-8")
    meta = {"variant": name, "rule": VARIANTS[name], "source": source.as_posix(),
            "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "output_sha256": hashlib.sha256(csv.read_bytes()).hexdigest(),
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"), "stats": stats,
            "note": note}
    meta_path = out_dir / f"population_{name}.json"
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"csv": csv, "metadata": meta_path, "stats": stats}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--variant", choices=sorted(VARIANTS), required=True)
    ap.add_argument("--source", type=Path, default=SOURCE)
    ap.add_argument("--out-dir", type=Path, default=OUT_DIR)
    a = ap.parse_args(argv)
    r = build_variant(a.variant, a.source, a.out_dir)
    print(f"Variante {a.variant} : {VARIANTS[a.variant]}")
    for k, v in r["stats"].items():
        print(f"  {k} : {v}")
    print(f"Fichier : {r['csv']}\nMétadonnées : {r['metadata']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
