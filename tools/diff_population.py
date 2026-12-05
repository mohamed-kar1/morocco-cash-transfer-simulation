"""Compare la population reconstruite EN MÉMOIRE avec data/processed/population.csv (n'écrit rien).

Usage : python -m tools.diff_population
"""
import pandas as pd

from src.agents import population_core as pc
from src.population import build_population as bp


def main() -> None:
    new = pc._compute()["pop"]
    old = pd.read_csv(bp.OUT_CSV, dtype={"household_id": str})
    print(f"lignes : ancien {len(old)} | nouveau {len(new)} ; colonnes identiques : {list(old.columns) == list(new.columns)}")
    if old["household_id"].tolist() != new["household_id"].tolist():
        print("ATTENTION : l'ordre ou les household_id diffèrent")
        new = new.set_index("household_id").loc[old["household_id"]].reset_index()
    for c in bp.COLUMNS:
        if c == "household_id":
            continue
        if not (pd.api.types.is_numeric_dtype(old[c]) and pd.api.types.is_numeric_dtype(new[c])):
            n = int((old[c].astype(str) != new[c].astype(str)).sum())
            print(f"{c:22s} différences : {n}")
        else:
            d = (old[c].astype(float) - new[c].astype(float)).abs()
            print(f"{c:22s} différences > 1e-9 : {int((d > 1e-9).sum()):6d} | écart max : {d.max():.6f}")


if __name__ == "__main__":
    main()
