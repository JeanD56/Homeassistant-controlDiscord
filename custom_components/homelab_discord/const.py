"""Constantes de l'intégration « Bot Discord du homelab »."""
from datetime import timedelta

DOMAIN = "homelab_discord"
CONF_MACHINE = "machine"             # nom affiché dans Discord ({machine} dans les modèles du bot)
MACHINE_DEFAUT = "homeassistant"
MAX_MACHINE = 64                     # limite du bot
INTERVALLE = timedelta(seconds=60)   # lecture de l'état du bot
ACTION_ENVOYER = "envoyer"
# Appareils des messages Discord : une sous-entrée chacun.
SOUS_ENTREE_APPAREIL = "appareil"
CONF_ENTITE = "entite"               # entité affichée et commandée
CONF_MESURE = "mesure"               # capteur de la courbe (l'entité elle-même pour un capteur), ou absent
CONF_ACTIONS = "actions"             # commandes acceptées depuis Discord
COMMANDABLES = ["switch", "light", "fan", "input_boolean"]
# Composant « Ordinateur » : son capteur d'état se choisit comme un appareil, ses boutons et sa puissance sont retrouvés.
DOMAINE_ORDINATEUR = "ordinateur"
