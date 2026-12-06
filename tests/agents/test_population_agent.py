"""Agent Générateur-Population : outils (données synthétiques), validation humaine (faux modèle) et serveur MCP réel."""
import asyncio

import pandas as pd
import pytest
from langchain_core.tools import StructuredTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from src.agents import population_core as pc
from src.agents.graph import build_graph, mcp_connection, run
from src.agents.journal import read_journal
from src.population import build_population as bp
from tests.agents.fakes import FakeToolModel


def _token():
    """Jeton approuvé par un 'humain' (le test) pour pop_build_population."""
    from src.agents import confirmation as cf

    return cf.issue("pop_build_population", pc.build_population, {}, by="test")


def _frames():
    menage = pd.DataFrame({
        "N_ménage": [1.0, 2.0, 3.0], "coef_ménage": [100.5, 200.0, 50.0], "coef_indiv": [400.0, 200.0, 100.0],
        "Milieu": [1.0, 2.0, 1.0], "Région_12": [1.0, 2.0, 1.0], "Taille_ménage": ["4", "1", "2"],
        "Pauvre": [1.0, 0.0, 0.0], "Vulnérable": [0.0, 0.0, 1.0], "DAM": [12000.0, 24000.0, 36000.0]})
    indiv = pd.DataFrame({"N_ménage": [1, 1, 1, 1, 2, 3, 3], "Age": [3, 14, 15, 40, 60, 14, 35]})
    return menage, indiv, {1.0: "Casablanca-Settat", 2.0: "Oriental"}


@pytest.fixture
def proj(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(pc, "_load_sources", _frames)
    monkeypatch.setattr(bp, "validate_against_survey", lambda *a, **k: None)  # chiffres de contrôle réels : voir test dédié
    monkeypatch.setattr(bp, "EXPECTED_PERSON_WEIGHT_SUM", 700.0)
    return tmp_path


def test_apercu_sans_confirmation_n_ecrit_rien(proj):
    r = pc.build_population()
    assert r["status"] == "needs_human_confirmation" and r["preview"]["rows"] == 3 and r["preview"]["eligible"] == 2
    assert not (proj / "data/processed/population.csv").exists()


def test_confirme_ecrit_et_sauvegarde_l_ancien(proj):
    pc.build_population(confirmed=True, confirmation_token=_token())
    assert (proj / "data/processed/population.csv").exists() and (proj / "data/processed/person_weights.csv").exists()
    r = pc.build_population(confirmed=True, confirmation_token=_token())
    assert r["ok"] and r["backup"] and (proj / r["backup"]).exists()
    assert r["stats"]["identical_to_existing_population_csv"] is True


def test_journal_de_construction_meme_format_que_le_script(proj):
    pc.build_population(confirmed=True, confirmation_token=_token())
    log = (proj / "outputs/build/population_build_log.md").read_text(encoding="utf-8")
    assert "- Lignes : 3\n" in log and "- Ménages Pauvre (drapeau HCP) : 1\n" in log
    assert "- Ménages dont la taille != nombre d'individus : 0" in log


def test_comparaison_detecte_une_difference(proj):
    pc.build_population(confirmed=True, confirmation_token=_token())
    f = proj / "data/processed/population.csv"
    df = pd.read_csv(f, dtype={"household_id": str})
    df.loc[0, "baseline_consumption"] += 1
    df.to_csv(f, index=False)
    assert pc.build_population()["preview"]["identical_to_existing_population_csv"] is False


def test_controles_reels_refusent_des_donnees_incoherentes(proj, monkeypatch):
    monkeypatch.undo()  # retire les patchs : les chiffres de la note HCP s'appliquent
    monkeypatch.setenv("CONFIRMATIONS_PATH", str(proj / "confirmations.json"))  # undo a retiré l'isolation
    monkeypatch.setenv("AGENTS_JOURNAL", str(proj / "journal.jsonl"))
    monkeypatch.chdir(proj)
    monkeypatch.setattr(pc, "_load_sources", _frames)
    r = pc.build_population(confirmed=True, confirmation_token=_token())
    assert r["ok"] is False and "Contrôles échoués" in r["error"]
    assert not (proj / "data/processed/population.csv").exists()


def test_fichiers_absents_renvoient_une_erreur_texte(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert pc.build_population()["ok"] is False
    assert pc.inspect_data(min_cell=0)["ok"] is False
    assert pc.compare_rgph()["ok"] is False


def _graph(confirm_answer, script, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENTS_JOURNAL", str(tmp_path / "j.jsonl"))
    tool = StructuredTool.from_function(pc.build_population, name="pop_build_population", description="test")
    llm = FakeToolModel(script=script, seen=[], step=0)
    graph = build_graph(llm, [tool], sensitive_tools=pc.SENSITIVE_TOOLS, agent_name="generateur")
    asked = []
    out = asyncio.run(run(graph, "go", approve=lambda r: asked.append(r) or confirm_answer, agent_name="generateur"))
    return asked, llm, out


def test_refus_humain_n_ecrit_rien(proj, tmp_path, monkeypatch):
    asked, llm, _ = _graph(False, [("pop_build_population", {"confirmed": True})], tmp_path, monkeypatch)
    assert asked and asked[0]["tool"] == "pop_build_population"
    assert "needs_human_confirmation" in str(llm.seen[1].content)
    assert not (proj / "data/processed/population.csv").exists()
    ev = [e for e in read_journal(tmp_path / "j.jsonl") if e["kind"] == "human_approval"]
    assert ev and ev[0]["status"] == "denied" and ev[0]["agent"] == "generateur"


def test_accord_humain_ecrit(proj, tmp_path, monkeypatch):
    _graph(True, [("pop_build_population", {"confirmed": True})], tmp_path, monkeypatch)
    assert (proj / "data/processed/population.csv").exists()


def test_serveur_mcp_reel_decouverte_et_noms_distincts():
    from src.agents.mcp_server import mcp as analyste

    async def go():
        tools = await MultiServerMCPClient({"generateur": mcp_connection("src.agents.mcp_population_server")}).get_tools()
        return {t.name for t in tools}, {t.name for t in await analyste.list_tools()}

    names, analyste_names = asyncio.run(go())
    assert names == {"pop_list_raw_files", "pop_inspect_data", "pop_compare_rgph", "pop_build_population",
                     "pop_build_sensitivity_population"}
    assert not names & analyste_names
