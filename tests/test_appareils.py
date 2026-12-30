"""Appareils confiés au bot : choix dans la configuration, liaison, commandes acceptées ou refusées, historique."""
import asyncio
from unittest.mock import patch

import pytest
from homeassistant.components.recorder import get_instance
from homeassistant.config_entries import SOURCE_RECONFIGURE, SOURCE_USER, ConfigSubentry
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.recorder import async_initialize_recorder
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.homelab_discord import liaison as liaison_ha
from conftest import CommandeRefusee, Liaison, ORDINATEURS
from test_integration import ajouter

pytestmark = pytest.mark.skipif(Liaison is None, reason="ce bot ne gère pas les appareils (avant 1.3.0)")
PRISE, WATTS = "switch.prise", "sensor.prise_puissance"


async def jusqu_a(condition):
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


@pytest.fixture
async def entree(hass, bot):
    """Prise avec capteur de puissance sur le même appareil ; ses commandes changent l'état."""
    hass.appels = []

    async def commuter(appel):
        hass.appels.append((appel.service, appel.data["entity_id"]))
        hass.states.async_set(PRISE, appel.service.removeprefix("turn_"), {"friendly_name": "Prise du bureau"})
    for service in ("turn_on", "turn_off"):
        hass.services.async_register("switch", service, commuter)
    e = await ajouter(hass, bot)
    appareil = dr.async_get(hass).async_get_or_create(config_entry_id=e.entry_id, identifiers={("test", "prise")})
    for domaine, objet, classe in (("switch", "prise", None), ("sensor", "prise_puissance", "power")):
        er.async_get(hass).async_get_or_create(domaine, "test", objet, suggested_object_id=objet, device_id=appareil.id,
                                               original_device_class=classe)
    hass.states.async_set(PRISE, "on", {"friendly_name": "Prise du bureau"})
    hass.states.async_set(WATTS, "142.5", {"unit_of_measurement": "W", "device_class": "power"})
    await jusqu_a(lambda: bot.liaison.situation == "ouverte")
    return e


async def choisir(hass, entree, entite=PRISE, **reglages):
    flux = hass.config_entries.subentries
    r = await flux.async_init((entree.entry_id, "appareil"), context={"source": SOURCE_USER})
    r = await flux.async_configure(r["flow_id"], {"entite": entite})
    if r["type"] is FlowResultType.FORM and r["step_id"] == "commandes":
        proposes = {str(c): (c.description or {}).get("suggested_value") for c in r["data_schema"].schema}
        assert proposes["mesure"] == WATTS   # trouvé sur le même appareil
        r = await flux.async_configure(r["flow_id"], {"mesure": WATTS, "actions": ["allumer", "eteindre"], **reglages})
    await hass.async_block_till_done()
    return r


def ordinateur(hass, prise=True):
    """Entités du composant « Ordinateur », sans son code : c'est leur forme dans le registre qui compte."""
    registre = er.async_get(hass)
    appareil = dr.async_get(hass).async_get_or_create(config_entry_id=hass.config_entries.async_entries("homelab_discord")[0].entry_id,
                                                      identifiers={("ordinateur", "x")}, name="JEAN-PC")
    ids = {}
    for domaine, cle in [("sensor", "etat"), ("button", "allumer"), ("button", "eteindre")] + [("sensor", "puissance")] * prise:
        ids[cle] = registre.async_get_or_create(domaine, "ordinateur", f"x_{cle}", translation_key=cle, device_id=appareil.id,
                                                suggested_object_id=f"jean_pc_{cle}",
                                                original_device_class="power" if cle == "puissance" else None).entity_id
    hass.states.async_set(ids["etat"], "allume", {"friendly_name": "JEAN-PC État"})
    for bouton in ("allumer", "eteindre"):
        hass.states.async_set(ids[bouton], "unknown")
    if prise:
        hass.states.async_set(ids["puissance"], "87", {"unit_of_measurement": "W"})
    return ids


async def choisir_ordinateur(hass, entree, entite, actions=("allumer", "eteindre")):
    flux = hass.config_entries.subentries
    r = await flux.async_init((entree.entry_id, "appareil"), context={"source": SOURCE_USER})
    r = await flux.async_configure(r["flow_id"], {"entite": entite})
    if r["type"] is FlowResultType.FORM and not r["errors"]:
        assert (r["step_id"], r["description_placeholders"]) == ("ordinateur", {"nom": "JEAN-PC"})
        r = await flux.async_configure(r["flow_id"], {"actions": list(actions)})
    await hass.async_block_till_done()
    return r


async def commander(bot, ident, action):
    await bot.liaison.commander(ident, action, {"id": "1", "nom": "test"})


