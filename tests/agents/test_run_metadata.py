"""ana_read_run_metadata : refuse les runs non reportables, lit budget et comptes budgétaires."""
import asyncio
import hashlib
import json
from pathlib import Path

import pytest
from langchain_mcp_adapters.client import MultiServerMCPClient

from src.agents import core
from src.agents.graph import mcp_connection


def _meta(**over):
    m = {"schema_version": 1, "mode": "final", "reportable": True, "n_replications": 10, "base_seed": 21,
         "replication_seeds": {"R1": 5}, "annual_budget_mad": 2743778411.86, "budget_basis": "weighted_national_MAD_per_year",
         "transfer_consumption_share": 0.75, "configs": {"scenarios": {"status": "validated"}, "shocks": {"status": "validated"}},
         "population": {"sha256": "X"}, "validation": {"passed_for_every_replication": True},
         "runs": {"R1": {"scenarios": {
             "S0": {"budget_account": None, "diagnostics": {"n_recipients": 0}},
             "S3": {"budget_account": {"annual_budget": 2743778411.86, "paid_total": 1339623367.92, "unmet_allocation": 8350.0,
                                       "budget_utilization": 0.48824, "scaled": False, "rule": "proportional", "extra": 1},
                    "diagnostics": {"n_recipients": 499, "unused_budget": 1404155043.94}}}}}}
    m.update(over)
    return m


@pytest.fixture
def proj(tmp_path, monkeypatch):
    (tmp_path / "data/processed").mkdir(parents=True)
    pop = tmp_path / "data/processed/population.csv"
    pop.write_text("household_id\n1\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path, hashlib.sha256(pop.read_bytes()).hexdigest()


def _write(meta, name="run_metadata.json"):
    Path("data/processed", name).write_text(json.dumps(meta), encoding="utf-8")
    return f"data/processed/{name}"


def test_refuse_reportable_false(proj):
    r = core.read_run_metadata(_write(_meta(reportable=False, mode="dev", warning="DEV RUN"), "run_metadata_dev.json"))
    assert r["ok"] is False and r["status"] == "not_reportable" and "annual_budget_mad" not in r


@pytest.mark.parametrize("value", ["true", 1, None, "False"])
def test_refuse_tout_ce_qui_n_est_pas_exactement_true(proj, value):
    assert core.read_run_metadata(_write(_meta(reportable=value)))["ok"] is False


def test_refuse_si_champ_reportable_absent(proj):
    m = _meta()
    del m["reportable"]
    assert "absent" in core.read_run_metadata(_write(m))["error"]


def test_lit_budget_et_budget_non_depense(proj):
    _, sha = proj
    r = core.read_run_metadata(_write(_meta(population={"sha256": sha})))
    assert r["ok"] and r["population_matches_local"] is True and r["warnings"] == []
    s3 = r["budget_accounts"]["R1"]["S3"]
    assert s3["budget_utilization"] == 0.48824 and s3["unused_budget"] == 1404155043.94 and "extra" not in s3
    assert r["budget_accounts"]["R1"]["S0"] == {"unused_budget": None, "n_recipients": 0}
    assert r["annual_budget_mad"] == 2743778411.86 and r["n_replications"] == 10


def test_signale_une_population_differente(proj):
    r = core.read_run_metadata(_write(_meta()))
    assert r["ok"] and r["population_matches_local"] is False and r["warnings"]


def test_signale_un_parametre_non_valide(proj):
    r = core.read_run_metadata(_write(_meta(configs={"shocks": {"status": "dev_placeholder"}})))
    assert any("dev_placeholder" in w for w in r["warnings"])


def test_fichier_absent_json_invalide_et_chemin_pirate(proj):
    assert core.read_run_metadata("data/processed/nope.json")["ok"] is False
    Path("data/processed/bad.json").write_text("{", encoding="utf-8")
    assert "invalide" in core.read_run_metadata("data/processed/bad.json")["error"]
    with pytest.raises(ValueError):
        core.read_run_metadata("../../etc/passwd")


def test_outil_mcp_expose_et_refuse_le_dev():
    """Le serveur MCP s'exécute depuis la racine du dépôt : le fichier de test y est écrit puis supprimé."""
    root = Path(__file__).resolve().parents[2]
    d = root / "outputs" / "_test_meta"
    d.mkdir(parents=True, exist_ok=True)
    (d / "run_metadata_dev.json").write_text(json.dumps(_meta(reportable=False, mode="dev")), encoding="utf-8")
    path = "outputs/_test_meta/run_metadata_dev.json"

    async def go():
        tools = {t.name: t for t in await MultiServerMCPClient({"a": mcp_connection()}).get_tools()}
        return await tools["ana_read_run_metadata"].ainvoke({"path": path})

    try:
        out = asyncio.run(go())
    finally:
        import shutil

        shutil.rmtree(d, ignore_errors=True)
    assert "not_reportable" in str(out)


def test_statut_approved_n_est_pas_un_avertissement(proj):
    r = core.read_run_metadata(_write(_meta(configs={"shocks": {"status": "approved"}, "scenarios": {"status": "validated"}})))
    assert not any("status" in w for w in r["warnings"])
