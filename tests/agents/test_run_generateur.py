from argparse import Namespace

from src.agents.run_generateur import SYSTEM_PROMPT, build_question


def test_apercu_par_defaut_ne_demande_pas_d_ecrire():
    assert "confirmed=true" not in build_question(Namespace(reconstruire=False))


def test_reconstruire_demande_explicitement_l_appel_avec_accord_humain():
    q = build_question(Namespace(reconstruire=True))
    assert "pop_build_population" in q and "confirmed=true" in q and "accord humain" in q


def test_prompt_interdit_de_reclamer_un_jeton_et_d_annoncer_une_action_non_faite():
    assert "jeton" in SYSTEM_PROMPT and "ménages" in SYSTEM_PROMPT and "annonçant une action" in SYSTEM_PROMPT
