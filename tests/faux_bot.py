"""Bot minimal, conforme à l'API décrite dans le README : remplace le vrai bot quand son code n'est pas disponible."""
import re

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


def creer_app(file, jeton, est_pret):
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

    app = web.Application()
    app.router.add_get("/api/v1/infos", infos)
    app.router.add_post("/notifier", notifier)
    return app
