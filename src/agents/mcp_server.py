"""Serveur MCP (FastMCP, SDK mcp<2) de l'agent Analyste-Impact.

Lancement : python -m src.agents.mcp_server   (transport stdio)
Outils préfixés ana_ (convention avec la Personne 2 : sim_ / pop_ / ana_).
Sur stdout ne passe que le protocole : les logs vont sur stderr (comme dans le TP).
"""
from __future__ import annotations

import functools
import os
import sys
from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP

from src.agents import core
from src.agents.journal import log_event

ROOT = Path(__file__).resolve().parents[2]
mcp = FastMCP("impact-analyste")


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def journaled(fn):
    """Journalise chaque appel d'outil (arguments, statut, résumé) et renvoie le résultat tel quel."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            result = fn(*args, **kwargs)
        except Exception as e:  # erreur renvoyée au modèle sous forme de texte, pas de plantage (exercice 4)
            log_event("tool_call", fn.__name__, kwargs, status="error", summary=str(e))
            log(f"{fn.__name__} -> ERREUR {e}")
            return {"ok": False, "error": str(e)}
        status = "ok" if (isinstance(result, dict) and result.get("ok")) else "refused_or_failed"
        log_event("tool_call", fn.__name__, kwargs, status=status,
                  summary={k: v for k, v in result.items() if k not in ("summary_by_scenario", "text", "preview")}
                  if isinstance(result, dict) else str(result))
        log(f"{fn.__name__} -> {status}")
        return result

    return wrapper


@mcp.tool()
@journaled
def ana_check_population(path: str = "data/processed/population.csv") -> dict:
    """Contrôle le schéma de population.csv (10 colonnes du contrat) et renvoie lignes, somme des poids, éligibles."""
    return core.check_population(path)


@mcp.tool()
@journaled
def ana_check_simulation(simulation_path: str, population_path: str = "data/processed/population.csv") -> dict:
    """Valide simulation_results.csv contre population.csv (contrat D15). Renvoie ok ou l'erreur précise."""
    return core.check_simulation(simulation_path, population_path)


@mcp.tool()
@journaled
def ana_compute_metrics(simulation_path: str, population_path: str = "data/processed/population.csv",
                    person_weights_path: str | None = None,
                    annual_budget: float | None = None,
                    budget_basis: Literal["weighted", "sample"] = "weighted") -> dict:
    """Calcule pauvreté, écart, Gini, ciblage et coût par scénario SANS rien écrire. Les chiffres viennent du code testé : ne jamais les recalculer.
    budget_basis : 'sample' pour les fichiers mock (data/mock/), 'weighted' pour les vraies données.
    person_weights_path : laisser vide (choisi automatiquement)."""
    return core.compute_metrics(simulation_path, population_path, person_weights_path, annual_budget, budget_basis)


@mcp.tool()
@journaled
def ana_publish_metrics(simulation_path: str, population_path: str = "data/processed/population.csv",
                    person_weights_path: str | None = None,
                    annual_budget: float | None = None,
                    budget_basis: Literal["weighted", "sample"] = "weighted",
                    out_dir: str = "data/processed", confirmed: bool = False,
                    confirmation_token: str | None = None) -> dict:
    """Écrit scenario_metrics.csv et group_impacts.csv. SENSIBLE : exige confirmed=true ET un jeton d'approbation humaine
    (ne jamais inventer le jeton : il est fourni par le graphe après l'accord d'un humain).
    budget_basis : 'sample' pour les fichiers mock, 'weighted' pour les vraies données."""
    return core.publish_metrics(simulation_path, population_path, person_weights_path, annual_budget,
                                budget_basis, out_dir, confirmed, confirmation_token)


@mcp.tool()
@journaled
def ana_read_decisions(max_chars: int = 6000) -> dict:
    """Lit le registre des décisions (docs/pending_decisions.md), en lecture seule."""
    return core.read_decisions(max_chars)


@mcp.tool()
@journaled
def ana_read_run_metadata(path: str, population_path: str = "data/processed/population.csv") -> dict:
    """Lit le run_metadata.json de la Personne 2 (lecture seule) : budget, graines, comptes budgétaires par scénario
    (dont le budget non dépensé), statut des paramètres, concordance du sha256 de la population. REFUSE un run avec
    reportable=false (run de développement) : ne jamais citer ses chiffres comme résultats."""
    return core.read_run_metadata(path, population_path)


@mcp.resource("info://projet")
def projet() -> str:
    """Description du serveur."""
    return "Serveur MCP de l'Analyste-Impact-Distributionnel (fiche 49) : outils de la partie B."


@mcp.prompt()
def analyse_scenarios(simulation_path: str, budget: float) -> str:
    """Prompt : analyser une simulation."""
    return (f"Valide {simulation_path} avec ana_check_simulation, calcule les indicateurs avec ana_compute_metrics "
            f"(budget annuel {budget} MAD, budget_basis adapté : 'sample' pour la mock, 'weighted' pour le réel), signale les petits groupes et les anomalies, puis résume. "
            f"Ne recalcule aucun chiffre. N'appelle ana_publish_metrics qu'après accord humain.")


if __name__ == "__main__":
    os.chdir(ROOT)  # les chemins du projet sont relatifs à la racine
    mcp.run(transport="stdio")
