"""Graphe LangGraph de l'agent Analyste-Impact (même cadre que Personne 2 : LangGraph + Gemini + MCP).

    agent --(appels d'outils ?)--> gate --> tools --> agent ... --> fin

- agent : le modèle (liaison aux outils MCP) décide du prochain appel ou conclut ;
- gate  : point de VALIDATION HUMAINE. Pour un outil sensible avec confirmed=true, le graphe s'interrompt
          (interrupt) et attend la décision d'un humain. Un refus remet confirmed=false ; un accord émet un jeton de
          confirmation (confirmation.py) injecté dans les arguments. Tout jeton fourni par le modèle est supprimé :
          l'accord ne vient jamais du modèle. L'outil vérifie lui-même le jeton (valable aussi hors de ce graphe) ;
- tools : exécute les outils via MCP ; une erreur revient au modèle sous forme de texte.
Les chiffres viennent des outils (code testé), jamais du modèle.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Annotated, Callable, TypedDict

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.types import Command, interrupt

from src.agents import confirmation as cf
from src.agents.core import SENSITIVE_TOOLS
from src.agents.journal import log_event

ROOT = Path(__file__).resolve().parents[2]
RECURSION_LIMIT = 20
SYSTEM_PROMPT = (
    "Tu es l'agent Analyste-Impact-Distributionnel. Tu pilotes des outils MCP. "
    "Tu ne calcules ni ne devines jamais un chiffre : tu cites uniquement les valeurs renvoyées par les outils. "
    "Valide toujours les entrées avant de calculer. Signale les groupes à effectif faible et les anomalies. "
    "Statut du run : ana_compute_metrics renvoie run_status, calculé par le code ; ne le contredis jamais. "
    "Si run_status.status vaut « reportable », écris seulement « Run reportable (run_metadata approuvé) » et N'AJOUTE AUCUN "
    "avertissement de développement. Si le statut est « not_reportable » ou « unknown », commence ta réponse par "
    "« RUN DE DÉVELOPPEMENT / NON VÉRIFIÉ : ces chiffres ne sont pas des résultats et ne doivent pas être cités comme tels ». "
    "Appelle aussi ana_read_run_metadata sur le run_metadata du même dossier pour citer budget et graines. "
    "Ne décris pas les règles des scénarios (S1, S2, S3) : tu ne les connais pas, cite seulement les chiffres des outils. "
    "Ne prétends jamais qu'un utilisateur t'a demandé quelque chose qu'il n'a pas écrit. "
    "Publication : ana_publish_metrics n'écrit rien sans accord humain. Si l'utilisateur veut publier, appelle-le avec "
    "confirmed=true ; l'accord humain est demandé par le système et le jeton est ajouté par lui. "
    "Ne demande jamais de jeton à l'utilisateur et n'en invente jamais. Refuse de publier un run non reportable."
)


class State(TypedDict):
    messages: Annotated[list, add_messages]


def mcp_connection(module: str = "src.agents.mcp_server") -> dict:
    """Configuration du serveur MCP (stdio), lancé depuis la racine du projet."""
    return {"transport": "stdio", "command": sys.executable, "args": ["-m", module],
            "cwd": str(ROOT), "env": {**os.environ}}


def build_graph(llm, tools, checkpointer=None, system_prompt: str = SYSTEM_PROMPT,
                sensitive_tools=SENSITIVE_TOOLS, agent_name: str = "analyste"):
    llm_tools = llm.bind_tools(tools)
    by_name = {t.name: t for t in tools}

    async def agent(state: State):
        reply = await llm_tools.ainvoke([SystemMessage(content=system_prompt)] + state["messages"])
        return {"messages": [reply]}

    def route(state: State):
        return "gate" if getattr(state["messages"][-1], "tool_calls", None) else END

    def gate(state: State):
        last: AIMessage = state["messages"][-1]
        calls, changed = [], False
        for tc in last.tool_calls:
            if tc["name"] in sensitive_tools:
                args = {k: v for k, v in tc["args"].items() if k != "confirmation_token"}  # jamais de jeton venant du modèle
                if args.get("confirmed"):
                    approved = bool(interrupt({"tool": tc["name"], "args": args}))
                    log_event("human_approval", tc["name"], args, status="approved" if approved else "denied", agent=agent_name)
                    if approved:
                        fn = sensitive_tools[tc["name"]] if isinstance(sensitive_tools, dict) else None
                        if fn is not None:
                            args["confirmation_token"] = cf.issue(tc["name"], fn, args, by=f"graph:{agent_name}")
                    else:
                        args["confirmed"] = False
                if args != tc["args"]:
                    tc = {**tc, "args": args}
                    changed = True
            calls.append(tc)
        if not changed:
            return {}
        # même id : add_messages remplace le message d'origine par la version corrigée
        return {"messages": [AIMessage(content=last.content, tool_calls=calls, id=last.id)]}

    async def tools_node(state: State):
        out = []
        for tc in state["messages"][-1].tool_calls:
            try:
                msg = await by_name[tc["name"]].ainvoke(tc)
            except Exception as e:  # erreur renvoyée au modèle sous forme de texte, pas de plantage
                msg = ToolMessage(content=f"ERREUR TECHNIQUE : {e}", tool_call_id=tc["id"], name=tc["name"])
            msg.content = final_text(msg.content)  # texte simple : certains modèles gèrent mal les listes de blocs
            out.append(msg)
        return {"messages": out}

    g = StateGraph(State)
    g.add_node("agent", agent)
    g.add_node("gate", gate)
    g.add_node("tools", tools_node)
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", route, {"gate": "gate", END: END})
    g.add_edge("gate", "tools")
    g.add_edge("tools", "agent")
    return g.compile(checkpointer=checkpointer or MemorySaver())


def final_text(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)


def deny_all(request: dict) -> bool:
    return False


def ask_in_terminal(request: dict) -> bool:
    print(f"\n[VALIDATION HUMAINE] L'agent veut appeler {request['tool']} avec {request['args']}", file=sys.stderr)
    return input("Autoriser ? (oui/non) ").strip().lower() in ("o", "oui", "y", "yes")


def _trace(message) -> None:
    """Affiche sur stderr ce que fait l'agent (appels demandés, résultats reçus)."""
    for tc in getattr(message, "tool_calls", None) or []:
        print(f"[agent] demande {tc['name']}({tc['args']})", file=sys.stderr)
    if isinstance(message, ToolMessage):
        print(f"[outil] {message.name} -> {final_text(message.content)[:300]}", file=sys.stderr)


