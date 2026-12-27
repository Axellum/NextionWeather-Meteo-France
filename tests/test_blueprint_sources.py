"""Le blueprint, lu avec les capteurs de Météo-France (avant et depuis HA 2026.12) et de Vigie.

Les modèles du blueprint sont rendus par jinja2 avec des états factices : pas besoin de Home
Assistant. Les mots que l'écran connaît sont lus dans le firmware, pour que les deux fichiers
ne se séparent pas.

Lancer : python -m pytest tests -q
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import jinja2
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from verifier_blueprint import BLUEPRINT, FIRMWARE, charger, parcourir  # noqa: E402

METEO, ALERTE = "weather.ville", "sensor.vigilance"


def actions(nom: str) -> dict:
    """Les données envoyées à l'action `nom` du firmware, telles qu'écrites dans le blueprint."""
    for _, valeur in parcourir(charger(BLUEPRINT)):
        if isinstance(valeur, dict) and str(valeur.get("action", "")).endswith(f"_{nom}"):
            return valeur["data"]
    raise AssertionError(f"action {nom} absente du blueprint")


def rendre(modele: str, etats: dict | None = None, attributs: dict | None = None, **variables) -> str:
    """Rend un modèle avec les fonctions de Home Assistant dont le blueprint se sert."""
    etats, attributs = etats or {}, attributs or {}
    env = jinja2.Environment(undefined=jinja2.StrictUndefined)

    def en_nombre(valeur, defaut=0.0):
        try:
            return float(valeur)
        except (TypeError, ValueError):
            return defaut

    env.filters["float"] = en_nombre
    env.globals.update(
        states=lambda e: etats.get(e, "unknown"),
        state_attr=lambda e, a: attributs.get(e, {}).get(a),
        has_value=lambda e: etats.get(e, "unknown") not in ("unknown", "unavailable"),
    )
    return env.from_string(modele).render(**variables).strip()


def globale(etat: str) -> str:
    return rendre(actions("maj_alerte_meteo_france")["globale"], {ALERTE: etat}, alertes=ALERTE)


def image_globale(mot: str) -> int:
    """L'image choisie par le firmware (34 = inconnue, 35 vert … 38 rouge)."""
    firmware = FIRMWARE.read_text(encoding="utf-8")
    images = dict(re.findall(r'globale == "(\w+)"\) glob = (\d+);', firmware))
    assert len(images) == 4, "le firmware ne se lit plus comme prévu"
    return int(images.get(mot, 34))


@pytest.mark.parametrize(
    ("etat", "image"),
    [
        # Météo-France avant HA 2026.12
        ("Vert", 35), ("Jaune", 36), ("Orange", 37), ("Rouge", 38),
        # Météo-France depuis HA 2026.12, et Vigie
        ("green", 35), ("yellow", 36), ("orange", 37), ("red", 38),
        # Rien de lisible : « inconnue », jamais « vert »
        ("unknown", 34), ("unavailable", 34), ("autre", 34),
    ],
)  # fmt: skip
def test_couleur_globale(etat: str, image: int) -> None:
    assert image_globale(globale(etat)) == image


def test_sans_capteur_de_vigilance() -> None:
    modele = actions("maj_alerte_meteo_france")["globale"]
    assert image_globale(rendre(modele, alertes=[])) == 34


@pytest.mark.parametrize("nom", ["maj_previsions_jours", "maj_previsions_heures"])
def test_condition_inconnue(nom: str) -> None:
    """Vigie donne `None` pour un temps qu'elle ne connaît pas : l'action le refuserait."""
    modele = actions(nom)["condition"]
    boucle = {"repeat": type("R", (), {"item": 0})}
    for prevision, attendu in [
        ({"condition": None}, "unknown"),
        ({}, "unknown"),
        ({"condition": "rainy"}, "rainy"),
    ]:
        assert rendre(modele, liste_jours=[prevision], liste_heures=[prevision], **boucle) == attendu


def test_indice_uv() -> None:
    """Le capteur choisi d'abord, sinon l'entité météo de Vigie, sinon -1 (icône inchangée)."""
    modele = actions("maj_actuel")["uv"]
    uv = {METEO: {"uv_index": 6.5}}

    def lu(etats, attributs, capteur, integration):
        entites = {integration: [METEO]}
        return float(
            rendre(modele, etats, attributs, meteo=METEO, indice_uv=capteur,
                   integration_entities=lambda nom: entites.get(nom, []))
        )  # fmt: skip

    assert lu({"sensor.uv": "3"}, uv, "sensor.uv", "vigie") == 3
    assert lu({}, uv, [], "vigie") == 6.5
    assert lu({}, {}, [], "vigie") == -1
    # Météo-France ne donne l'indice que par moments : l'icône resterait figée
    assert lu({}, uv, [], "meteo_france") == -1


@pytest.mark.parametrize("entree", ["alertes", "prochaine_pluie"])
def test_capteurs_proposes(entree: str) -> None:
    """La liste de choix propose les capteurs de Météo-France et ceux de Vigie."""
    champs = charger(BLUEPRINT)["blueprint"]["input"]["meteo_section"]["input"]
    filtres = champs[entree]["selector"]["entity"]["filter"]
    assert {f["integration"] for f in filtres} == {"meteo_france", "vigie"}
