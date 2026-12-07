"""Jeton de confirmation humaine : le contrôle est dans l'outil, donc il tient sans le graphe (appel MCP direct)."""
import asyncio
import json
import shutil
from pathlib import Path

import pytest
from langchain_mcp_adapters.client import MultiServerMCPClient

from src.agents import confirm, core
from src.agents import confirmation as cf
from src.agents.graph import build_graph, mcp_connection, run
from tests.agents.fakes import FakeToolModel

ROOT = Path(__file__).resolve().parents[2]
SIM, POP = "data/mock/simulation_results_mock.csv", "data/mock/population_mock.csv"
ARGS = {"simulation_path": SIM, "population_path": POP, "annual_budget": 48000, "budget_basis": "sample"}


@pytest.fixture
def proj(tmp_path, monkeypatch):
    (tmp_path / "data/mock").mkdir(parents=True)
    for f in ("population_mock.csv", "simulation_results_mock.csv"):
        shutil.copy(ROOT / "data/mock" / f, tmp_path / "data/mock" / f)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _publish(token=None, out_dir="data/mock", confirmed=True, **over):
    a = {**ARGS, **over}
    return core.publish_metrics(a["simulation_path"], a["population_path"], None, a["annual_budget"], a["budget_basis"],
                                out_dir=out_dir, confirmed=confirmed, confirmation_token=token)


def _written(out_dir="data/mock"):
    return Path(out_dir, "scenario_metrics.csv").exists()


def test_sans_jeton_refuse_et_cree_une_demande(proj):
    r = _publish()
    assert r["status"] == "needs_human_confirmation" and r["confirmation_request_id"]
    assert not _written()
    assert cf._load()[r["confirmation_request_id"]]["status"] == "pending"


def test_jeton_en_attente_ou_invente_ne_suffit_pas(proj):
    rid = _publish()["confirmation_request_id"]
    assert _publish(rid)["ok"] is False and not _written()  # demande créée mais PAS approuvée
    assert _publish("jeton-invente")["ok"] is False and not _written()


def test_approbation_humaine_puis_ecriture_usage_unique(proj):
    rid = _publish()["confirmation_request_id"]
    assert confirm.main(["approve", rid]) == 0
    assert _publish(rid)["status"] == "written" and _written()
    Path("data/mock/scenario_metrics.csv").unlink()
    assert _publish(rid)["ok"] is False and not _written()  # déjà utilisé


def test_jeton_lie_aux_arguments(proj):
    token = cf.issue("ana_publish_metrics", core.publish_metrics, {**ARGS, "out_dir": "data/mock"})
    Path("data/autre").mkdir()
    r = _publish(token, out_dir="data/autre")
    assert r["ok"] is False and "autres arguments" in r["reason"] and not _written("data/autre")
    assert _publish(token)["status"] == "written"


def test_jeton_d_un_autre_outil_refuse(proj):
    token = cf.issue("pop_build_population", core.publish_metrics, {})
    assert "autre outil" in _publish(token)["reason"]


def test_jeton_expire(proj, monkeypatch):
    token = cf.issue("ana_publish_metrics", core.publish_metrics, {**ARGS, "out_dir": "data/mock"})
    monkeypatch.setattr(cf, "_now", lambda: cf.time.time() + cf.TTL_SECONDS + 5)
    assert "expiré" in _publish(token)["reason"] and not _written()


def test_refus_humain_cli(proj):
    rid = _publish()["confirmation_request_id"]
    assert confirm.main(["deny", rid]) == 0
    assert _publish(rid)["ok"] is False and not _written()


def test_empreinte_ignore_int_float_et_defauts():
    a = cf.args_hash(core.publish_metrics, {**ARGS, "annual_budget": 48000})
    b = cf.args_hash(core.publish_metrics, {**ARGS, "annual_budget": 48000.0, "out_dir": "data/processed", "confirmed": True})
    assert a == b


def test_serveur_mcp_direct_sans_graphe_ne_peut_pas_ecrire(proj, monkeypatch):
    """Scénario Personne 2 : son orchestrateur appelle l'outil MCP directement, sans notre nœud de validation."""
    monkeypatch.setenv("AGENTS_JOURNAL", str(proj / "j.jsonl"))
    call = {**ARGS, "out_dir": "data/mock", "confirmed": True, "confirmation_token": "invente"}

    async def go():
        tools = {t.name: t for t in await MultiServerMCPClient({"a": mcp_connection()}).get_tools()}
        return await tools["ana_publish_metrics"].ainvoke(call)

    out = asyncio.run(go())
    assert "needs_human_confirmation" in str(out) and not _written()
    assert not (ROOT / "data/mock/scenario_metrics.csv").exists()


def test_le_graphe_supprime_le_jeton_du_modele_et_emet_le_sien(proj, monkeypatch):
    monkeypatch.setenv("AGENTS_JOURNAL", str(proj / "j.jsonl"))
    out = ROOT / "outputs" / "_test_confirm"  # le serveur MCP écrit relativement à la racine du dépôt
    shutil.rmtree(out, ignore_errors=True)
    call = {**ARGS, "out_dir": "outputs/_test_confirm", "confirmed": True, "confirmation_token": "jeton-du-modele"}

    async def go(approve):
        tools = await MultiServerMCPClient({"a": mcp_connection()}).get_tools()
        graph = build_graph(FakeToolModel(script=[("ana_publish_metrics", call)], seen=[], step=0), tools)
        return await run(graph, "publie", approve=approve)

    try:
        asyncio.run(go(lambda r: False))
        assert not out.exists()  # refus humain : le jeton inventé par le modèle n'a rien débloqué
        asyncio.run(go(lambda r: True))
        assert (out / "scenario_metrics.csv").exists()
    finally:
        shutil.rmtree(out, ignore_errors=True)
    statuses = {e["status"] for e in cf._load().values()}
    assert "used" in statuses and "jeton-du-modele" not in cf._load()


def test_apercu_confirmed_false_n_ecrit_rien_et_ne_cree_pas_de_demande(proj):
    assert _publish(confirmed=False)["status"] == "needs_human_confirmation" and not _written()
    assert cf._load() == {}


def test_identifiants_toujours_utilisables_en_ligne_de_commande(proj):
    """Régression : un identifiant commençant par « - » était pris pour une option par `confirm approve ID`."""
    import re

    ids = [cf.request("ana_publish_metrics", core.publish_metrics, {**ARGS, "out_dir": f"data/mock/d{i}"}) for i in range(300)]
    assert all(re.fullmatch(r"[0-9a-f]{20}", i) for i in ids) and len(set(ids)) == 300
