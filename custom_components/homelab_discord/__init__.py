"""Intégration « Bot Discord du homelab » : envoie des notifications au bot et suit son état."""
from homeassistant.const import CONF_TOKEN, CONF_URL, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.typing import ConfigType

from .actions import enregistrer_actions, proposer_choix_du_bot
from .api import ClientBot
from .const import DOMAIN
from .coordinator import CoordinateurBot, EntreeBot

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
    return True


async def async_unload_entry(hass: HomeAssistant, entree: EntreeBot) -> bool:
    return await hass.config_entries.async_unload_platforms(entree, PLATFORMS)
