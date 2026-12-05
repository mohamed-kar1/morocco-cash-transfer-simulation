"""Modèle de langage derrière une seule fonction : changer de fournisseur = changer ce fichier.

Variables d'environnement (jamais dans le code, un commit ou une capture) :
    GEMINI_API_KEY   clé Google AI Studio
    GEMINI_MODEL     nom du modèle (voir la commande de listage du TP)
"""
from __future__ import annotations

import os


def make_llm():
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=os.environ["GEMINI_MODEL"],
        api_key=os.environ["GEMINI_API_KEY"],
        temperature=0,  # reproductibilité : les consignes et appels d'outils sont de toute façon journalisés
    )
