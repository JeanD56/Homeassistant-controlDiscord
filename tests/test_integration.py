"""Intégration homelab_discord : configuration, action, état, blueprint."""
import json
import re
import shutil
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER, ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_get_all_descriptions
from homeassistant.setup import async_setup_component

from conftest import JETON, RACINE, TYPES, catalogue
from custom_components.homelab_discord.api import normaliser_adresse
from custom_components.homelab_discord.const import DOMAIN

BLUEPRINT = RACINE / "blueprints" / "automation" / "homelab" / "notifier_discord.yaml"
DOSSIER = RACINE / "custom_components" / DOMAIN
CAPTEUR = "binary_sensor.bot_discord_discord_connection"


@pytest.fixture
async def entree(hass, bot):
    return await ajouter(hass, bot)


async def ajouter(hass, bot):
    r = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data={"url": bot.adresse, "token": JETON, "machine": "homeassistant"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    return r["result"]


async def envoyer(hass, **donnees):
    await hass.services.async_call(DOMAIN, "envoyer", donnees, blocking=True)


async def relire(hass, entree):
    """La lecture périodique, sans attendre une minute."""
    await entree.runtime_data.async_refresh()
    await hass.async_block_till_done()


# --- Configuration -----------------------------------------------------------------------------------------------------

async def test_ajout(hass, bot):
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert r["type"] is FlowResultType.FORM

    async def saisir(**kw):
        return await hass.config_entries.flow.async_configure(
            r["flow_id"], {"url": bot.adresse + "/notifier", "token": JETON, "machine": "maison", **kw})

    assert (await saisir(url="192.168.1.10:8790"))["errors"] == {"url": "adresse_invalide"}
    assert (await saisir(token="faux"))["errors"] == {"token": "jeton_refuse"}
    assert (await saisir(machine=" "))["errors"] == {"machine": "nom_invalide"}
    assert (await saisir(url="http://127.0.0.1:1"))["errors"] == {"base": "injoignable"}
    fini = await saisir(token=f" {JETON}\n")
    assert fini["type"] is FlowResultType.CREATE_ENTRY
    assert fini["data"] == {"url": bot.adresse, "token": JETON, "machine": "maison"}
    assert bot.file.empty()   # la vérification ne publie rien
    await hass.async_block_till_done()

    encore = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert encore["reason"] == "single_instance_allowed"


async def test_bot_trop_ancien(hass, bot):
    with patch("custom_components.homelab_discord.api.VERSION_API", 2):
        r = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}, data={"url": bot.adresse, "token": JETON, "machine": "m"})
    assert r["errors"] == {"base": "bot_incompatible"}


async def test_modification_garde_le_jeton(hass, bot, entree):
    r = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entree.entry_id})
    assert JETON not in str(r["data_schema"].schema)
    r = await hass.config_entries.flow.async_configure(r["flow_id"], {"url": bot.adresse, "machine": "nouveau"})
    assert r["reason"] == "reconfigure_successful"
    assert entree.data == {"url": bot.adresse, "token": JETON, "machine": "nouveau"}
    await hass.async_block_till_done()


async def test_jeton_change(hass, bot, entree):
    await bot.arreter()
    bot.jeton = "k" * 40
    await bot.demarrer()
    with pytest.raises(HomeAssistantError):
        await envoyer(hass, message="m")
    await hass.async_block_till_done()
    (flux,) = hass.config_entries.flow.async_progress()
    assert flux["step_id"] == "reauth_confirm"
    r = await hass.config_entries.flow.async_configure(flux["flow_id"], {"token": "k" * 40})
    assert r["reason"] == "reauth_successful"
    await hass.async_block_till_done()
    await envoyer(hass, message="m")
    assert bot.recu()["message"] == "m"


def test_adresse():
    assert normaliser_adresse(" http://pi:8790/notifier ") == "http://pi:8790"
    for faux in ("", "pi:8790", "ftp://pi", "http://"):
        with pytest.raises(ValueError):
            normaliser_adresse(faux)


# --- Action ------------------------------------------------------------------------------------------------------------

async def test_envoi_simple(hass, bot, entree):
    await envoyer(hass, message="bonjour")
    n = bot.recu()
    assert (n["type"], n["machine"], n["message"], n["niveau"], n["detail"], n["evenement"], n["champs"]) == (
        "domotique", "homeassistant", "bonjour", "info", 1, None, {})


async def test_envoi_complet(hass, bot, entree):
    await envoyer(hass, type="alertes", message="m", titre="T", niveau="critique", detail="2", evenement="futur",
                  champs={"a": 1, "b": True, "c": ["x"]})
    n = bot.recu()
    assert (n["type"], n["titre"], n["niveau"], n["detail"], n["evenement"]) == ("alertes", "T", "critique", 2, "futur")
    assert n["champs"] == {"a": "1", "b": "oui", "c": "['x']"}


async def test_envoi_d_un_appareil(hass, bot, entree):
    registre = er.async_get(hass)
    e = registre.async_get_or_create("sensor", "test", "1", suggested_object_id="temp")
    registre.async_update_entity(e.entity_id, area_id=ar.async_get(hass).async_create("Bureau").id)
    hass.states.async_set(e.entity_id, "27.5", {"friendly_name": "Température", "unit_of_measurement": "°C"})
    await envoyer(hass, entity_id=e.entity_id, champs={"ancien_etat": "26"})
    n = bot.recu()
    assert (n["message"], n["evenement"]) == ("Température : 27.5 °C", "domotique_etat")
    assert n["champs"] == {"appareil": "Température", "piece": "Bureau", "etat": "27.5", "unite": "°C",
                           "ancien_etat": "26"}


