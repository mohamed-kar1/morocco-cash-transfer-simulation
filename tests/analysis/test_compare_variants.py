import pandas as pd

from tools.compare_variants import compare


def _metrics(path, headcount):
    rows = []
    for run in ("R1", "R2"):
        for sc in ("S0", "S1"):
            rows += [{"run_id": run, "scenario_id": sc, "metric": "poverty_headcount", "value": headcount,
                      "weighting_basis": "personne (approx.)"},
                     {"run_id": run, "scenario_id": sc, "metric": "poverty_headcount", "value": 0.99,
                      "weighting_basis": "ménage"},
                     {"run_id": run, "scenario_id": sc, "metric": "budget_utilization", "value": 0.5,
                      "weighting_basis": "ménage"}]
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(path, index=False)


def test_compare_utilise_la_base_personne_et_calcule_les_ecarts(tmp_path):
    _metrics(tmp_path / "base.csv", 0.05)
    _metrics(tmp_path / "metrics_pauvre_seul" / "scenario_metrics.csv", 0.06)
    out = compare(tmp_path / "base.csv", tmp_path, variants=("pauvre_seul", "dam_sans_g9"))
    row = out[(out.scenario_id == "S0") & (out.metric == "poverty_headcount")].iloc[0]
    assert row["base"] == 0.05 and row["pauvre_seul"] == 0.06 and round(row["ecart_pauvre_seul"], 6) == 0.01
    assert "dam_sans_g9" not in out.columns  # variante absente : ignorée sans erreur
    assert out[out.metric == "budget_utilization"]["base"].tolist() == [0.5, 0.5]