async def test_appareil_annonce_commande_et_suivi(hass, bot, entree):
    assert (await choisir(hass, entree))["type"] is FlowResultType.CREATE_ENTRY
    await jusqu_a(lambda: bot.liaison.appareils)
    [a] = bot.liaison.appareils.values()
    assert (a.nom, a.sorte, a.unite, a.etat, a.mesure) == ("Prise du bureau", "switch", "W", "on", 142.5)
    assert a.actions == ("allumer", "eteindre")

    await commander(bot, a.id, "eteindre")
    assert hass.appels == [("turn_off", PRISE)]
    await jusqu_a(lambda: a.etat == "off")
    hass.states.async_set(WATTS, "0", {"unit_of_measurement": "W"})
    await jusqu_a(lambda: a.mesure == 0)
    hass.states.async_set(WATTS, "unavailable", {"unit_of_measurement": "W"})
    await jusqu_a(lambda: a.mesure is None)

    assert (await choisir(hass, entree))["errors"] == {"entite": "deja_choisi"}


async def test_commandes_refusees(hass, bot, entree):
    await choisir(hass, entree, actions=["eteindre"])
    await jusqu_a(lambda: bot.liaison.appareils)
    [a] = bot.liaison.appareils.values()
    assert a.actions == ("eteindre",)
    a.actions = ("allumer", "eteindre")   # un bot qui se tromperait : Home Assistant vérifie de son côté
    with pytest.raises(CommandeRefusee, match="n'autorise pas"):
        await commander(bot, a.id, "allumer")
    assert hass.appels == []

    with patch.object(type(hass.services), "async_call", side_effect=HomeAssistantError("prise en panne")):
        with pytest.raises(CommandeRefusee, match="prise en panne"):
            await commander(bot, a.id, "eteindre")
    hass.states.async_set(PRISE, "unavailable")
    with pytest.raises(CommandeRefusee, match="indisponible"):
        await commander(bot, a.id, "eteindre")


async def test_modifier_puis_retirer(hass, bot, entree):
    await choisir(hass, entree)
    await jusqu_a(lambda: bot.liaison.appareils)
    [ident] = bot.liaison.appareils
    flux = hass.config_entries.subentries
    r = await flux.async_init((entree.entry_id, "appareil"), context={"source": SOURCE_RECONFIGURE, "subentry_id": ident})
    r = await flux.async_configure(r["flow_id"], {"actions": []})
    assert r["reason"] == "reconfigure_successful"
    await jusqu_a(lambda: bot.liaison.appareils[ident].actions == ())
    assert bot.liaison.appareils[ident].unite == ""   # capteur de puissance retiré
    hass.config_entries.async_remove_subentry(entree, ident)
    await jusqu_a(lambda: not bot.liaison.appareils)
    with pytest.raises(CommandeRefusee):
        await commander(bot, ident, "eteindre")


async def test_capteur_et_unite_tardive(hass, bot, entree):
    hass.states.async_set("sensor.temp", "unavailable", {"friendly_name": "Température"})
    assert (await choisir(hass, entree, "sensor.temp"))["type"] is FlowResultType.CREATE_ENTRY
    await jusqu_a(lambda: bot.liaison.appareils)
    hass.states.async_set("sensor.temp", "20.8", {"unit_of_measurement": "°C"})
    await jusqu_a(lambda: [(a.unite, a.mesure) for a in bot.liaison.appareils.values()] == [("°C", 20.8)])


async def test_reconnexion(hass, bot, entree):
    await choisir(hass, entree)
    await jusqu_a(lambda: bot.liaison.appareils)
    with patch.object(liaison_ha, "ATTENTE_MIN", 0.05):
        await bot.arreter()
        await jusqu_a(lambda: bot.liaison.situation == "attente")
        bot.liaison.appareils = {}
        await hass.config_entries.async_reload(entree.entry_id)   # essai pendant la panne
        await bot.demarrer()
        await hass.config_entries.async_reload(entree.entry_id)
        await jusqu_a(lambda: bot.liaison.appareils)
    assert await hass.config_entries.async_unload(entree.entry_id)
    await jusqu_a(lambda: bot.liaison.situation == "attente")   # intégration retirée : liaison fermée


@pytest.fixture
async def historique(hass, tmp_path):
    """Enregistreur de Home Assistant, à démarrer avant toute intégration."""
    async_initialize_recorder(hass)
    assert await async_setup_component(hass, "recorder", {"recorder": {"db_url": f"sqlite:///{tmp_path}/h.db"}})
    await hass.async_block_till_done()


async def test_historique(hass, historique, bot, entree):
    for i, valeur in enumerate(("10", "20", "unavailable", "30")):
        t = dt_util.utcnow().timestamp() - 3600 + i * 300
        hass.states.async_set("sensor.hist", valeur, {"unit_of_measurement": "W"}, timestamp=t)
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()
    await choisir(hass, entree, "sensor.hist")
    await jusqu_a(lambda: any(len(a.points) > 3 for a in bot.liaison.appareils.values()))
    [a] = bot.liaison.appareils.values()
    assert [v for _, v in a.points][:4] == [10, 20, None, 30]


