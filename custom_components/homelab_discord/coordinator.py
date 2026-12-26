"""Lecture périodique de l'état et du catalogue du bot."""
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import ClientBot, ErreurBot, JetonRefuse
from .const import DOMAIN, INTERVALLE

_LOGGER = logging.getLogger(__name__)

type EntreeBot = ConfigEntry[CoordinateurBot]


class CoordinateurBot(DataUpdateCoordinator[dict[str, Any]]):
    """`data` = réponse de GET /api/v1/infos. `client` sert aussi à l'envoi."""

    config_entry: EntreeBot

    def __init__(self, hass: HomeAssistant, entree: EntreeBot, client: ClientBot) -> None:
        super().__init__(hass, _LOGGER, config_entry=entree, name=DOMAIN, update_interval=INTERVALLE)
        self.client = client

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            return await self.client.infos()
        except JetonRefuse as err:
            raise ConfigEntryAuthFailed(str(err)) from err   # Home Assistant redemande le jeton
        except ErreurBot as err:
            raise UpdateFailed(str(err)) from err
