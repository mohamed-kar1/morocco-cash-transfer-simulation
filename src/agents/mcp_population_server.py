"""Serveur MCP (FastMCP, mcp<2) de l'agent Générateur-Population.

Lancement : python -m src.agents.mcp_population_server   (stdio ; les logs vont sur stderr)
Outils préfixés pop_ (convention avec la Personne 2 : sim_ / pop_ / ana_), distincts de ceux du serveur Analyste.
"""
from __future__ import annotations

import functools
import os
import sys
from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP

from src.agents import population_core as core
from src.agents.journal import log_event

ROOT = Path(__file__).resolve().parents[2]
AGENT = "generateur"
mcp = FastMCP("impact-generateur-population")


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def journaled(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            result = fn(*args, **kwargs)
        except Exception as e:  # erreur renvoyée au modèle sous forme de texte, pas de plantage
            log_event("tool_call", fn.__name__, kwargs, status="error", summary=str(e), agent=AGENT)
            log(f"{fn.__name__} -> ERREUR {e}")
            return {"ok": False, "error": str(e)}
        status = "ok" if result.get("ok") else "refused_or_failed"
        log_event("tool_call", fn.__name__, kwargs, status=status, summary=result, agent=AGENT)
        log(f"{fn.__name__} -> {status}")
        return result

    return wrapper


@mcp.tool()
@journaled
def pop_list_raw_files() -> dict:
    """Liste les fichiers de data/raw (ENCDM, RGPH) et indique lesquels sont présents. Lecture seule."""
    return core.list_raw_files()


@mcp.tool()
@journaled
def pop_inspect_data(min_cell: int = 500) -> dict:
    """Inspecte l'ENCDM 2014 (structure, poids, chiffres de contrôle HCP). Écrit seulement un rapport dans outputs/inspection/.
    min_cell : effectif non pondéré en dessous duquel un groupe est signalé."""
    return core.inspect_data(min_cell)


@mcp.tool()
@journaled
def pop_compare_rgph() -> dict:
    """Compare les parts pondérées ENCDM et RGPH 2014 (milieu, région, taille) et renvoie l'écart maximal en points."""
    return core.compare_rgph()


@mcp.tool()
@journaled
def pop_build_population(confirmed: bool = False, confirmation_token: str | None = None) -> dict:
    """Reconstruit population.csv depuis l'ENCDM. SENSIBLE : ÉCRASE population.csv et person_weights.csv.
    Sans confirmed=true : calcule et valide en mémoire, renvoie un aperçu, n'écrit rien.
    Mets confirmed=true seulement si l'utilisateur demande explicitement d'écrire les fichiers ; l'écriture exige
    aussi un jeton d'approbation humaine (ne jamais l'inventer : il est fourni après l'accord d'un humain)."""
    return core.build_population(confirmed, confirmation_token)


@mcp.tool()
@journaled
def pop_build_sensitivity_population(variant: Literal["pauvre_seul", "dam_sans_g9", "enfants_18", "calage_taille"] = "pauvre_seul") -> dict:
    """Construit une variante de sensibilité de la population (D13) dans data/processed/sensitivity/.
    'pauvre_seul' : éligibles = ménages Pauvre seulement ; 'dam_sans_g9' : consommation sans le groupe 9 ; 'enfants_18' : enfants = moins de 18 ans ; 'calage_taille' : poids recalés sur la taille du ménage (RGPH). population.csv n'est jamais modifié ; renvoie les effectifs avant/après."""
    return core.build_sensitivity_population(variant)


@mcp.resource("info://generateur")
def projet() -> str:
    """Description du serveur."""
    return "Serveur MCP du Générateur-Population (fiche 49) : outils de la partie A."


@mcp.prompt()
def verifier_population() -> str:
    """Prompt : contrôler les données puis proposer la reconstruction."""
    return ("Appelle pop_list_raw_files, puis pop_inspect_data, puis pop_compare_rgph. Résume erreurs, avertissements et écarts. "
            "Appelle ensuite pop_build_population SANS confirmation pour obtenir l'aperçu et compare-le aux chiffres de contrôle. "
            "N'écris rien sans accord humain explicite. Ne cite que les valeurs renvoyées par les outils.")


if __name__ == "__main__":
    os.chdir(ROOT)
    mcp.run(transport="stdio")
