"""Constantes de l'intégration « Bot Discord du homelab »."""
from datetime import timedelta

DOMAIN = "homelab_discord"
CONF_MACHINE = "machine"             # nom affiché dans Discord ({machine} dans les modèles du bot)
MACHINE_DEFAUT = "homeassistant"
MAX_MACHINE = 64                     # limite du bot
INTERVALLE = timedelta(seconds=60)   # lecture de l'état du bot
ACTION_ENVOYER = "envoyer"
