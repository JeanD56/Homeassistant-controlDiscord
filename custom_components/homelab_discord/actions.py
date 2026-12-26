"""Action homelab_discord.envoyer : mêmes champs que POST /notifier, plus « entity_id » qui remplit les champs domotiques."""
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, ATTR_UNIT_OF_MEASUREMENT
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service import async_set_service_schema
from homeassistant.loader import async_get_integration
from homeassistant.util.yaml import load_yaml_dict

from .api import ErreurBot, JetonRefuse, NotificationRefusee
from .const import ACTION_ENVOYER, CONF_MACHINE, DOMAIN

# Salons, gravités et événements ne sont pas vérifiés ici : le bot fait foi et explique ses refus.
SCHEMA = vol.Schema({
    vol.Optional("message", default=""): cv.string,
    vol.Optional(ATTR_ENTITY_ID): cv.entity_id,
    vol.Optional("type", default="domotique"): cv.string,
    vol.Optional("evenement", default=""): cv.string,
    vol.Optional("niveau", default="info"): cv.string,
    vol.Optional("detail", default=1): vol.All(vol.Coerce(int), vol.Range(min=1, max=5)),
    vol.Optional("titre", default=""): cv.string,
    vol.Optional("champs", default=dict): dict,
})


@callback
def _champs_de_l_entite(hass: HomeAssistant, entity_id: str) -> dict[str, str]:
    """Appareil, pièce, état et unité : les champs des événements « domotique_* » du bot."""
    etat = hass.states.get(entity_id)
    if etat is None:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="entite_inconnue",
                                     translation_placeholders={"entite": entity_id})
    piece = None
    if (entite := er.async_get(hass).async_get(entity_id)) is not None:
        piece = entite.area_id
        if piece is None and entite.device_id and (appareil := dr.async_get(hass).async_get(entite.device_id)):
            piece = appareil.area_id
    zone = ar.async_get(hass).async_get_area(piece) if piece else None
    return {
        "appareil": etat.name,
        "piece": zone.name if zone else "",
        "etat": etat.state,
        "unite": etat.attributes.get(ATTR_UNIT_OF_MEASUREMENT) or "",
    }


@callback
def _notification(hass: HomeAssistant, machine: str, donnees: dict[str, Any]) -> dict[str, Any]:
    """Corps de POST /notifier."""
    champs = donnees["champs"]
    message = donnees["message"].strip()
    evenement = donnees["evenement"]
    if entity_id := donnees.get(ATTR_ENTITY_ID):
        champs = {**_champs_de_l_entite(hass, entity_id), **champs}   # un champ écrit à la main l'emporte
        message = message or f"{champs['appareil']} : {champs['etat']} {champs['unite']}".strip()
        if not evenement and donnees["type"] == "domotique":
            evenement = "domotique_etat"
    if not message:
        raise ServiceValidationError(translation_domain=DOMAIN, translation_key="message_absent")
    return {
        "type": donnees["type"],
        "machine": machine,
        "message": message,
        "titre": donnees["titre"],
        "niveau": donnees["niveau"],
        "detail": donnees["detail"],
        "evenement": evenement or None,
        # Un modèle peut rendre une liste ou une date : le bot n'accepte que textes, nombres et booléens.
        "champs": {str(nom): v if v is None or isinstance(v, (str, int, float)) else str(v) for nom, v in champs.items()},
    }


@callback
def enregistrer_actions(hass: HomeAssistant) -> None:
    async def envoyer(appel: ServiceCall) -> None:
        entrees = hass.config_entries.async_entries(DOMAIN)
        if not entrees or entrees[0].state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="bot_non_connecte")
        entree = entrees[0]
        notification = _notification(hass, entree.data[CONF_MACHINE], appel.data)
        try:
            await entree.runtime_data.client.notifier(notification)
        except NotificationRefusee as err:
            raise ServiceValidationError(translation_domain=DOMAIN, translation_key="notification_refusee",
                                         translation_placeholders={"erreur": str(err)}) from err
        except ErreurBot as err:
            if isinstance(err, JetonRefuse):
                entree.async_start_reauth(hass)
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="envoi_impossible",
                                     translation_placeholders={"erreur": str(err)}) from err

    hass.services.async_register(DOMAIN, ACTION_ENVOYER, envoyer, schema=SCHEMA)


async def proposer_choix_du_bot(hass: HomeAssistant, infos: dict[str, Any]) -> None:
    """Remplace, dans l'éditeur d'actions, les listes de services.yaml par les salons et événements annoncés par le bot."""
    integration = await async_get_integration(hass, DOMAIN)
    fichier = str(integration.file_path / "services.yaml")
    description = (await hass.async_add_executor_job(load_yaml_dict, fichier))[ACTION_ENVOYER]
    noms = {salon["type"]: salon["nom"] for salon in infos["salons"]}
    champs = description["fields"]
    champs["type"]["selector"]["select"]["options"] = [
        {"value": type_, "label": nom} for type_, nom in noms.items()]
    champs["evenement"]["selector"]["select"]["options"] = [
        {"value": e["evenement"], "label": f"{e['libelle']} ({noms.get(e['type'], e['type'])})"}
        for e in sorted(infos["evenements"], key=lambda e: e["type"] != "domotique")]
    async_set_service_schema(hass, DOMAIN, ACTION_ENVOYER, description)
