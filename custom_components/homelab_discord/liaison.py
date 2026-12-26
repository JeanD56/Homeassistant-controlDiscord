"""Liaison permanente avec le bot (WebSocket /api/v1/liaison, ouvert d'ici) : états des appareils choisis, et leurs commandes.

Un appareil = une sous-entrée de la configuration. Seuls ceux-là sont annoncés au bot, et une commande n'est exécutée que si
l'appareil et l'action y figurent : le bot ne peut rien demander d'autre à Home Assistant.
"""
import asyncio
from collections.abc import Callable, Mapping
from datetime import timedelta
import logging
import math
import time
from typing import Any

import aiohttp

from homeassistant.components.recorder import get_instance, history
from homeassistant.config_entries import ConfigSubentry
from homeassistant.const import ATTR_ENTITY_ID, ATTR_UNIT_OF_MEASUREMENT, SERVICE_TURN_OFF, SERVICE_TURN_ON, STATE_UNAVAILABLE
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback, split_entity_id
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from .api import BotIncompatible, ErreurBot
from .const import CONF_ACTIONS, CONF_ENTITE, CONF_MESURE, SOUS_ENTREE_APPAREIL
from .coordinator import EntreeBot
from .entites import piece_de

_LOGGER = logging.getLogger(__name__)

ATTENTE_MIN = 5
ATTENTE_MAX = 60
ATTENTE_INCOMPATIBLE = 600    # bot sans liaison : attendre sa mise à jour
DELAI_COMMANDE = 8            # moins que le délai du bot, pour qu'il reçoive l'échec
PERIODE = timedelta(hours=25)
SERVICES = {"allumer": SERVICE_TURN_ON, "eteindre": SERVICE_TURN_OFF}


def _valeur(etat: State | None) -> float | None:
    try:
        valeur = float(etat.state) if etat else math.nan
    except ValueError:
        return None
    return valeur if math.isfinite(valeur) else None


