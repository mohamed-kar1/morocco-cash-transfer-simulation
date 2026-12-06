import pytest


@pytest.fixture(autouse=True)
def _magasin_de_confirmations_isole(tmp_path, monkeypatch):
    """Chaque test a son propre magasin de jetons (le serveur MCP lancé en sous-processus en hérite via l'environnement)."""
    monkeypatch.setenv("CONFIRMATIONS_PATH", str(tmp_path / "confirmations.json"))
