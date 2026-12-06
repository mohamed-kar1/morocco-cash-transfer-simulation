"""Lance l'agent Analyste (LangGraph + Gemini + serveur MCP).

PowerShell :
    $env:GEMINI_API_KEY = "ta_cle"        # jamais dans un fichier ou un chat
    $env:GEMINI_MODEL = "nom_du_modele"
    python -m src.agents.run_analyste --simulation data/mock/simulation_results_mock.csv --population data/mock/population_mock.csv --budget 48000
"""
from __future__ import annotations

import argparse
import asyncio

from langchain_mcp_adapters.client import MultiServerMCPClient

from src.agents.graph import ask_in_terminal, build_graph, mcp_connection, run
from src.agents.llm import make_llm


def build_question(args, basis: str) -> str:
    q = (f"Analyse {args.simulation} avec la population {args.population}"
         + (f", le budget annuel {args.budget} MAD (budget_basis={basis})" if args.budget else "") + ".")
    if getattr(args, "publier", False):
        q += (f" Ensuite, publie les métriques dans {args.out_dir} avec ana_publish_metrics (confirmed=true) : "
              "l'accord humain sera demandé par le système.")
    return q


async def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--simulation", required=True)
    ap.add_argument("--population", default="data/processed/population.csv")
    ap.add_argument("--budget", type=float, default=None)
    ap.add_argument("--budget-basis", choices=["weighted", "sample"], default=None,
                    help="'sample' pour la mock, 'weighted' pour le réel (défaut : sample si la simulation est dans data/mock)")
    ap.add_argument("--publier", action="store_true",
                    help="demande à l'agent de publier les métriques (accord humain demandé dans le terminal)")
    ap.add_argument("--out-dir", default="data/processed", help="dossier de publication (avec --publier)")
    ap.add_argument("--verbose", action="store_true", help="affiche les appels d'outils et leurs résultats")
    args = ap.parse_args(argv)

    tools = await MultiServerMCPClient({"analyste": mcp_connection()}).get_tools()
    print("Outils découverts :", [t.name for t in tools])
    graph = build_graph(make_llm(), tools)
    basis = args.budget_basis or ("sample" if "mock" in args.simulation else "weighted")
    question = build_question(args, basis)
    print(await run(graph, question, approve=ask_in_terminal, verbose=args.verbose))


if __name__ == "__main__":
    asyncio.run(main())
