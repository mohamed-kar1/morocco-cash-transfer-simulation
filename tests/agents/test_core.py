import shutil
from pathlib import Path

import pytest

from src.agents import core
from src.agents.journal import log_event, read_journal

ROOT = Path(__file__).resolve().parents[2]
MOCK = ["population_mock.csv", "simulation_results_mock.csv"]


@pytest.fixture
def proj(tmp_path, monkeypatch):
    (tmp_path / "data/mock").mkdir(parents=True)
    (tmp_path / "docs").mkdir()
    for f in MOCK:
        shutil.copy(ROOT / "data/mock" / f, tmp_path / "data/mock" / f)
    shutil.copy(ROOT / "docs/pending_decisions.md", tmp_path / "docs/pending_decisions.md")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _token(out_dir):
    from src.agents import confirmation as cf

    args = {"simulation_path": "data/mock/simulation_results_mock.csv", "population_path": "data/mock/population_mock.csv",
            "annual_budget": 48000, "budget_basis": "sample", "out_dir": out_dir}
    return cf.issue("ana_publish_metrics", core.publish_metrics, args, by="test")


def test_safe_path_refuse_hors_liste_blanche(proj):
    with pytest.raises(ValueError):
        core.safe_path("../../piege.txt")
    with pytest.raises(ValueError):
        core.safe_path("src/analysis/metrics.py")
    assert str(core.safe_path("data/mock/population_mock.csv")).replace("\\", "/") == "data/mock/population_mock.csv"


def test_check_population_mock(proj):
    r = core.check_population("data/mock/population_mock.csv")
    assert r["ok"] and r["rows"] == 20


def test_check_simulation_detecte_un_fichier_invalide(proj):
    import pandas as pd

    sim = pd.read_csv("data/mock/simulation_results_mock.csv", dtype={"household_id": str})
    sim.loc[0, "consumption_outcome"] = -5
    sim.to_csv("data/mock/bad.csv", index=False)
    r = core.check_simulation("data/mock/bad.csv", "data/mock/population_mock.csv")
    assert r["ok"] is False and "négative" in r["error"]


def test_compute_metrics_ne_ecrit_rien(proj):
    r = core.compute_metrics("data/mock/simulation_results_mock.csv", "data/mock/population_mock.csv", None, 48000, "sample")
    assert r["ok"] and set(r["summary_by_scenario"]) >= {"S0", "S1", "S2", "S3"}
    assert not list(Path("data/mock").glob("scenario_metrics*"))


def test_publish_sans_confirmation_n_ecrit_pas(proj):
    r = core.publish_metrics("data/mock/simulation_results_mock.csv", "data/mock/population_mock.csv", None, 48000, "sample",
                             out_dir="data/mock")
    assert r["status"] == "needs_human_confirmation" and r["preview"]["ok"]
    assert not list(Path("data/mock").glob("scenario_metrics*"))


def test_publish_confirme_ecrit_les_fichiers(proj):
    r = core.publish_metrics("data/mock/simulation_results_mock.csv", "data/mock/population_mock.csv", None, 48000, "sample",
                             out_dir="data/mock", confirmed=True,
                             confirmation_token=_token("data/mock"))
    assert r["status"] == "written"
    assert Path("data/mock/scenario_metrics.csv").exists() and Path("data/mock/group_impacts.csv").exists()


def test_publish_refuse_un_dossier_hors_liste_blanche(proj):
    with pytest.raises(ValueError):
        core.publish_metrics("data/mock/simulation_results_mock.csv", "data/mock/population_mock.csv", None, 48000, "sample",
                             out_dir="../dehors", confirmed=True, confirmation_token="x")


def test_read_decisions(proj):
    assert "D1" in core.read_decisions(2000)["text"]


def test_journal(tmp_path):
    p = tmp_path / "j.jsonl"
    log_event("tool_call", "x", {"a": 1}, summary="ok", path=p)
    log_event("decision", "y", path=p)
    assert [e["name"] for e in read_journal(p)] == ["x", "y"]


def _faux_vrais_poids():
    """Reproduit le bug observé : un person_weights.csv réel, sans rapport avec la population mock."""
    import pandas as pd

    Path("data/processed").mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"household_id": ["X1", "X2"], "person_weight": [1.0, 2.0]}).to_csv(
        "data/processed/person_weights.csv", index=False)


def test_mock_ne_melange_pas_les_vrais_poids_personne(proj):
    _faux_vrais_poids()
    r = core.compute_metrics("data/mock/simulation_results_mock.csv", "data/mock/population_mock.csv", None, 48000, "sample")
    assert r["ok"], r
    assert "approximation" in r["person_basis"]


def test_budget_basis_invalide_est_refuse_avec_les_valeurs_permises(proj):
    r = core.compute_metrics("data/mock/simulation_results_mock.csv", "data/mock/population_mock.csv", None, 48000, "gross_annual")
    assert r["ok"] is False and "weighted" in r["error"] and "sample" in r["error"]
    r2 = core.publish_metrics("data/mock/simulation_results_mock.csv", "data/mock/population_mock.csv", None, 48000, "annual",
                              out_dir="data/mock", confirmed=True, confirmation_token="x")
    assert r2["ok"] is False and not list(Path("data/mock").glob("scenario_metrics*"))


def test_schema_mcp_contraint_budget_basis():
    import asyncio

    from src.agents import mcp_server

    tools = {t.name: t for t in asyncio.run(mcp_server.mcp.list_tools())}
    for name in ("ana_compute_metrics", "ana_publish_metrics"):
        prop = tools[name].inputSchema["properties"]["budget_basis"]
        assert prop["enum"] == ["weighted", "sample"], name


def test_resume_conserve_les_deux_bases_sans_ecraser(proj):
    r = core.compute_metrics("data/mock/simulation_results_mock.csv", "data/mock/population_mock.csv", None, 48000, "sample")
    s1 = r["summary_by_scenario"]["S1"]
    assert "coverage_eligible_menage" in s1 and "coverage_eligible_personne" in s1 and "coverage_eligible" not in s1
    assert "poverty_headcount" in s1  # base personne, clé inchangée


def _sim_with_meta(tmp, **meta):
    import json
    d = tmp / "data" / "run"
    d.mkdir(parents=True, exist_ok=True)
    if meta is not None:
        (d / meta.pop("_name", "run_metadata.json")).write_text(json.dumps(meta), encoding="utf-8")
    return "data/run/simulation_results.csv"


def test_run_status_reportable_non_reportable_et_inconnu(proj):
    assert core.run_status(_sim_with_meta(proj, reportable=True, mode="report"))["status"] == "reportable"
    assert core.run_status(_sim_with_meta(proj, reportable="true"))["status"] == "not_reportable"
    import shutil
    shutil.rmtree(proj / "data" / "run")
    assert core.run_status(_sim_with_meta(proj, reportable=False, _name="run_metadata_dev.json"))["status"] == "not_reportable"
    shutil.rmtree(proj / "data" / "run")
    (proj / "data" / "run").mkdir()
    assert core.run_status("data/run/simulation_results.csv")["status"] == "unknown"


def test_compute_metrics_renvoie_le_statut_du_run(proj):
    r = core.compute_metrics("data/mock/simulation_results_mock.csv", "data/mock/population_mock.csv", None, 48000, "sample")
    assert r["run_status"]["status"] == "unknown"  # la mock n'a pas de run_metadata
