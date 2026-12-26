"""Client de l'API du bot (contrat : README, « API attendue du bot »). Ne dépend pas de Home Assistant."""
import asyncio
from typing import Any

import aiohttp
from yarl import URL

VERSION_API = 1
DELAI = aiohttp.ClientTimeout(total=10)


class ErreurBot(Exception):
    """Échec d'un appel au bot."""


class BotInjoignable(ErreurBot):
    """Pas de réponse, ou réponse incompréhensible."""


class JetonRefuse(ErreurBot):
    """401 : jeton absent ou faux."""


class BotIncompatible(ErreurBot):
    """Le bot ne connaît pas cette API (trop ancien) ou en parle une autre version."""


class NotificationRefusee(ErreurBot):
    """400 : le bot explique ce qui ne va pas dans la notification."""


def normaliser_adresse(texte: str) -> str:
    """« http://hote:port » à partir de l'adresse saisie (chemin retiré : « …/notifier » est accepté). ValueError sinon."""
    url = URL(texte.strip())
    if url.scheme not in ("http", "https") or not url.host:
        raise ValueError("adresse invalide")
    return str(url.origin())


class ClientBot:
    """Appels HTTP au bot, avec le jeton des expéditeurs (NOTIFIER_TOKEN)."""

    def __init__(self, session: aiohttp.ClientSession, adresse: str, jeton: str) -> None:
        self._session = session
        self._adresse = URL(adresse)
        self._entetes = {"Authorization": f"Bearer {jeton}"}

    async def _appel(self, methode: str, chemin: str, corps: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
        try:
            async with self._session.request(methode, self._adresse.with_path(chemin), json=corps, headers=self._entetes,
                                             timeout=DELAI, allow_redirects=False) as reponse:
                if reponse.status == 401:
                    raise JetonRefuse("jeton refusé par le bot")
                if reponse.status == 404:
                    raise BotIncompatible(f"{chemin} inconnu du bot : version trop ancienne")
                donnees = await reponse.json()
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as err:
            raise BotInjoignable(f"pas de réponse du bot ({type(err).__name__})") from err
        if not isinstance(donnees, dict):
            raise BotInjoignable("réponse du bot incompréhensible")
        return reponse.status, donnees

    async def liaison(self) -> aiohttp.ClientWebSocketResponse:
        """WebSocket ouvert avec le bot (voir liaison.py)."""
        try:
            async with asyncio.timeout(DELAI.total):
                return await self._session.ws_connect(self._adresse.with_path("/api/v1/liaison"), headers=self._entetes,
                                                      heartbeat=30)
        except aiohttp.WSServerHandshakeError as err:
            if err.status == 401:
                raise JetonRefuse("jeton refusé par le bot") from err
            if err.status == 404:
                raise BotIncompatible("liaison inconnue du bot : version trop ancienne") from err
            raise BotInjoignable(f"réponse {err.status} du bot") from err
        except (aiohttp.ClientError, TimeoutError) as err:
            raise BotInjoignable(f"pas de réponse du bot ({type(err).__name__})") from err

    async def infos(self) -> dict[str, Any]:
        """État du bot, salons, gravités et événements connus."""
        statut, donnees = await self._appel("GET", "/api/v1/infos")
        if statut != 200:
            raise BotInjoignable(f"réponse {statut} du bot")
        if donnees.get("api") != VERSION_API:
            raise BotIncompatible(f"version {donnees.get('api')} de l'API, {VERSION_API} attendue")
        return donnees

    async def notifier(self, notification: dict[str, Any]) -> None:
        """Remet une notification au bot, qui la publie (ou l'écarte selon ses seuils)."""
        statut, donnees = await self._appel("POST", "/notifier", notification)
        if statut == 400:
            raise NotificationRefusee(str(donnees.get("erreur", "notification refusée")))
        if statut != 202:
            raise BotInjoignable(f"réponse {statut} du bot : {donnees.get('erreur', '')}")
