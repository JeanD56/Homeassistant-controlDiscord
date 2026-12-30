"""Liaison permanente avec le bot (WebSocket /api/v1/liaison, ouvert d'ici) : états des appareils choisis, et leurs commandes.

Un appareil = une sous-entrée de la configuration. Seuls ceux-là sont annoncés au bot, et une commande n'est exécutée que si
l'appareil et l'action y figurent : le bot ne peut rien demander d'autre à Home Assistant.
"""
import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
import math
import time
from typing import Any

import aiohttp

from homeassistant.components.recorder import get_instance, history
from homeassistant.config_entries import ConfigSubentry
from homeassistant.components.button import DOMAIN as BOUTON, SERVICE_PRESS
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_UNIT_OF_MEASUREMENT,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback, split_entity_id
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from .api import BotIncompatible, ErreurBot
from .const import CONF_ACTIONS, CONF_ENTITE, CONF_MESURE, DOMAINE_ORDINATEUR, SOUS_ENTREE_APPAREIL
from .coordinator import EntreeBot
from .entites import ordinateur_de, piece_de

_LOGGER = logging.getLogger(__name__)

ATTENTE_MIN = 5
ATTENTE_MAX = 60
ATTENTE_INCOMPATIBLE = 600    # bot sans liaison : attendre sa mise à jour
DELAI_COMMANDE = 8            # moins que le délai du bot, pour qu'il reçoive l'échec
DELAI_ORDINATEUR = 35         # l'ordinateur accepte l'arrêt en 25 s au plus ; le bot attend 40 s
PERIODE = timedelta(hours=25)
SERVICES = {"allumer": SERVICE_TURN_ON, "eteindre": SERVICE_TURN_OFF}
ETATS_ORDINATEUR = {"allume": STATE_ON, "eteint": STATE_OFF}   # « ne_repond_pas » est transmis tel quel
RESULTATS_ARRET = ("reussi", "annule", "refuse", "trop_long", "injoignable")


@dataclass(frozen=True)
class Cible:
    """Ce qu'une sous-entrée montre et commande, relu à chaque usage dans les registres pour un ordinateur."""

    sorte: str
    etat: str                                   # entité de l'état
    mesure: str | None
    commandes: dict[str, tuple[str, str, str]]   # action -> (domaine, service, entité)


def _valeur(etat: State | None) -> float | None:
    try:
        valeur = float(etat.state) if etat else math.nan
    except ValueError:
        return None
    return valeur if math.isfinite(valeur) else None


def _instant(valeur: Any) -> float | None:
    if isinstance(valeur, str):
        valeur = dt_util.parse_datetime(valeur)
    return valeur.timestamp() if isinstance(valeur, datetime) else None


