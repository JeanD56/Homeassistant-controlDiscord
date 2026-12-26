"""Configuration depuis l'interface : ajout, modification, et nouveau jeton quand le bot refuse l'ancien."""
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .api import BotIncompatible, ClientBot, ErreurBot, JetonRefuse, normaliser_adresse
from .const import CONF_MACHINE, DOMAIN, MACHINE_DEFAUT, MAX_MACHINE

EXEMPLE = {"exemple": "http://192.168.1.10:8790"}   # les traductions ne doivent pas contenir d'adresse
SECRET = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="off"))
SCHEMA_JETON = vol.Schema({vol.Required(CONF_TOKEN): SECRET})
SCHEMA = vol.Schema({
    vol.Required(CONF_URL): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
    vol.Required(CONF_TOKEN): SECRET,
    vol.Required(CONF_MACHINE, default=MACHINE_DEFAUT): TextSelector(),
})
# Modification : le jeton n'est jamais réaffiché ; vide, l'ancien est gardé.
SCHEMA_MODIFICATION = SCHEMA.extend({vol.Optional(CONF_TOKEN): SECRET})


class ConfigurationBot(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _verifier(self, saisie: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
        """(données à enregistrer, erreurs par champ). Appelle le bot sans rien publier dans Discord."""
        donnees = {**saisie, CONF_TOKEN: saisie[CONF_TOKEN].strip(), CONF_MACHINE: saisie[CONF_MACHINE].strip()}
        if not 1 <= len(donnees[CONF_MACHINE]) <= MAX_MACHINE:
            return donnees, {CONF_MACHINE: "nom_invalide"}
        try:
            donnees[CONF_URL] = normaliser_adresse(saisie[CONF_URL])
        except ValueError:
            return donnees, {CONF_URL: "adresse_invalide"}
        client = ClientBot(async_get_clientsession(self.hass), donnees[CONF_URL], donnees[CONF_TOKEN])
        try:
            await client.infos()
        except JetonRefuse:
            return donnees, {CONF_TOKEN: "jeton_refuse"}
        except BotIncompatible:
            return donnees, {"base": "bot_incompatible"}
        except ErreurBot:
            return donnees, {"base": "injoignable"}
        return donnees, {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        erreurs: dict[str, str] = {}
        if user_input is not None:
            donnees, erreurs = await self._verifier(user_input)
            if not erreurs:
                return self.async_create_entry(title="Bot Discord", data=donnees)
            user_input = {k: v for k, v in user_input.items() if k != CONF_TOKEN}
        return self.async_show_form(step_id="user", errors=erreurs, description_placeholders=EXEMPLE,
                                    data_schema=self.add_suggested_values_to_schema(SCHEMA, user_input))

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entree = self._get_reconfigure_entry()
        erreurs: dict[str, str] = {}
        if user_input is not None:
            donnees, erreurs = await self._verifier({CONF_TOKEN: entree.data[CONF_TOKEN], **user_input})
            if not erreurs:
                return self.async_update_reload_and_abort(entree, data=donnees)
        proposes = {k: v for k, v in (user_input or entree.data).items() if k != CONF_TOKEN}
        return self.async_show_form(step_id="reconfigure", errors=erreurs, description_placeholders=EXEMPLE,
                                    data_schema=self.add_suggested_values_to_schema(SCHEMA_MODIFICATION, proposes))

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entree = self._get_reauth_entry()
        erreurs: dict[str, str] = {}
        if user_input is not None:
            donnees, erreurs = await self._verifier({**entree.data, **user_input})
            if not erreurs:
                return self.async_update_reload_and_abort(entree, data=donnees)
        return self.async_show_form(step_id="reauth_confirm", data_schema=SCHEMA_JETON, errors=erreurs)
