"""Compare les indicateurs du cas de base et des variantes de sensibilité (moyenne sur les réplications).

Lit data/processed/scenario_metrics.csv (base) et data/processed/sensitivity/metrics_<variante>/scenario_metrics.csv,
écrit data/processed/sensitivity/comparison_variants.csv et affiche le tableau.
Les variantes ne sont PAS des estimations de plus : elles montrent si les conclusions du cas de base tiennent
quand un seul choix de construction change. Les variantes n'ont que 3 réplications, le cas de base 10.

    python -m tools.compare_variants
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

BASE = Path("data/processed/scenario_metrics.csv")
SENS_DIR = Path("data/processed/sensitivity")
VARIANTS = ("pauvre_seul", "dam_sans_g9", "calage_taille")
SCENARIOS = ("S0", "S1", "S2", "S3")
PERSON_METRICS = ("poverty_headcount", "poverty_gap", "gini", "coverage_eligible")
OTHER_METRICS = ("budget_utilization", "recipients_count", "poverty_gap_reduction_per_mad")


def summarize(path: Path) -> pd.Series:
    """Moyenne sur les réplications, une valeur par (scénario, indicateur). Base personne pour les indicateurs de
    PERSON_METRICS ; les autres n'ont qu'une base utile."""
    df = pd.read_csv(path)
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    df = df[df["scenario_id"].isin(SCENARIOS)]
    person = df[df["metric"].isin(PERSON_METRICS) & df["weighting_basis"].astype(str).str.startswith("personne")]
    other = df[df["metric"].isin(OTHER_METRICS)]
    if other.groupby(["run_id", "scenario_id", "metric"]).size().max() > 1:  # plusieurs bases : garder la base ménage
        other = other[other["weighting_basis"].astype(str).str.startswith("ménage")]
    return pd.concat([person, other]).groupby(["scenario_id", "metric"])["value"].mean()


def compare(base: Path = BASE, sens_dir: Path = SENS_DIR, variants=VARIANTS) -> pd.DataFrame:
    cols = {"base": summarize(base)}
    for v in variants:
        p = sens_dir / f"metrics_{v}" / "scenario_metrics.csv"
        if p.exists():
            cols[v] = summarize(p)
    out = pd.DataFrame(cols)
    for v in cols:
        if v != "base":
            out[f"ecart_{v}"] = out[v] - out["base"]
    return out.round(6).reset_index()


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=SENS_DIR / "comparison_variants.csv")
    args = ap.parse_args(argv)
    table = compare()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(args.out, index=False, encoding="utf-8")
    pd.set_option("display.width", 200, "display.max_columns", 20)
    print(table.to_string(index=False))
    print(f"\nÉcrit : {args.out}")


if __name__ == "__main__":
    main()
