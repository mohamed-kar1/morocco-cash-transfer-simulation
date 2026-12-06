from argparse import Namespace

from src.agents.run_analyste import build_question


def _args(**kw):
    base = dict(simulation="outputs/final/simulation_results.csv", population="data/processed/population.csv",
                budget=2743778411.86, publier=False, out_dir="data/processed")
    return Namespace(**{**base, **kw})


def test_question_sans_publication_ne_demande_pas_d_ecrire():
    assert "publie" not in build_question(_args(), "weighted")


def test_question_avec_publication_cite_le_dossier_et_l_accord_humain():
    q = build_question(_args(publier=True, out_dir="outputs/demo"), "weighted")
    assert "outputs/demo" in q and "ana_publish_metrics" in q and "accord humain" in q
