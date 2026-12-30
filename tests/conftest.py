"""Home Assistant de test, relié à un bot local (HTTP sur 127.0.0.1).

Par défaut : tests/faux_bot.py. Avec BOT_CODE=<dossier du code du bot> : le vrai bot, sans Discord. Le dépôt du bot lance ces
mêmes tests ainsi, pour que les deux restent d'accord.
"""
import asyncio
import os
import sys
from pathlib import Path

import pytest
from aiohttp.test_utils import TestServer
from homeassistant import bootstrap, loader
from homeassistant.config_entries import ConfigEntries
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.setup import async_setup_component

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

if BOT_CODE := os.environ.get("BOT_CODE"):
    sys.path.insert(0, BOT_CODE)
    import bot as code_bot
    import modeles as catalogue   # EVENEMENTS
    from notifications import TYPES
    try:
        from liaison import CommandeRefusee, Liaison
        from panneaux_discord import Panneaux
    except ModuleNotFoundError as err:
        if err.name not in ("liaison", "panneaux_discord"):
            raise
        CommandeRefusee = Liaison = None   # bot 1.2 : sans appareils
else:
    import faux_bot as catalogue
    from faux_bot import TYPES, CommandeRefusee, Liaison

ORDINATEURS = not BOT_CODE or hasattr(Liaison, "_noter_demande")   # bot 1.5
JETON = "j" * 40


@pytest.fixture
async def hass(tmp_path):
    """Cœur de Home Assistant dans un dossier vide, avec custom_components/ de ce dépôt."""
    (tmp_path / "custom_components").symlink_to(RACINE / "custom_components")
    h = HomeAssistant(str(tmp_path))
    h.config.skip_pip = True
    loader.async_setup(h)
    h.config_entries = ConfigEntries(h, {})
    await bootstrap.async_load_base_functionality(h)
    assert await async_setup_component(h, "network", {})   # toujours chargé par Home Assistant, avant les intégrations
    h.set_state(CoreState.running)
    yield h
    await h.async_stop(force=True)


class FauxBot:
    def __init__(self, dossier):
        self.dossier = dossier
        self.liaison = Liaison() if Liaison else None
        self.file = asyncio.Queue(maxsize=3)
        self.pret = True
        self.jeton = JETON
        self.serveur = None
        self.port = None

    def _app(self):
        if not BOT_CODE:
            return catalogue.creer_app(self.file, self.jeton, lambda: self.pret, self.liaison)
        etat = code_bot.Etat()
        etat.est_pret = lambda: self.pret
        if Liaison is None:
            return code_bot.creer_app(self.file, self.jeton, etat)
        return code_bot.creer_app(self.file, self.jeton, etat, panneaux=Panneaux(str(self.dossier / "panneaux.json"), self.liaison))

    async def demarrer(self):
        self.serveur = TestServer(self._app(), port=self.port or 0)
        await self.serveur.start_server()
        self.port = self.serveur.port

    async def arreter(self):
        await self.serveur.close()

    @property
    def adresse(self):
        return f"http://127.0.0.1:{self.port}"

    def recu(self):
        assert self.file.qsize() == 1
        return self.file.get_nowait()


@pytest.fixture
async def bot(tmp_path):
    b = FauxBot(tmp_path)
    await b.demarrer()
    yield b
    await b.arreter()