class Liaison:
    def __init__(self, hass: HomeAssistant, entree: EntreeBot) -> None:
        self._hass = hass
        self._entree = entree
        self._envois: asyncio.Queue[dict[str, Any]] | None = None   # None : liaison fermée
        self._unites: dict[str, str] = {}
        self._desabonner: Callable[[], None] = lambda: None

    # --- Connexion ---

    async def tourner(self) -> None:
        """Tâche de fond de l'entrée : se reconnecte jusqu'à son annulation."""
        attente, signale = ATTENTE_MIN, False
        while True:
            try:
                async with await self._entree.runtime_data.client.liaison() as ws:
                    attente, signale = ATTENTE_MIN, False
                    await self._echanger(ws)
            except BotIncompatible:
                if not signale:
                    _LOGGER.info("Ce bot ne gère pas les messages d'appareils : version 1.3.0 ou plus récente nécessaire")
                signale, attente = True, ATTENTE_INCOMPATIBLE
            except (ErreurBot, aiohttp.ClientError, ConnectionError) as err:   # jeton refusé : le coordinateur le redemande
                _LOGGER.debug("Liaison avec le bot impossible : %s", err)
            except Exception:
                _LOGGER.exception("Erreur inattendue dans la liaison avec le bot")
            await asyncio.sleep(attente)
            attente = max(attente, min(attente * 2, ATTENTE_MAX))

    async def _echanger(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        self._envois = asyncio.Queue()
        envoi = self._tache(self._envoyer(ws, self._envois))
        self.annoncer()
        try:
            async for message in ws:
                if message.type is not aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    demande = message.json()
                except ValueError:
                    continue
                if isinstance(demande, dict) and demande.get("genre") == "commande":
                    # À part : une commande lente ne retarde pas les suivantes.
                    self._tache(self._repondre(demande, self._envois))
        finally:
            self._envois = None
            self._desabonner()
            self._desabonner = lambda: None
            envoi.cancel()

    def _tache(self, coroutine) -> asyncio.Task:
        return self._entree.async_create_background_task(self._hass, coroutine, "homelab_discord liaison")

    @staticmethod
    async def _envoyer(ws: aiohttp.ClientWebSocketResponse, envois: asyncio.Queue[dict[str, Any]]) -> None:
        try:
            while True:
                await ws.send_json(await envois.get())
        except ConnectionError:   # la boucle de lecture se termine aussi et reconnecte
            pass

    # --- États ---

    def _sous_entrees(self) -> dict[str, ConfigSubentry]:
        return {i: s for i, s in self._entree.subentries.items() if s.subentry_type == SOUS_ENTREE_APPAREIL}

    @callback
    def annoncer(self) -> None:
        """Envoie la liste complète des appareils, puis leur historique, et suit leurs changements."""
        if self._envois is None:
            return
        self._desabonner()
        appareils = self._sous_entrees()
        self._unites = {i: self._unite(s.data) for i, s in appareils.items()}
        self._envois.put_nowait({"genre": "appareils", "appareils": [{
            "id": i,
            "nom": s.title,
            "piece": piece_de(self._hass, s.data[CONF_ENTITE]),
            "sorte": split_entity_id(s.data[CONF_ENTITE])[0],
            "unite": self._unites[i],
            "actions": s.data[CONF_ACTIONS],
            **self._etat(s.data),
        } for i, s in appareils.items()]})
        entites = {e for s in appareils.values() for e in (s.data[CONF_ENTITE], s.data.get(CONF_MESURE)) if e}
        self._desabonner = async_track_state_change_event(self._hass, entites, self._change)
        self._tache(self._historiques(appareils, self._envois))

    def _unite(self, donnees: Mapping[str, Any]) -> str:
        if not (mesure := donnees.get(CONF_MESURE)):
            return ""
        etat = self._hass.states.get(mesure)
        unite = etat.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if etat else None
        if unite is None and (entite := er.async_get(self._hass).async_get(mesure)):
            unite = entite.unit_of_measurement
        return unite or ""

    def _etat(self, donnees: Mapping[str, Any]) -> dict[str, Any]:
        etat = self._hass.states.get(donnees[CONF_ENTITE])
        mesure = donnees.get(CONF_MESURE)
        return {
            "etat": etat.state if etat else STATE_UNAVAILABLE,
            "depuis": etat.last_changed_timestamp if etat else None,
            "mesure": _valeur(self._hass.states.get(mesure)) if mesure else None,
            "instant": time.time(),
        }

    @callback
    def _change(self, evenement: Event[EventStateChangedData]) -> None:
        for i, s in self._sous_entrees().items():
            if evenement.data["entity_id"] not in (s.data[CONF_ENTITE], s.data.get(CONF_MESURE)):
                continue
            if self._unite(s.data) != self._unites.get(i):   # capteur prêt après nous, ou unité changée
                self.annoncer()
                return
            self._envois.put_nowait({"genre": "etat", "appareil": i, **self._etat(s.data)})

    async def _historiques(self, appareils: dict[str, ConfigSubentry], envois: asyncio.Queue[dict[str, Any]]) -> None:
        """Mesures des dernières 24 heures, une par minute au plus, si l'historique de Home Assistant est actif."""
        if "recorder" not in self._hass.config.components:
            return
        for i, s in appareils.items():
            if mesure := s.data.get(CONF_MESURE):
                points = await get_instance(self._hass).async_add_executor_job(self._lire_historique, mesure)
                envois.put_nowait({"genre": "historique", "appareil": i, "points": points})

    def _lire_historique(self, entite: str) -> list[tuple[float, float | None]]:
        etats = history.state_changes_during_period(
            self._hass, dt_util.utcnow() - PERIODE, entity_id=entite, no_attributes=True).get(entite, [])
        par_minute = {int(e.last_updated_timestamp // 60): (e.last_updated_timestamp, _valeur(e)) for e in etats}
        return list(par_minute.values())

    # --- Commandes ---

    async def _repondre(self, demande: dict[str, Any], envois: asyncio.Queue[dict[str, Any]]) -> None:
        erreur = ""
        try:
            async with asyncio.timeout(DELAI_COMMANDE):
                await self._executer(demande)
        except TimeoutError:
            erreur = "L'appareil n'a pas répondu à temps."
        except HomeAssistantError as err:
            erreur = str(err) or type(err).__name__
        except Exception:
            _LOGGER.exception("Commande venue de Discord en échec")
            erreur = "Erreur dans Home Assistant (voir son journal)."
        envois.put_nowait({"genre": "resultat", "id": demande.get("id"), "reussi": not erreur, "erreur": erreur})

    async def _executer(self, demande: dict[str, Any]) -> None:
        sous_entree = self._sous_entrees().get(str(demande.get("appareil")))
        action = demande.get("action")
        if sous_entree is None or action not in sous_entree.data[CONF_ACTIONS] or action not in SERVICES:
            raise HomeAssistantError("Home Assistant n'autorise pas cette commande.")
        entite = sous_entree.data[CONF_ENTITE]
        etat = self._hass.states.get(entite)
        if etat is None or etat.state == STATE_UNAVAILABLE:
            raise HomeAssistantError("Cet appareil est indisponible.")
        _LOGGER.info("Commande venue de Discord : %s %s, demandée par %r", action, entite, demande.get("auteur"))
        await self._hass.services.async_call(split_entity_id(entite)[0], SERVICES[action], {ATTR_ENTITY_ID: entite},
                                             blocking=True)
