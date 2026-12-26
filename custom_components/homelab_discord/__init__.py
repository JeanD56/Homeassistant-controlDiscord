"""Intégration « Bot Discord du homelab » : envoie des notifications au bot, suit son état, et lui confie les appareils choisis
(état, courbe et commandes dans un message Discord : liaison.py)."""
from homeassistant.config_entries import SIGNAL_CONFIG_ENTRY_CHANGED, ConfigEntry, ConfigEntryChange, ConfigSubentryDataWithId
from homeassistant.const import CONF_TOKEN, CONF_URL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.typing import ConfigType

from .actions import enregistrer_actions, proposer_choix_du_bot
from .api import ClientBot
from .const import DOMAIN
from .coordinator import CoordinateurBot, EntreeBot
from .liaison import Liaison

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.BINARY_SENSOR]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """L'action existe même si le bot est éteint : les automatisations restent valides."""
    enregistrer_actions(hass)
    return True


async def async_setup_entry(hass: HomeAssistant, entree: EntreeBot) -> bool:
    client = ClientBot(async_get_clientsession(hass), entree.data[CONF_URL], entree.data[CONF_TOKEN])
    coordinateur = CoordinateurBot(hass, entree, client)
    await coordinateur.async_config_entry_first_refresh()
    entree.runtime_data = coordinateur

    # Listes de l'action : relues du bot, donc à jour après une nouvelle version de celui-ci.
    await proposer_choix_du_bot(hass, coordinateur.data)
    connus = coordinateur.data["evenements"]

    @callback
    def catalogue_change() -> None:
        nonlocal connus
        if coordinateur.data["evenements"] != connus:
            connus = coordinateur.data["evenements"]
            entree.async_create_task(hass, proposer_choix_du_bot(hass, coordinateur.data))

    entree.async_on_unload(coordinateur.async_add_listener(catalogue_change))
    await hass.config_entries.async_forward_entry_setups(entree, PLATFORMS)

    liaison = Liaison(hass, entree)

    def appareils() -> list[ConfigSubentryDataWithId]:   # copie : Home Assistant modifie les sous-entrées sur place
        return [s.as_dict() for s in entree.subentries.values()]

    annonces = appareils()

    @callback
    def entree_modifiee(changement: ConfigEntryChange, modifiee: ConfigEntry) -> None:
        nonlocal annonces
        if modifiee.entry_id == entree.entry_id and appareils() != annonces:
            annonces = appareils()
            liaison.annoncer()

    entree.async_on_unload(async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, entree_modifiee))
    entree.async_create_background_task(hass, liaison.tourner(), "homelab_discord liaison")
    return True


async def async_unload_entry(hass: HomeAssistant, entree: EntreeBot) -> bool:
    return await hass.config_entries.async_unload_platforms(entree, PLATFORMS)