async def test_refus(hass, bot, entree):
    for donnees in ({}, {"entity_id": "light.absente"}, {"message": "m", "type": "inconnu"},
                    {"message": "m", "champs": {"Nom Faux": 1}}):
        with pytest.raises(ServiceValidationError):
            await envoyer(hass, **donnees)
    assert bot.file.empty()


async def test_bot_eteint_ou_plein(hass, bot, entree):
    for _ in range(3):
        await envoyer(hass, message="m")
    with pytest.raises(HomeAssistantError):
        await envoyer(hass, message="de trop")
    await bot.arreter()
    with pytest.raises(HomeAssistantError):
        await envoyer(hass, message="m")
    await bot.demarrer()


async def test_action_sans_configuration(hass):
    assert await async_setup_component(hass, DOMAIN, {})
    with pytest.raises(ServiceValidationError):
        await envoyer(hass, message="m")


async def test_listes_annoncees_par_le_bot(hass, bot, entree):
    champs = (await async_get_all_descriptions(hass))[DOMAIN]["envoyer"]["fields"]
    assert [o["value"] for o in champs["type"]["selector"]["select"]["options"]] == list(TYPES)
    evenements = champs["evenement"]["selector"]["select"]["options"]
    assert {o["value"] for o in evenements} == set(catalogue.EVENEMENTS)
    assert evenements[0] == {"value": "domotique_etat", "label": "Changement d'état (domotique)"}

    nouveau = {**catalogue.EVENEMENTS, "nouveau": catalogue.EVENEMENTS["domotique_etat"]}
    with patch.object(catalogue, "EVENEMENTS", nouveau):   # bot mis à jour pendant que Home Assistant tourne
        await relire(hass, entree)
    champs = (await async_get_all_descriptions(hass))[DOMAIN]["envoyer"]["fields"]
    assert "nouveau" in {o["value"] for o in champs["evenement"]["selector"]["select"]["options"]}


# --- État --------------------------------------------------------------------------------------------------------------

async def test_etat(hass, bot, entree):
    assert hass.states.get(CAPTEUR).state == "on"
    bot.pret = False
    await relire(hass, entree)
    assert hass.states.get(CAPTEUR).state == "off"
    await bot.arreter()
    await relire(hass, entree)
    assert hass.states.get(CAPTEUR).state == "unavailable"
    await bot.demarrer()


async def test_bot_eteint_au_demarrage(hass, bot, entree):
    await bot.arreter()
    await hass.config_entries.async_reload(entree.entry_id)
    assert entree.state is ConfigEntryState.SETUP_RETRY   # Home Assistant réessaie tout seul
    with pytest.raises(ServiceValidationError):
        await envoyer(hass, message="m")
    await bot.demarrer()
    await hass.config_entries.async_reload(entree.entry_id)
    assert entree.state is ConfigEntryState.LOADED
    await envoyer(hass, message="m")
    assert bot.recu()["message"] == "m"
    assert await hass.config_entries.async_remove(entree.entry_id)


# --- Blueprint et fichiers ---------------------------------------------------------------------------------------------

async def test_blueprint(hass, bot, entree):
    plans = Path(hass.config.path("blueprints", "automation", "homelab"))
    plans.mkdir(parents=True)
    shutil.copy(BLUEPRINT, plans)
    hass.states.async_set("binary_sensor.porte", "off", {"friendly_name": "Porte"})
    assert await async_setup_component(hass, "automation", {"automation": {"alias": "a", "use_blueprint": {
        "path": "homelab/notifier_discord.yaml", "input": {
            "declencheurs": [{"trigger": "state", "entity_id": "binary_sensor.porte"}],
            "evenement": "domotique_ouverture", "detail": 2}}}})
    await hass.async_block_till_done()
    hass.states.async_set("binary_sensor.porte", "on", {"friendly_name": "Porte"})
    await hass.async_block_till_done()
    n = bot.recu()
    assert (n["evenement"], n["message"], n["detail"]) == ("domotique_ouverture", "Porte : on", 2)
    assert n["champs"] == {"appareil": "Porte", "piece": "", "etat": "on", "ancien_etat": "off", "unite": ""}


def test_blueprint_accorde_au_bot():
    blueprint = BLUEPRINT.read_text(encoding="utf-8")
    proposes = set(re.findall(r"value: (domotique_\w+)", blueprint))
    assert proposes == {e for e in catalogue.EVENEMENTS if e.startswith("domotique_")}
    envoyes = set(re.findall(r'^ {8}(\w+): "\{\{', blueprint.split("      champs:")[1], re.M))
    for nom in proposes:
        assert set(catalogue.EVENEMENTS[nom]["champs"]) == envoyes


def _cles(objet, prefixe=""):
    if not isinstance(objet, dict):
        return {prefixe}
    return {c for nom, v in objet.items() for c in _cles(v, f"{prefixe}/{nom}")}


def test_traductions_completes():
    fr, en = (json.loads((DOSSIER / "translations" / f"{l}.json").read_text(encoding="utf-8")) for l in ("fr", "en"))
    assert _cles(fr) == _cles(en)
    code = "".join(p.read_text(encoding="utf-8") for p in DOSSIER.glob("*.py"))
    assert set(re.findall(r'translation_key="(\w+)"', code)) <= set(fr["exceptions"]) | set(fr["selector"]) | {"connexion_discord"}
