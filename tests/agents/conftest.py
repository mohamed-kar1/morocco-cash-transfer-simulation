import pytest


@pytest.fixture(autouse=True)
def _magasins_isoles(tmp_path, monkeypatch):
    """Chaque test a son propre magasin de jetons ET son propre journal : le serveur MCP lancé en sous-processus en
    hérite via l'environnement, donc les tests n'écrivent jamais dans outputs/agents/journal.jsonl (trace réelle)."""
    monkeypatch.setenv("CONFIRMATIONS_PATH", str(tmp_path / "confirmations.json"))
    monkeypatch.setenv("AGENTS_JOURNAL", str(tmp_path / "journal.jsonl"))
