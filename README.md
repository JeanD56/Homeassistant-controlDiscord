# Bot Discord du homelab, pour Home Assistant

Intégration Home Assistant qui envoie des notifications à un bot Discord personnel et suit son état. Le bot est un programme à
part, non publié : sans lui, ou un service qui respecte l'[API attendue](#api-attendue-du-bot), l'intégration ne sert à rien.

- Action **Envoyer au bot Discord** (`homelab_discord.envoyer`) : salon, gravité, type de message, titre, texte. Les listes
  viennent du bot. Choisir un appareil remplit son nom, sa pièce, son état et son unité.
- Entité **Connexion à Discord** : allumée si le bot est connecté, éteinte sinon, indisponible s'il ne répond pas.
- **Appareils** choisis un par un : le bot peut montrer leur état et leur puissance dans un message Discord tenu à jour, avec des
  boutons pour les allumer et les éteindre.

Home Assistant 2026.3 ou plus récent ; bot 1.2.0 ou plus récent (1.3.0 pour les appareils, 1.5.0 pour les ordinateurs).

## Installer

Home Assistant 2026.11 ou plus récent :

1. **Paramètres → Marketplace**, puis l'ajout par lien (en haut à droite) : `https://github.com/JeanD56/Homeassistant-controlDiscord`.
2. Installer **Bot Discord du homelab**, redémarrer Home Assistant, puis suivre l'étape 3 ci-dessous.

Les nouvelles versions apparaissent dans **Paramètres → Mises à jour** ; redémarrer après chacune. Ce qui venait de HACS y est repris.

Versions plus anciennes, avec HACS :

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
Ni le Marketplace ni HACS ne l'installent.

### Appareils

**Paramètres → Appareils et services → Bot Discord du homelab → Ajouter un appareil** : l'entité, son capteur de puissance s'il
existe, et les commandes acceptées. Le message Discord (salon, contenu, qui peut appuyer) se règle ensuite dans la page du bot.

- Home Assistant ouvre la liaison : le bot n'a ni son adresse ni un jeton d'accès.
- Seuls les appareils ajoutés sont envoyés au bot, et seules leurs commandes cochées sont exécutées. Chacune est écrite dans le journal.
- **Ordinateurs** (composant « Ordinateur », bot 1.5.0) : choisir le capteur d'état de l'ordinateur ; ses boutons et sa puissance sont
  retrouvés. Éteindre appuie sur son bouton d'arrêt propre, jamais sur sa prise. Mettre le bot à jour d'abord : un plus ancien
  afficherait « Éteint » pour un ordinateur qui ne répond pas.
- L'enregistreur (`recorder`), s'il est actif, fournit les mesures des dernières 24 heures.

## API attendue du bot

HTTP, en-tête `Authorization: Bearer <jeton>` ; `401` si le jeton est faux.

- `GET /api/v1/infos` → `{"api": 1, "pret": true, "salons": [{"type", "nom"}], "niveaux": […], "evenements": [{"evenement",
  "type", "libelle", "champs"}]}`
- `POST /notifier` avec `{"type", "machine", "message", "titre", "niveau", "detail", "evenement", "champs"}` → `202` acceptée,
  `400` refusée (`{"erreur": "…"}`), `503` file pleine.
- `GET /api/v1/liaison` (facultatif, `404` sinon) : WebSocket gardé ouvert par Home Assistant. Messages JSON, instants en secondes
  Unix :

  | Sens | `genre` | Contenu |
  |---|---|---|
  | HA → bot | `appareils` | liste complète `appareils` : `id`, `nom`, `piece`, `sorte` (domaine, ou `ordinateur`), `unite`, `actions` (`allumer`, `eteindre`), et les champs d'`etat` |
  | HA → bot | `etat` | `appareil` (id), `etat`, `depuis`, `mesure` (nombre ou `null`), `instant` ; ordinateur : `etat` vaut `on`, `off` ou `ne_repond_pas`, et `arret` (facultatif) `null` ou `{"instant", "resultat"}`, avec `resultat` à `null` (en cours), `reussi`, `annule`, `refuse`, `trop_long` ou `injoignable` |
  | HA → bot | `historique` | `appareil`, `points` : `[[instant, mesure], …]` |
  | bot → HA | `commande` | `id`, `appareil`, `action`, `auteur` (`id`, `nom`) |
  | HA → bot | `resultat` | `id` de la commande, `reussi`, `erreur` |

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