@pytest.mark.parametrize("choisie", ["etat", "eteindre"])
async def test_ordinateur(hass, bot, entree, choisie):
    ids, appuis = ordinateur(hass), []
    hass.services.async_register("button", "press", lambda appel: appuis.append(appel.data["entity_id"]))
    r = await choisir_ordinateur(hass, entree, ids[choisie])
    assert (r["title"], r["data"]) == ("JEAN-PC", {"entite": ids["etat"], "actions": ["allumer", "eteindre"]})
    await jusqu_a(lambda: bot.liaison.appareils)
    [a] = bot.liaison.appareils.values()
    assert (a.nom, a.sorte, a.etat, a.unite, a.mesure, a.actions) == ("JEAN-PC", "ordinateur", "on", "W", 87, ("allumer", "eteindre"))
    for etat, attendu in (("ne_repond_pas", "ne_repond_pas"), ("eteint", "off"), ("allume", "on")):
        hass.states.async_set(ids["etat"], etat)
        await jusqu_a(lambda: a.etat == attendu)
    await commander(bot, a.id, "eteindre")
    await commander(bot, a.id, "allumer")
    assert appuis == [ids["eteindre"], ids["allumer"]]
    assert hass.appels == []   # jamais la prise
    assert (await choisir_ordinateur(hass, entree, ids["allumer"]))["errors"] == {"entite": "deja_choisi"}


async def test_ordinateur_commandes_et_modification(hass, bot, entree):
    ids = ordinateur(hass, prise=False)
    hass.services.async_register("button", "press", lambda appel: None)
    await choisir_ordinateur(hass, entree, ids["etat"], ["allumer"])
    await jusqu_a(lambda: bot.liaison.appareils)
    [ident] = bot.liaison.appareils
    assert (bot.liaison.appareils[ident].actions, bot.liaison.appareils[ident].unite) == (("allumer",), "")
    bot.liaison.appareils[ident].actions = ("allumer", "eteindre")
    with pytest.raises(CommandeRefusee, match="n'autorise pas"):
        await commander(bot, ident, "eteindre")

    flux = hass.config_entries.subentries
    r = await flux.async_init((entree.entry_id, "appareil"), context={"source": SOURCE_RECONFIGURE, "subentry_id": ident})
    assert r["step_id"] == "modifier_ordinateur"
    r = await flux.async_configure(r["flow_id"], {"actions": ["eteindre"]})
    assert r["reason"] == "reconfigure_successful"
    await jusqu_a(lambda: bot.liaison.appareils[ident].actions == ("eteindre",))

    er.async_get(hass).async_update_entity(ids["etat"], new_entity_id="sensor.autre_nom")   # renommé, puis prise ajoutée
    hass.states.async_set("sensor.autre_nom", "eteint")
    with patch.object(type(hass.services), "async_call", side_effect=HomeAssistantError("ordinateur injoignable")):
        with pytest.raises(CommandeRefusee):
            await commander(bot, ident, "eteindre")


@pytest.mark.skipif(not ORDINATEURS, reason="ce bot ne suit pas les arrêts d'ordinateurs (avant 1.5.0)")
async def test_ordinateur_arret_suivi(hass, bot, entree):
    ids = ordinateur(hass)
    await choisir_ordinateur(hass, entree, ids["etat"])
    await jusqu_a(lambda: bot.liaison.appareils)
    [a] = bot.liaison.appareils.values()
    assert not a.arret_suivi   # « Ordinateur » 0.3.0 : pas d'attribut
    rien = {"arret_demande": None, "dernier_arret": None, "dernier_arret_le": None}
    fini = {"dernier_arret": "annule", "dernier_arret_le": "2026-12-30T21:00:00+00:00"}
    for attributs, attendu in ((rien, None), (fini | {"arret_demande": "2026-12-30T21:05:00+00:00"}, (1798664700, None)),
                               (rien | fini, (1798664400, "annule")), (rien | fini | {"dernier_arret": "futur"}, None)):
        hass.states.async_set(ids["etat"], "allume", attributs)
        await jusqu_a(lambda: a.arret_suivi and a.arret == attendu)


async def test_capteur_d_etat_deja_choisi_reste_un_capteur(hass, bot, entree):
    ids = ordinateur(hass)
    hass.config_entries.async_add_subentry(entree, ConfigSubentry(
        data={"entite": ids["etat"], "mesure": ids["etat"], "actions": []}, subentry_type="appareil", title="État", unique_id=ids["etat"]))
    await jusqu_a(lambda: bot.liaison.appareils)
    [a] = bot.liaison.appareils.values()
    assert (a.sorte, a.etat, a.actions) == ("sensor", "allume", ())
