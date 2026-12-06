"""Circuit complet sans réseau : vrai serveur MCP (stdio) + faux modèle scripté + graphe LangGraph."""
import asyncio
import shutil
from pathlib import Path

from langchain_mcp_adapters.client import MultiServerMCPClient

from src.agents.graph import build_graph, mcp_connection, run
from src.agents.journal import read_journal
from tests.agents.fakes import FakeToolModel

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "outputs" / "_test_agent"
SIM, POP = "data/mock/simulation_results_mock.csv", "data/mock/population_mock.csv"
PUBLISH = {"simulation_path": SIM, "population_path": POP, "person_weights_path": None,
           "annual_budget": 48000, "budget_basis": "sample", "out_dir": "outputs/_test_agent", "confirmed": True}


def _go(script, approve, journal, monkeypatch):
    monkeypatch.setenv("AGENTS_JOURNAL", str(journal))  # client et serveur écrivent dans le même journal de test

    async def main():
        tools = await MultiServerMCPClient({"analyste": mcp_connection()}).get_tools()
        llm = FakeToolModel(script=script, seen=[], step=0)
        graph = build_graph(llm, tools)
        return [t.name for t in tools], await run(graph, "analyse", approve=approve), llm

    return asyncio.run(main())


def test_decouverte_dynamique_des_outils_et_validation(tmp_path, monkeypatch):
    names, out, llm = _go([("ana_check_simulation", {"simulation_path": SIM, "population_path": POP})],
                          lambda r: False, tmp_path / "j.jsonl", monkeypatch)
    assert {"ana_check_population", "ana_check_simulation", "ana_compute_metrics", "ana_publish_metrics",
            "ana_read_decisions", "ana_read_run_metadata"} <= set(names)
    assert '"ok": true' in str(llm.seen[1].content).lower()
    assert out.startswith("FIN")
    assert any(e["name"] == "ana_check_simulation" for e in read_journal(tmp_path / "j.jsonl"))


def test_publication_refusee_par_l_humain_n_ecrit_rien(tmp_path, monkeypatch):
    shutil.rmtree(OUT, ignore_errors=True)
    asked = []
    _, _, llm = _go([("ana_publish_metrics", PUBLISH)], lambda r: asked.append(r) or False, tmp_path / "j.jsonl", monkeypatch)
    assert asked and asked[0]["tool"] == "ana_publish_metrics"  # le graphe s'est bien interrompu
    assert "needs_human_confirmation" in str(llm.seen[1].content)
    assert not OUT.exists()
    ev = [e for e in read_journal(tmp_path / "j.jsonl") if e["kind"] == "human_approval"]
    assert ev and ev[0]["status"] == "denied"


def test_publication_acceptee_ecrit_les_fichiers(tmp_path, monkeypatch):
    shutil.rmtree(OUT, ignore_errors=True)
    try:
        _go([("ana_publish_metrics", PUBLISH)], lambda r: True, tmp_path / "j.jsonl", monkeypatch)
        assert (OUT / "scenario_metrics.csv").exists() and (OUT / "group_impacts.csv").exists()
    finally:
        shutil.rmtree(OUT, ignore_errors=True)


def test_chemin_pirate_refuse_et_erreur_renvoyee_au_modele(tmp_path, monkeypatch):
    _, _, llm = _go([("ana_check_population", {"path": "../../piege.csv"})], lambda r: False, tmp_path / "j.jsonl", monkeypatch)
    assert "refusé" in str(llm.seen[1].content)


def test_boucle_infinie_arretee_proprement(tmp_path, monkeypatch):
    script = [("ana_check_population", {"path": POP})] * 60
    _, out, _ = _go(script, lambda r: False, tmp_path / "j.jsonl", monkeypatch)
    assert out.startswith("Arrêt")
    assert any(e["name"] == "boucle_detectee" for e in read_journal(tmp_path / "j.jsonl"))