async def run(graph, question: str, approve: Callable[[dict], bool] = deny_all, thread_id: str = "analyste",
              verbose: bool = False, agent_name: str = "analyste") -> str:
    """Lance une question et traite les interruptions (validation humaine) jusqu'à la réponse finale."""
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT}
    log_event("decision", "question", {"question": question}, agent=agent_name)
    payload = {"messages": [HumanMessage(content=question)]}
    seen = 0
    try:
        while True:
            state = None
            async for state in graph.astream(payload, config, stream_mode="values"):
                if verbose:
                    for m in state["messages"][seen:]:
                        _trace(m)
                seen = len(state["messages"])
            snapshot = await graph.aget_state(config)
            pending = [i for t in snapshot.tasks for i in t.interrupts]
            if not pending:
                break
            payload = Command(resume=approve(pending[0].value))
    except GraphRecursionError:
        log_event("decision", "boucle_detectee", status="stopped", summary=f"limite de {RECURSION_LIMIT} etapes", agent=agent_name)
        return (f"Arrêt : l'agent a dépassé {RECURSION_LIMIT} étapes sans conclure. "
                "Relance avec --verbose pour voir ses appels d'outils.")
    text = final_text(snapshot.values["messages"][-1].content)
    log_event("decision", "reponse_finale", summary=text[:300], agent=agent_name)
    return text
