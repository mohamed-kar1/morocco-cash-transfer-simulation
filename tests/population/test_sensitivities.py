import json
import shutil
from pathlib import Path

import pandas as pd
import pytest

from src.analysis import export as ex
from src.population import build_population as bp
from src.population import sensitivities as sv

MOCK_POP = Path("data/mock/population_mock.csv")
MOCK_SIM = Path("data/mock/simulation_results_mock.csv")


@pytest.fixture
def pop():
    return pd.read_csv(MOCK_POP, dtype={"household_id": str})


def test_pauvre_seul_ne_change_que_l_eligibilite(pop):
    new, stats = sv.variant_pauvre_seul(pop)
    assert stats["eligible_before"] == 12 and stats["eligible_after"] == 5
    assert list(new.columns) == bp.COLUMNS
    assert new.drop(columns="eligible_baseline").equals(pop.drop(columns="eligible_baseline"))
    assert (new["eligible_baseline"] <= pop["eligible_baseline"]).all()  # sous-ensemble des éligibles d'origine
    bp.validate_contract(new)


def test_pauvre_hors_eligibles_refuse(pop):
    bad = pop.copy()
    i = sv.poor_flag(bad).argmax()
    bad.loc[i, "eligible_baseline"] = 0
    with pytest.raises(ValueError, match="sous-ensemble"):
        sv.variant_pauvre_seul(bad)


def test_effectif_pauvre_hcp_controle_sur_le_fichier_complet(pop):
    big = pd.concat([pop] * 800, ignore_index=True)  # 16 000 lignes : pas 15 970
    assert len(big) != bp.EXPECTED_ROWS
    exact = big.iloc[: bp.EXPECTED_ROWS].copy()
    exact["household_id"] = exact.index.astype(str)
    with pytest.raises(ValueError, match="drapeau HCP"):
        sv.variant_pauvre_seul(exact)


def test_build_variant_ecrit_sans_toucher_la_source(tmp_path, pop):
    src = tmp_path / "population.csv"
    shutil.copy(MOCK_POP, src)
    before = src.read_bytes()
    r = sv.build_variant("pauvre_seul", src, tmp_path / "sensitivity")
    assert src.read_bytes() == before
    meta = json.loads(r["metadata"].read_text(encoding="utf-8"))
    assert meta["variant"] == "pauvre_seul" and meta["stats"]["eligible_after"] == 5 and len(meta["output_sha256"]) == 64
    with pytest.raises(ValueError, match="inconnue"):
        sv.build_variant("autre", src, tmp_path / "s")


def test_analyse_avec_la_variante_utilise_les_pauvres_comme_ensemble_eligible(pop):
    new, _ = sv.variant_pauvre_seul(pop)
    sim = pd.read_csv(MOCK_SIM, dtype={"household_id": str})
    base, _ = ex.build_outputs(sim, pop, None, 48000, "sample")
    with pytest.raises(ValueError, match="eligible_baseline différent"):  # la simulation doit être rejouée avec la variante
        ex.build_outputs(sim, new, None, 48000, "sample")
    sim = sim.assign(eligible_baseline=sim["household_id"].map(new.set_index("household_id")["eligible_baseline"]))
    var, _ = ex.build_outputs(sim, new, None, 48000, "sample")
    pick = lambda df: df[(df.metric == "coverage_eligible") & (df.scenario_id == "S1") & (df.weighting_basis.str.startswith("ménage"))]
    poor_w = float(pop.loc[sv.poor_flag(pop), "household_weight"].sum())
    assert pick(var)["denominator"].iloc[0] == pytest.approx(poor_w)
    assert pick(base)["denominator"].iloc[0] > poor_w


# --- Variante enfants_18 --------------------------------------------------------------------------
def _indiv_for(pop):
    """Individus synthétiques : pour chaque ménage, children_count enfants de 5 ans, un jeune de 16 ans (sauf taille 1) et des adultes."""
    rows = []
    for r in pop.itertuples():
        ages = [5] * r.children_count
        rest = r.household_size - r.children_count
        if rest >= 2:
            ages += [16] + [40] * (rest - 1)
        else:
            ages += [40] * rest
        rows += [(r.household_id, a) for a in ages]
    return pd.DataFrame(rows, columns=["N_ménage", "Age"])


def test_enfants_18_ne_change_que_children_count(pop):
    new, stats = sv.variant_enfants_18(pop, _indiv_for(pop))
    assert new.drop(columns="children_count").equals(pop.drop(columns="children_count"))
    assert (new["children_count"] >= pop["children_count"]).all()
    assert stats["children_after"] > stats["children_before"]
    bp.validate_contract(new)


def test_enfants_18_refuse_un_fichier_individus_incoherent(pop):
    indiv = _indiv_for(pop)
    indiv = indiv[indiv["Age"] != 5]  # plus aucun enfant : ne redonne pas children_count
    with pytest.raises(ValueError, match="ne redonne pas"):
        sv.variant_enfants_18(pop, indiv)


def test_enfants_18_age_manquant_refuse(pop):
    indiv = _indiv_for(pop)
    indiv.loc[0, "Age"] = float("nan")
    with pytest.raises(ValueError, match="Age"):
        sv.variant_enfants_18(pop, indiv)


