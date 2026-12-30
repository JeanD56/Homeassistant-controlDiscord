"""Configuration depuis l'interface : ajout, modification, nouveau jeton quand le bot refuse l'ancien, et choix des appareils
que les messages Discord peuvent montrer et commander."""
from collections.abc import Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, ConfigSubentryFlow, SubentryFlowResult
from homeassistant.const import CONF_TOKEN, CONF_URL
from homeassistant.core import callback, split_entity_id
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    EntitySelector,
    EntitySelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import BotIncompatible, ClientBot, ErreurBot, JetonRefuse, normaliser_adresse
from .const import (
    COMMANDABLES,
    CONF_ACTIONS,
    CONF_ENTITE,
    CONF_MACHINE,
    CONF_MESURE,
    DOMAIN,
    DOMAINE_ORDINATEUR,
    MACHINE_DEFAUT,
    MAX_MACHINE,
    SOUS_ENTREE_APPAREIL,
)
from .entites import nom_appareil, ordinateur_de, puissance_de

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

SCHEMA_ENTITE = vol.Schema({
    vol.Required(CONF_ENTITE): EntitySelector(EntitySelectorConfig(filter=[
        {"domain": [*COMMANDABLES, "sensor"]}, {"domain": "button", "integration": DOMAINE_ORDINATEUR}])),
})
SCHEMA_ORDINATEUR = vol.Schema({
    vol.Required(CONF_ACTIONS, default=["allumer", "eteindre"]): SelectSelector(SelectSelectorConfig(
        options=["allumer", "eteindre"], multiple=True, mode=SelectSelectorMode.LIST, translation_key="actions")),
})
SCHEMA_APPAREIL = vol.Schema({
    vol.Optional(CONF_MESURE): EntitySelector(EntitySelectorConfig(domain="sensor", device_class="power")),
}).extend(SCHEMA_ORDINATEUR.schema)


class ConfigurationBot(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        return {SOUS_ENTREE_APPAREIL: ChoixAppareil}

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


class ChoixAppareil(ConfigSubentryFlow):
    """Un appareil visible dans la page du bot : l'entité, puis son capteur de puissance et les commandes acceptées."""

    _entite: str

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        erreurs: dict[str, str] = {}
        if user_input is not None:
            self._entite = user_input[CONF_ENTITE]
            if ordinateur := ordinateur_de(self.hass, self._entite):   # un de ses boutons a pu être choisi
                self._entite = ordinateur.etat
            if any(s.unique_id == self._entite for s in self._get_entry().subentries.values()):
                erreurs[CONF_ENTITE] = "deja_choisi"
            elif ordinateur:
                return await self.async_step_ordinateur()
            elif split_entity_id(self._entite)[0] == "sensor":   # rien à commander ; le capteur est sa propre mesure
                return self._creer({CONF_MESURE: self._entite, CONF_ACTIONS: []})
            else:
                return await self.async_step_commandes()
        return self.async_show_form(step_id="user", errors=erreurs,
                                    data_schema=self.add_suggested_values_to_schema(SCHEMA_ENTITE, user_input))

    async def async_step_commandes(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if user_input is not None:
            return self._creer(user_input)
        return self.async_show_form(step_id="commandes", description_placeholders={"nom": self._nom()},
                                    data_schema=self.add_suggested_values_to_schema(
                                        SCHEMA_APPAREIL, {CONF_MESURE: puissance_de(self.hass, self._entite)}))

    async def async_step_ordinateur(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if user_input is not None:
            return self._creer(user_input)
        return self.async_show_form(step_id="ordinateur", description_placeholders={"nom": self._nom()},
                                    data_schema=SCHEMA_ORDINATEUR)

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        sous_entree = self._get_reconfigure_subentry()
        self._entite = sous_entree.data[CONF_ENTITE]
        if CONF_MESURE not in sous_entree.data and ordinateur_de(self.hass, self._entite):
            return await self.async_step_modifier_ordinateur()
        if split_entity_id(self._entite)[0] == "sensor":
            return self.async_abort(reason="capteur_sans_reglage")
        if user_input is not None:
            return self.async_update_and_abort(self._get_entry(), sous_entree, title=self._nom(),
                                               data={CONF_ENTITE: self._entite, **user_input})
        return self.async_show_form(step_id="reconfigure", description_placeholders={"nom": self._nom()},
                                    data_schema=self.add_suggested_values_to_schema(SCHEMA_APPAREIL, sous_entree.data))

    async def async_step_modifier_ordinateur(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        sous_entree = self._get_reconfigure_subentry()
        if user_input is not None:
            return self.async_update_and_abort(self._get_entry(), sous_entree, title=self._nom(),
                                               data={CONF_ENTITE: self._entite, **user_input})
        return self.async_show_form(step_id="modifier_ordinateur", description_placeholders={"nom": self._nom()},
                                    data_schema=self.add_suggested_values_to_schema(SCHEMA_ORDINATEUR, sous_entree.data))

    def _nom(self) -> str:
        if ordinateur_de(self.hass, self._entite):
            return nom_appareil(self.hass, self._entite)   # « JEAN-PC », et non « JEAN-PC État »
        etat = self.hass.states.get(self._entite)
        return etat.name if etat else self._entite

    def _creer(self, reglages: dict[str, Any]) -> SubentryFlowResult:
        return self.async_create_entry(title=self._nom(), data={CONF_ENTITE: self._entite, **reglages}, unique_id=self._entite)
