"""Bot minimal, conforme à l'API décrite dans le README : remplace le vrai bot quand son code n'est pas disponible."""
import asyncio
import re
from types import SimpleNamespace

from aiohttp import web

TYPES = {"alertes": "alertes", "demarrages": "démarrages", "domotique": "domotique"}
CHAMPS = {"appareil": "nom", "piece": "pièce", "etat": "état", "ancien_etat": "état d'avant", "unite": "unité"}
EVENEMENTS = {nom: {"type": "domotique", "libelle": libelle, "champs": CHAMPS} for nom, libelle in (
    ("domotique_etat", "Changement d'état"), ("domotique_ouverture", "Porte ou fenêtre"),
    ("domotique_presence", "Présence ou mouvement"), ("domotique_mesure", "Mesure"),
    ("domotique_batterie", "Batterie faible"), ("domotique_securite", "Fuite, fumée ou intrusion"))}


def _texte(valeur):
    if isinstance(valeur, bool) or valeur is None:
        return "oui" if valeur else ""
    return str(valeur).strip()


class CommandeRefusee(Exception):
    pass


class Liaison:
    """WebSocket des appareils, avec les mêmes attributs que la liaison du vrai bot."""

    def __init__(self):
        self.appareils = {}
        self._ws = None
        self._reponse = None

    @property
    def situation(self):
        return "ouverte" if self._ws else "attente"

    async def route(self, requete):
        self._ws = ws = web.WebSocketResponse()
        await ws.prepare(requete)
        try:
            async for message in ws:
                self._recevoir(message.json())
        finally:
            if self._ws is ws:
                self._ws = None
        return ws

    @staticmethod
    def _lire_arret(appareil, d):
        appareil.arret_suivi, arret = "arret" in d, d.get("arret")
        appareil.arret = (arret["instant"], arret["resultat"]) if arret else None

    def _recevoir(self, d):
        if d["genre"] == "appareils":
            self.appareils = {a["id"]: SimpleNamespace(**{**a, "actions": tuple(a["actions"])}, points=[]) for a in d["appareils"]}
            for a in d["appareils"]:
                self._lire_arret(self.appareils[a["id"]], a)
        elif d["genre"] == "etat":
            vars(self.appareils[d["appareil"]]).update(etat=d["etat"], depuis=d["depuis"], mesure=d["mesure"])
            self._lire_arret(self.appareils[d["appareil"]], d)
        elif d["genre"] == "historique":
            self.appareils[d["appareil"]].points = d["points"]
        elif d["genre"] == "resultat" and d["id"] == "1":
            self._reponse.set_result(d)

    async def fermer(self, _app):
        if self._ws:
            await self._ws.close()

    async def commander(self, ident, action, auteur):
        if ident not in self.appareils or action not in self.appareils[ident].actions:
            raise CommandeRefusee("commande inconnue")
        self._reponse = asyncio.get_running_loop().create_future()
        await self._ws.send_json({"genre": "commande", "id": "1", "appareil": ident, "action": action, "auteur": auteur})
        async with asyncio.timeout(5):
            reponse = await self._reponse
        if not reponse["reussi"]:
            raise CommandeRefusee(reponse["erreur"])


def creer_app(file, jeton, est_pret, liaison):
    def refus(requete):
        if requete.headers.get("Authorization") != f"Bearer {jeton}":
            return web.json_response({"erreur": "jeton invalide"}, status=401)
        return None

    async def infos(requete):
        return refus(requete) or web.json_response({
            "api": 1, "pret": est_pret(), "niveaux": ["info", "attention", "critique", "debug"],
            "salons": [{"type": t, "nom": nom} for t, nom in TYPES.items()],
            "evenements": [{"evenement": nom, **e} for nom, e in EVENEMENTS.items()]})

    async def notifier(requete):
        if reponse := refus(requete):
            return reponse
        corps = await requete.json()
        if corps["type"] not in TYPES or not all(re.fullmatch("[a-z][a-z0-9_]*", nom) for nom in corps["champs"]):
            return web.json_response({"erreur": "type ou nom de champ invalide"}, status=400)
        if file.full():
            return web.json_response({"erreur": "file pleine"}, status=503)
        file.put_nowait({**corps, "titre": corps["titre"] or None,
                         "champs": {nom: _texte(v) for nom, v in corps["champs"].items()}})
        return web.json_response({"accepte": True}, status=202)

    async def appareils(requete):
        return refus(requete) or await liaison.route(requete)

    app = web.Application()
    app.on_shutdown.append(liaison.fermer)
    app.router.add_get("/api/v1/infos", infos)
    app.router.add_get("/api/v1/liaison", appareils)
    app.router.add_post("/notifier", notifier)
    return app
