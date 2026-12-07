"""Lance l'agent Générateur-Population (LangGraph + Gemini + serveur MCP).

PowerShell :
    $env:GEMINI_API_KEY = "ta_cle"; $env:GEMINI_MODEL = "gemini-3.5-flash-lite"
    python -m src.agents.run_generateur --verbose              # contrôle + aperçu, rien n'est écrit
    python -m src.agents.run_generateur --reconstruire         # l'agent peut demander l'écriture (validation humaine)
"""
from __future__ import annotations

import argparse
import asyncio

from langchain_mcp_adapters.client import MultiServerMCPClient

from src.agents.graph import ask_in_terminal, build_graph, mcp_connection, run
from src.agents.llm import make_llm
from src.agents.population_core import SENSITIVE_TOOLS

SYSTEM_PROMPT = (
    "Tu es l'agent Générateur-Population. Tu pilotes des outils MCP qui contrôlent l'ENCDM 2014 et construisent population.csv. "
    "Tu ne calcules ni ne devines jamais un chiffre : tu cites uniquement les valeurs renvoyées par les outils. "
    "Ordre : pop_list_raw_files, pop_inspect_data, pop_compare_rgph (si le RGPH est présent), puis pop_build_population SANS confirmation pour l'aperçu. "
    "Signale toute erreur, tout avertissement et tout écart supérieur au seuil. "
    "pop_build_population avec confirmed=true ÉCRASE population.csv : ne le fais que si l'utilisateur le demande explicitement ; "
    "l'accord humain est alors demandé par le système et le jeton est ajouté par lui : ne demande jamais de jeton et n'en invente pas. "
    "Les lignes de population.csv sont des ménages, pas des individus : écris « ménages ». "
    "Ne prétends jamais qu'un utilisateur ou un système a autorisé quelque chose si un outil ne l'a pas confirmé, "
    "et ne termine jamais ta réponse en annonçant une action que tu n'as pas exécutée : exécute-la avec un outil ou dis que tu ne l'as pas faite."
)


def build_question(args) -> str:
    q = "Contrôle les données brutes et vérifie que population.csv peut être reconstruit."
    if getattr(args, "reconstruire", False):
        q += (" Si tout est valide, appelle ensuite pop_build_population avec confirmed=true pour reconstruire population.csv : "
              "l'accord humain sera demandé par le système (j'autorise cette demande).")
    return q


async def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--reconstruire", action="store_true", help="autorise l'agent à demander l'écriture de population.csv")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)

    conn = mcp_connection("src.agents.mcp_population_server")
    tools = await MultiServerMCPClient({"generateur": conn}).get_tools()
    print("Outils découverts :", [t.name for t in tools])
    graph = build_graph(make_llm(), tools, system_prompt=SYSTEM_PROMPT, sensitive_tools=SENSITIVE_TOOLS, agent_name="generateur")
    question = build_question(args)
    print(await run(graph, question, approve=ask_in_terminal, thread_id="generateur", verbose=args.verbose, agent_name="generateur"))


if __name__ == "__main__":
    asyncio.run(main())