def test_build_variant_enfants_18_ecrit_et_garde_la_simulation_valide(tmp_path, pop):
    src = tmp_path / "population.csv"
    shutil.copy(MOCK_POP, src)
    r = sv.build_variant("enfants_18", src, tmp_path / "s", indiv_loader=lambda: _indiv_for(pop))
    new = pd.read_csv(r["csv"], dtype={"household_id": str})
    sim = pd.read_csv(MOCK_SIM, dtype={"household_id": str})
    scen, groups = ex.build_outputs(sim, new, None, 48000, "sample")  # la même simulation reste valide
    assert "has_children" in set(groups["subgroup_dimension"])
    assert json.loads(r["metadata"].read_text(encoding="utf-8"))["variant"] == "enfants_18"


def test_enfants_18_identifiants_numeriques_comme_dans_l_enquete(pop):
    num = pop.assign(household_id=[str(i + 1) for i in range(len(pop))])
    indiv = _indiv_for(num).assign(**{"N_ménage": lambda d: d["N_ménage"].astype(float)})  # le fichier SAV stocke des flottants
    new, stats = sv.variant_enfants_18(num, indiv)
    assert stats["children_after"] > stats["children_before"]


@pytest.mark.parametrize("variant", ["pauvre_seul", "enfants_18", "dam_sans_g9"])
def test_ligne_de_commande_affiche_les_effectifs(tmp_path, monkeypatch, capsys, pop, variant):
    src = tmp_path / "population.csv"
    shutil.copy(MOCK_POP, src)
    monkeypatch.setattr(sv, "_load_individus", lambda: _indiv_for(pop))
    monkeypatch.setattr(sv, "_load_menage_dam", lambda: _menage_for(pop))
    assert sv.main(["--variant", variant, "--source", str(src), "--out-dir", str(tmp_path / "s")]) == 0
    out = capsys.readouterr().out
    assert f"Variante {variant}" in out and "rows : 20" in out


# --- Variante dam_sans_g9 -------------------------------------------------------------------------
def _menage_for(pop, g9_share=0.05, bump_id=None):
    """Fichier Ménage synthétique : DAM = 12 x consommation de base ; DAM_G9 = part de DAM (plus forte pour bump_id)."""
    dam = pop["baseline_consumption"].to_numpy() * 12
    g9 = dam * g9_share
    if bump_id is not None:
        i = pop.index[pop["household_id"] == bump_id][0]
        line = float(sv.m.poverty_line_for(pop["urban_rural"]).to_numpy()[i])
        target = 0.9 * line * pop.loc[i, "equivalence_factor"] * 12  # DAM - DAM_G9 donnant 90 % du seuil
        g9[i] = dam[i] - target
    return pd.DataFrame({"N_ménage": pop["household_id"], "DAM": dam, "DAM_G9": g9})


def _near_line_non_poor(pop):
    ratio = pop["equiv_consumption"] / sv.m.poverty_line_for(pop["urban_rural"]).to_numpy()
    return pop.loc[ratio.where(~sv.poor_flag(pop)).idxmin(), "household_id"]


def test_dam_sans_g9_change_la_consommation_pas_l_eligibilite(pop):
    hid = _near_line_non_poor(pop)
    new, stats = sv.variant_dam_sans_g9(pop, _menage_for(pop, 0.05, bump_id=hid))
    assert new["eligible_baseline"].equals(pop["eligible_baseline"])
    assert new[["household_id", "household_weight", "region", "urban_rural", "household_size", "children_count",
                "equivalence_factor"]].equals(pop[["household_id", "household_weight", "region", "urban_rural", "household_size",
                                                   "children_count", "equivalence_factor"]])
    assert (new["baseline_consumption"] < pop["baseline_consumption"]).all()
    assert stats["non_poor_to_poor"] >= 1 and stats["poor_to_non_poor"] == 0 and stats["poor_after"] > stats["poor_before"]
    bp.validate_contract(new)


def test_dam_sans_g9_refus(pop):
    good = _menage_for(pop)
    with pytest.raises(ValueError, match="ne redonne pas"):
        sv.variant_dam_sans_g9(pop, good.assign(DAM=good["DAM"] * 1.1))
    with pytest.raises(ValueError, match="négatif"):
        sv.variant_dam_sans_g9(pop, good.assign(DAM_G9=-1.0))
    with pytest.raises(ValueError, match="<= 0"):
        sv.variant_dam_sans_g9(pop, good.assign(DAM_G9=good["DAM"]))
    with pytest.raises(ValueError, match="manquante"):
        sv.variant_dam_sans_g9(pop, good.assign(DAM_G9=float("nan")))
    with pytest.raises(ValueError, match="ne correspondent pas"):
        sv.variant_dam_sans_g9(pop, good.iloc[1:])


def test_dam_sans_g9_identifiants_numeriques_de_l_enquete(pop):
    num = pop.assign(household_id=[str(i + 1) for i in range(len(pop))])
    menage = _menage_for(num).assign(**{"N_ménage": lambda d: d["N_ménage"].astype(float)})
    new, _ = sv.variant_dam_sans_g9(num, menage)
    assert len(new) == len(num)


def test_build_variant_dam_sans_g9_ecrit(tmp_path, pop):
    src = tmp_path / "population.csv"
    shutil.copy(MOCK_POP, src)
    r = sv.build_variant("dam_sans_g9", src, tmp_path / "s", menage_loader=lambda: _menage_for(pop))
    meta = json.loads(r["metadata"].read_text(encoding="utf-8"))
    assert meta["variant"] == "dam_sans_g9" and "rejouer" in meta["note"]
    sim = pd.read_csv(MOCK_SIM, dtype={"household_id": str})
    new = pd.read_csv(r["csv"], dtype={"household_id": str})
    with pytest.raises(ValueError, match="baseline_consumption"):  # l'ancienne simulation n'est plus valide : il faut la rejouer
        ex.build_outputs(sim, new, None, 48000, "sample")
