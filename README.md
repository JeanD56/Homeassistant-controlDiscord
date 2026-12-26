# Bot Discord du homelab, pour Home Assistant

Intégration Home Assistant qui envoie des notifications à un bot Discord personnel et suit son état. Le bot est un programme à
part, non publié : sans lui, ou un service qui respecte l'[API attendue](#api-attendue-du-bot), l'intégration ne sert à rien.

- Action **Envoyer au bot Discord** (`homelab_discord.envoyer`) : salon, gravité, type de message, titre, texte. Les listes
  viennent du bot. Choisir un appareil remplit son nom, sa pièce, son état et son unité.
- Entité **Connexion à Discord** : allumée si le bot est connecté, éteinte sinon, indisponible s'il ne répond pas.

Home Assistant 2026.3 ou plus récent ; bot 1.2.0 ou plus récent.

## Installer avec HACS

[![Ouvrir dans HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=JeanD56&repository=Homeassistant-controlDiscord&category=integration)

1. HACS → menu ⋮ → **Dépôts personnalisés** : `https://github.com/JeanD56/Homeassistant-controlDiscord`, type **Intégration**.
2. Télécharger **Bot Discord du homelab**, puis redémarrer Home Assistant.
3. **Paramètres → Appareils et services → Ajouter une intégration → Bot Discord du homelab** : adresse du bot, jeton et nom
   affiché dans Discord. Rien n'est publié pendant la vérification.

HACS propose ensuite les nouvelles versions. Sans HACS : copier `custom_components/homelab_discord` dans
`<config>/custom_components/`.

## Utiliser

```yaml
action: homelab_discord.envoyer
data:
  entity_id: binary_sensor.porte_garage
  evenement: domotique_ouverture
  niveau: attention
```

Si le bot ne répond pas, l'action échoue et la notification est perdue : elle n'est pas renvoyée plus tard.

Un blueprint d'automatisation envoie en plus l'état d'avant :
[l'importer](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FJeanD56%2FHomeassistant-controlDiscord%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fhomelab%2Fnotifier_discord.yaml).
HACS ne l'installe pas.

## API attendue du bot

HTTP, en-tête `Authorization: Bearer <jeton>` ; `401` si le jeton est faux.

- `GET /api/v1/infos` → `{"api": 1, "pret": true, "salons": [{"type", "nom"}], "niveaux": […], "evenements": [{"evenement",
  "type", "libelle", "champs"}]}`
- `POST /notifier` avec `{"type", "machine", "message", "titre", "niveau", "detail", "evenement", "champs"}` → `202` acceptée,
  `400` refusée (`{"erreur": "…"}`), `503` file pleine.

## Développer

```sh
pip install -r tests/requirements.txt   # Python 3.14
python -m pytest
```

Les tests utilisent un vrai Home Assistant et un bot minimal (`tests/faux_bot.py`), ou le vrai code du bot avec
`BOT_CODE=<son dossier>`.

Publier une version : augmenter `version` dans `manifest.json` et fusionner dans `main`. La release est créée toute seule une
fois les contrôles passés.

## Licence

MIT, voir [LICENSE](LICENSE).
