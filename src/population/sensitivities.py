"""Variantes de sensibilité de population.csv (D13). Le contrat (10 colonnes) ne change jamais ; population.csv n'est jamais modifié.

Variante a, « pauvre_seul » (D6, D13a) : eligible_baseline = 1 seulement pour les ménages Pauvre (499 sur le fichier réel),
au lieu de Pauvre + Vulnérable (1 998). Le statut Pauvre est recalculé comme dans l'analyse (D5, D16) :
equiv_consumption sous le seuil mensuel du milieu (4 667 / 12 urbain, 4 312 / 12 rural), ce qui redonne exactement
le drapeau HCP sur le fichier réel.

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
VARIANTS = {"pauvre_seul": "eligible_baseline = 1 seulement pour les ménages Pauvre (equiv_consumption sous le seuil HCP du milieu)"}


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


def build_variant(name: str, source: Path = SOURCE, out_dir: Path = OUT_DIR) -> dict:
    """Construit une variante à partir de population.csv et l'écrit (csv + métadonnées). N'écrase jamais population.csv."""
    if name not in VARIANTS:
        raise ValueError(f"Variante inconnue : {name!r}. Variantes : {sorted(VARIANTS)}")
    pop = pd.read_csv(source, dtype={"household_id": str})
    new, stats = variant_pauvre_seul(pop)
    out_dir.mkdir(parents=True, exist_ok=True)
    csv = out_dir / f"population_{name}.csv"
    new.to_csv(csv, index=False, encoding="utf-8")
    meta = {"variant": name, "rule": VARIANTS[name], "source": source.as_posix(),
            "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "output_sha256": hashlib.sha256(csv.read_bytes()).hexdigest(),
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"), "stats": stats,
            "note": "Seule la colonne eligible_baseline change. Les simulations S1/S2 doivent être rejouées avec le même ensemble éligible (D13a)."}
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
    s = r["stats"]
    print(f"{a.variant} : éligibles {s['eligible_before']} -> {s['eligible_after']} (sur {s['rows']} ménages)")
    print(f"Fichier : {r['csv']}\nMétadonnées : {r['metadata']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