def _arret(etat: State | None) -> dict[str, Any]:
    """{"arret": …} si l'ordinateur suit ses arrêts (attributs d'« Ordinateur » 0.4.0) ; {} sinon : le bot s'en passe."""
    if etat is None or "arret_demande" not in etat.attributes:
        return {}
    if (instant := _instant(etat.attributes["arret_demande"])) is not None:
        return {"arret": {"instant": instant, "resultat": None}}
    resultat, instant = etat.attributes.get("dernier_arret"), _instant(etat.attributes.get("dernier_arret_le"))
    if resultat not in RESULTATS_ARRET or instant is None:
        return {"arret": None}
    return {"arret": {"instant": instant, "resultat": resultat}}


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
        oublier_registre = self._hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, self._registre_change)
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
            oublier_registre()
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

    def _cible(self, donnees: Mapping[str, Any]) -> Cible:
        entite, permises = donnees[CONF_ENTITE], donnees[CONF_ACTIONS]
        # Un capteur d'état choisi comme simple capteur (versions 1.0 et 1.1) a une mesure : il le reste.
        if CONF_MESURE not in donnees and (pc := ordinateur_de(self._hass, entite)):
            return Cible(DOMAINE_ORDINATEUR, pc.etat, pc.puissance,
                         {a: (BOUTON, SERVICE_PRESS, b) for a, b in pc.boutons.items() if a in permises})
        domaine = split_entity_id(entite)[0]
        return Cible(domaine, entite, donnees.get(CONF_MESURE),
                     {} if domaine == "sensor" else {a: (domaine, SERVICES[a], entite) for a in permises if a in SERVICES})

    @callback
    def annoncer(self) -> None:
        """Envoie la liste complète des appareils, puis leur historique, et suit leurs changements."""
        if self._envois is None:
            return
        self._desabonner()
        appareils = self._sous_entrees()
        cibles = {i: self._cible(s.data) for i, s in appareils.items()}
        self._unites = {i: self._unite(c) for i, c in cibles.items()}
        self._envois.put_nowait({"genre": "appareils", "appareils": [{
            "id": i,
            "nom": s.title,
            "piece": piece_de(self._hass, s.data[CONF_ENTITE]),
            "sorte": cibles[i].sorte,
            "unite": self._unites[i],
            "actions": list(cibles[i].commandes),
            **self._etat(cibles[i]),
        } for i, s in appareils.items()]})
        entites = {e for c in cibles.values() for e in (c.etat, c.mesure) if e}
        self._desabonner = async_track_state_change_event(self._hass, entites, self._change)
        self._tache(self._historiques(cibles, self._envois))

    @callback
    def _registre_change(self, evenement: Event[er.EventEntityRegistryUpdatedData]) -> None:
        """Ordinateur renommé, ajouté, ou prise ajoutée après coup : ses entités ont changé."""
        entite = er.async_get(self._hass).async_get(evenement.data["entity_id"])
        if entite is not None and entite.platform == DOMAINE_ORDINATEUR:
            self.annoncer()

    def _unite(self, cible: Cible) -> str:
        if not (mesure := cible.mesure):
            return ""
        etat = self._hass.states.get(mesure)
        unite = etat.attributes.get(ATTR_UNIT_OF_MEASUREMENT) if etat else None
        if unite is None and (entite := er.async_get(self._hass).async_get(mesure)):
            unite = entite.unit_of_measurement
        return unite or ""

    def _etat(self, cible: Cible) -> dict[str, Any]:
        etat, mesure = self._hass.states.get(cible.etat), cible.mesure
        valeur = etat.state if etat else STATE_UNAVAILABLE
        pc = cible.sorte == DOMAINE_ORDINATEUR
        return {
            "etat": ETATS_ORDINATEUR.get(valeur, valeur) if pc else valeur,
            **(_arret(etat) if pc else {}),
            "depuis": etat.last_changed_timestamp if etat else None,
            "mesure": _valeur(self._hass.states.get(mesure)) if mesure else None,
            "instant": time.time(),
        }

    @callback
    def _change(self, evenement: Event[EventStateChangedData]) -> None:
        for i, s in self._sous_entrees().items():
            cible = self._cible(s.data)
            if evenement.data["entity_id"] not in (cible.etat, cible.mesure):
                continue
            if self._unite(cible) != self._unites.get(i):   # capteur prêt après nous, ou unité changée
                self.annoncer()
                return
            self._envois.put_nowait({"genre": "etat", "appareil": i, **self._etat(cible)})

    async def _historiques(self, cibles: dict[str, Cible], envois: asyncio.Queue[dict[str, Any]]) -> None:
        """Mesures des dernières 24 heures, une par minute au plus, si l'historique de Home Assistant est actif."""
        if "recorder" not in self._hass.config.components:
            return
        for i, cible in cibles.items():
            if mesure := cible.mesure:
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
        sous_entree = self._sous_entrees().get(str(demande.get("appareil")))
        cible = self._cible(sous_entree.data) if sous_entree else None
        pc = cible is not None and cible.sorte == DOMAINE_ORDINATEUR
        try:
            async with asyncio.timeout(DELAI_ORDINATEUR if pc else DELAI_COMMANDE):
                await self._executer(demande, cible)
        except TimeoutError:
            erreur = "L'appareil n'a pas répondu à temps."
        except HomeAssistantError as err:
            erreur = str(err) or type(err).__name__
        except Exception:
            _LOGGER.exception("Commande venue de Discord en échec")
            erreur = "Erreur dans Home Assistant (voir son journal)."
        envois.put_nowait({"genre": "resultat", "id": demande.get("id"), "reussi": not erreur, "erreur": erreur})

    async def _executer(self, demande: dict[str, Any], cible: Cible | None) -> None:
        action = demande.get("action")
        if cible is None or action not in cible.commandes:
            raise HomeAssistantError("Home Assistant n'autorise pas cette commande.")
        domaine, service, entite = cible.commandes[action]
        for e in {cible.etat, entite}:
            if (etat := self._hass.states.get(e)) is None or etat.state == STATE_UNAVAILABLE:
                raise HomeAssistantError("Cet appareil est indisponible.")
        _LOGGER.info("Commande venue de Discord : %s %s, demandée par %r", action, entite, demande.get("auteur"))
        await self._hass.services.async_call(domaine, service, {ATTR_ENTITY_ID: entite}, blocking=True)
