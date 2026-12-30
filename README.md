# 🚄 Intégration SNCF Trains pour Home Assistant

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Master13011&repository=SNCF-API-HA&category=integration)
[![GitHub release](https://img.shields.io/github/v/release/Master13011/SNCF-API-HA)](https://github.com/Master13011/SNCF-API-HA/releases)
![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2026.11.0%2B-blue?logo=home-assistant)
![Custom Component](https://img.shields.io/badge/Custom%20Component-oui-orange)
![Licence](https://img.shields.io/badge/Licence-AGPL--3.0-green)

Intégration Home Assistant qui suit les trains SNCF **entre deux gares**, grâce à l'[API officielle SNCF](https://www.digital.sncf.com/startup/api). Elle expose les prochains départs sous forme de `sensor` et de `calendar`.

Elle fournit aussi une **carte Lovelace** prête à l'emploi et un `Blueprint` pour les alertes.

## ✨ En un coup d'œil

- 🚆 **Plusieurs trajets** : ajoutez autant de trajets que vous voulez (domicile → travail, retour, week-end…), chacun avec son propre appareil et ses propres capteurs.
- ⏱️ **Retards en temps réel** : heure prévue, heure réelle, retard en minutes et indicateur `has_delay`, avec la cause et le message de la perturbation quand ils sont connus.
- 🛤️ **Numéros de voie** de départ et d'arrivée, récupérés auprès de Gares & Connexions quand c'est possible.
- 🚃 **Composition du train** : nombre de rames, type de matériel, famille, longueur, nombre de voitures, quand l'information existe.
- 📅 **Calendrier natif** avec les prochains départs, retard indiqué dans le titre des événements.
- 🚨 **Alerte/Blueprint** : Être alerté en cas de retard
- 🎨 **Carte Lovelace `sncf-train-card`** : compte à rebours, barre de progression, statut, voies, matériel, services à bord, informations opérationnelles, arrêts intermédiaires configurables avant et après la gare d'arrivée et navigation entre trajets.
- 🕰️ **Intervalle adaptatif** : mises à jour fréquentes pendant votre plage horaire, espacées le reste du temps pour économiser le quota de l'API.
- 🩺 **Diagnostics** intégrés (clé API masquée) et ré-authentification guidée si la clé n'est plus valide.
- ⚙️ **Zéro YAML** : tout se règle depuis l'interface Home Assistant.

> ⚠️ **Limites connues**
> - Seuls les trajets **sans correspondance** sont conservés.
> - Les suppressions ne sont affichées que si elles sont présentes dans les données reçues.
> - Les numéros de voie reposent sur un point d'accès non officiel de Gares & Connexions, susceptible de bloquer les requêtes automatisées (HTTP 403). Ils peuvent donc être absents (`N/A`) même lorsqu'ils sont visibles sur le site.

## Sommaire

- [Installation](#installation)
- [Configuration](#configuration)
- [Clé API SNCF](#clé-api-sncf)
- [Options et réglages](#options-et-réglages)
- [Entités créées](#entités-créées)
- [Alerte/Blueprint](#alertes)
- [Carte Lovelace](#carte-lovelace)
- [Automatisations](#automatisations)
- [Aperçus](#aperçus)
- [Mise à jour](#mise-à-jour)
- [Désinstaller](#désinstaller)
- [Bugs](#bugs)
- [Développement](#développement)

## Installation

> Nécessite Home Assistant **2026.11.0** ou plus récent.

L'intégration est disponible dans HACS (Home Assistant Community Store).

[![Open your Home Assistant instance and open a repository inside the Home Assistant Community Store.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Master13011&repository=SNCF-API-HA&category=integration)

<details>
    <summary>Cliquez ici pour afficher les instructions détaillées</summary>
    <ol>
        <li>Installation</li>
        <ul>
            <li>
                <u>Via HACS</u><br />
                <ol>
                    <li>Cliquer sur le badge ci-dessus (ouvre directement la fiche du dépôt dans HACS), ou ouvrir HACS manuellement et aller dans les Intégrations.</li>
                    <li>Chercher "SNCF Trains" si vous n'êtes pas passé par le badge.</li>
                    <li>Cliquer sur le résultat puis sur "Télécharger".</li>
                </ol>
            </li>
            <li>
                <u>Manuellement</u><br />
                Télécharger la <a href="https://github.com/Master13011/SNCF-API-HA/releases">dernière release</a> au format ZIP et copier le dossier <code>sncf_trains</code> dans le répertoire <code>custom_components</code> de votre installation HA.
            </li>
        </ul>
        <li>Redémarrer HA pour qu'il charge l'intégration.</li>
        <li>Aller dans 'Paramètres > Appareils et services' et cliquer sur le bouton bleu '+ Ajouter une intégration'. Chercher 'SNCF Trains' et le sélectionner.</li>
    </ol>
</details>

## Configuration

L'intégration ne peut être ajoutée qu'**une seule fois** (une clé API). Vous y ajoutez ensuite autant de **trajets** que vous le souhaitez.

**1. Ajouter l'intégration**

1. Aller dans **Paramètres > Appareils et services**.
2. Cliquer sur **+ Ajouter une intégration** et rechercher **SNCF Trains**.
3. Saisir votre [clé API SNCF](#clé-api-sncf).

**2. Ajouter un trajet**

Sur la fiche de l'intégration, cliquer sur **Ajouter un trajet** et suivre les étapes :

1. Ville de départ, puis gare de départ.
2. Ville d'arrivée, puis gare d'arrivée.
3. Plage horaire à surveiller (par défaut `07:00` → `10:00`) et nombre de trains à afficher (5 par défaut).

Chaque trajet crée un appareil nommé **SNCF Départ → Arrivée**.

> 💡 Besoin de changer l'horaire ou le nombre de trains d'un trajet ? Sur la fiche du trajet, '...' > **Reconfigurer**.

## Clé API SNCF

La clé est gratuite, avec une limite de **5 000 requêtes par jour**.

1. Créer un compte (site HS), sur le [portail SNCF](https://www.digital.sncf.com/startup/api)

Si la page ne s'ouvre pas (elle est en panne depuis fin octobre 2026), écrivez à l'équipe de l'API SNCF, contact.api@sncf.fr.

2. Générer une clé API.
3. La saisir lors de la configuration.

> Pour changer de clé : fiche de l'intégration > '...' > **Reconfigurer**. Si la clé n'est plus valide, Home Assistant vous propose automatiquement de la ressaisir.

## Options et réglages

| Réglage | Où | Description | Défaut |
| --- | --- | --- | --- |
| `update_interval` | Intégration > **Configurer** | Intervalle de mise à jour **pendant** la plage horaire (minimum 1 min) | 2 min |
| `outside_interval` | Intégration > **Configurer** | Intervalle **hors** plage horaire (minimum 1 min) | 60 min |
| `train_count` | Trajet > **Reconfigurer** | Nombre de trains affichés | 5 |
| `time_start` / `time_end` | Trajet > **Reconfigurer** | Plage horaire de surveillance (ex. `06:00` → `09:00`) | `07:00` → `10:00` |
| `delay_threshold` | Intégration > **Configurer** | Retard minimal pour déclencher une alerte | 5 min |
| `daily_quota` | Intégration > **Configurer** | Nombre de requêtes autorisées par 24 h | 5000 |

> 🕑 Le rythme rapide démarre automatiquement **1 h avant** le début de la plage horaire.
> 🌙 La plage peut passer minuit (ex. `22:00` → `02:00`).
> ⚠️ Si l'API SNCF ne répond pour aucun trajet, les entités passent à l'état **Indisponible** jusqu'à la prochaine mise à jour réussie.
> ✅ Aucun redémarrage n'est nécessaire : les modifications sont appliquées dynamiquement.

## Entités créées

Les identifiants exacts dépendent de vos gares : vérifiez-les dans **Outils de développement > États**.

### 📊 Capteurs (`sensor`)

| Entité | État | Description |
| --- | --- | --- |
| **Trajets** | nombre de trajets | Capteur global de l'intégration. Attributs : `update_interval` et `outside_interval`. |
| **Train 1, Train 2…** | heure de départ prévue (`timestamp`) | Un capteur par train et par trajet (autant que le nombre de trains choisi). |
| **Tous les trains (ligne)** | nombre de trains | Un capteur résumé par trajet : toutes les heures et tous les retards sur une seule ligne. |
| **Prochain train** | heure de départ réelle (`timestamp`) | Un par trajet : premier train non supprimé et pas encore parti, parmi les trains affichés. Attributs : `train_num`, `scheduled_departure`, `expected_departure`, `expected_arrival`, `delay_minutes`, `has_delay`, `platform`. |
| **Quota API** | requêtes des dernières 24 h | Sur l'appareil « SNCF ». Attributs : `daily_limit`, `remaining`, `used_percent`, `paused`, `blocked_until`. |

> ⚠️ Un capteur « Train N » correspond à une **position dans la liste** des prochains trains : après une mise à jour, il peut représenter une autre circulation. Utilisez `train_num` pour identifier un train précis.

### 📅 Calendrier

| Entité | Description |
| --- | --- |
| `calendar.trains` | Les prochains départs de tous vos trajets. Un événement par train, titré « Départ → Arrivée », avec « - RETARD (5min) » en cas de retard (le nombre de minutes est collé à « min »). |

### 🧩 Attributs d'un capteur « Train N »

| Attribut | Description |
| --- | --- |
| `departure_time` / `arrival_time` | Heures réelles (retard inclus), au format `JJ/MM/AAAA - HH:MM`. |
| `base_departure_time` / `base_arrival_time` | Heures théoriques, même format. |
| `delay_minutes` | Retard à l'arrivée, en minutes. |
| `has_delay` | `true` si le retard est positif. |
| `duration_minutes` | Durée totale du trajet. |
| `train_num` | Numéro du train. |
| `direction` | Direction du train. |
| `physical_mode` / `commercial_mode` | Mode de transport (par exemple TER). |
| `platform` / `arrival_platform` | Voie de départ et d'arrivée (`N/A` si inconnue). |
| `train_units` | Nombre de rames. |
| `train_composition` | Composition brute. |
| `train_family` / `train_type` | Famille et type de matériel (pour un train tracté : `Matériel tracté`, `Locomotive BB 22200`…). |
| `train_length` | Longueur. |
| `train_cars` / `train_cars_source` | Nombre de voitures et source de l'information. |
| `journey_status` | Statut du trajet (`NO_SERVICE` notamment pour une circulation supprimée). |
| `disruption_cause` / `disruption_effect` / `disruption_message` | Cause, effet et message de la perturbation, quand ils sont connus. |
| `train_brand` | Marque commerciale du train, si elle est fournie. |
| `onboard_services` | Liste des services à bord disponibles, avec leur libellé et leur pictogramme lorsqu'ils sont fournis. |
| `train_information` | Informations opérationnelles temporaires associées à la circulation. |
| `intermediate_stops` | Arrêts intermédiaires avec nom, horaires, voie éventuelle, durée d'arrêt (`downtime`, en secondes) et position avant/après la gare d’arrivée suivie. |
| `departure_stop_id` / `arrival_stop_id` | Identifiants des arrêts. |
| `departure_uic` / `arrival_uic` | Codes UIC des gares. |

Le capteur **Tous les trains (ligne)** porte `departure_time`, `base_departure_time` et `delay_minutes` (listes séparées par `;`), ainsi que `has_delay` (`true` dès qu'un train est en retard).

## Quota de l'API

L'intégration compte ses requêtes sur 24 heures glissantes. Quand le quota est atteint, ou quand l'API répond `429`, elle n'envoie plus rien : les derniers trains connus restent affichés, puis les mises à jour reprennent seules. Les requêtes faites pendant la configuration d'un trajet ne sont pas comptées.

## Alertes

L'intégration émet l'événement `sncf_trains_alert` pour les trains affichés qui ne sont pas encore partis.

| `type` | Quand |
| --- | --- |
| `delay` | Le retard au départ ou à l'arrivée atteint le seuil. |
| `delay_changed` | Un retard déjà signalé varie d'au moins 5 minutes. |
| `cancelled` | Le train est signalé supprimé. |
| `restored` | Un train supprimé est rétabli. |
| `on_time` | Un retard signalé repasse sous le seuil. |
| `single_unit` | La composition connue indique une seule rame. L'alerte est émise une seule fois tant que la composition reste identique. |

Données de l'événement : `type`, `entry_id`, `trip_id`, `device_id`, `trip`, `departure_name`, `arrival_name`, `train_num`, `scheduled_departure`, `departure`, `scheduled_arrival`, `arrival`, `delay_minutes` (le plus grand des deux retards), `departure_delay_minutes`, `arrival_delay_minutes`, `cause`, `train_units` (nombre de rames lorsque la composition est connue).

> ⚠️ Une suppression n'est signalée que si l'API SNCF ou Gares & Connexions l'indique. Un train retiré sans mention des réponses de l'API ne déclenche pas d'alerte.

### Blueprint : notification sur le téléphone

[![Importer](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FMaster13011%2FSNCF-API-HA%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fsncf_trains%2Falerte_train.yaml)

Importez-le, **Créez une automatisation**, choisissez votre téléphone (application Home Assistant Companion) et enregistrez. Le titre et le message sont déjà remplis. Les trajets, les trains et les situations à signaler sont facultatifs.

| Sélection | Résultat |
| --- | --- |
| Rien | Tous les trains affichés de tous les trajets |
| Des trajets | Tous les trains affichés de ces trajets |
| Des trains (capteurs « Train 1 », « Train 2 »…) | Seulement ces places dans la liste |
| Trajets et trains | Les trajets choisis, plus les trains choisis |

Un seul message par train réunit le départ et l'arrivée, avec la nouvelle heure quand elle change :

```
⚠️ Train 6607 : retard de 12 min
Départ : 07:30 → 07:42 (+12 min)
Arrivée : 09:35 → 09:47 (+12 min)
```

L'automatisation envoie la notification au moment où un train change de situation. L'option **Un train circule avec une rame unique** est activée par défaut et peut être décochée dans « Quand être prévenu ». Elle repose sur `train_units` : seules les compositions connues avec exactement une rame déclenchent l'alerte ; une composition inconnue ne déclenche rien. La notification n'est répétée que si le train repasse à plusieurs rames puis revient à une rame. **Exécuter** teste les retards, suppressions et rames uniques des trains affichés. Pour les alertes lancées manuellement, la cause n'est pas indiquée et le seuil de retard est celui réglé dans le blueprint.

Pour allumer une lumière ou lancer une autre action, créez votre propre automatisation avec l'événement `sncf_trains_alert`.

### Tester avec un faux retard

Dans **Outils de développement → Événements**, section **Déclencher un événement**, saisissez ce type :

```
sncf_trains_alert
```

Puis ces données, et cliquez sur **Déclencher l'événement** :

```yaml
type: delay
departure_name: Paris
arrival_name: Lyon
train_num: "6607"
scheduled_departure: "2026-12-26T18:30:00+01:00"
departure: "2026-12-26T18:42:00+01:00"
scheduled_arrival: "2026-12-26T20:35:00+01:00"
arrival: "2026-12-26T20:35:00+01:00"
delay_minutes: 12
cause: Test
```

Vous recevez « 🚆 Paris → Lyon » avec :

```
⚠️ Train 6607 : retard de 12 min (Test)
Départ : 18:30 → 18:42 (+12 min)
Arrivée : 20:35 (à l'heure)
```

- **Suppression :** remplacez `type: delay` par `type: cancelled`.
- **Trains filtrés :** si vous avez choisi des trains, mettez dans `train_num` le numéro de l'un d'eux et ajoutez son `device_id`.
- **Trajets filtrés :** si vous en avez choisi dans l'automatisation, ajoutez `device_id:` suivi de l'identifiant de l'appareil (la fin de l'adresse de sa page).
- **Situations filtrées :** le `type` doit faire partie de celles cochées.

Vos capteurs ne sont pas modifiés : **Exécuter** n'affichera donc pas ce faux retard.

## Carte Lovelace

La carte `sncf-train-card` est fournie avec l'intégration (`/sncf_trains/sncf-train-card.js`).

> Si elle n'apparaît pas dans le sélecteur de cartes, vérifier que la ressource est déclarée comme **Module JavaScript**. Après une mise à jour, actualiser le cache du navigateur (au besoin avec un paramètre `?v=...` dans l'URL de la ressource).

### Ajouter la carte

Dans un tableau de bord : **+ Ajouter une carte** > **SNCF Train Card**, puis configurer via l'éditeur visuel, ou en YAML :

```yaml
type: custom:sncf-train-card
device_id: VOTRE_DEVICE_ID
```

**Plusieurs trajets sur une seule carte** : la carte affiche un trajet à la fois, et des **flèches** permettent de passer de l'un à l'autre (un point par trajet sous la barre de navigation). Les trains de chaque trajet sont triés par heure de départ :

```yaml
type: custom:sncf-train-card
device_id:
  - DEVICE_ID_1
  - DEVICE_ID_2
title: "Tous mes trajets"
train_lines: 10
```

<details>
<summary>🔍 Trouver le <code>device_id</code></summary>

1. Aller dans **Paramètres > Appareils et services > SNCF Trains**.
2. Cliquer sur le trajet souhaité.
3. L'identifiant est dans l'URL : `.../config/devices/device/XXXX`.

![Exemple d'identifiant](./assets/device_id_url.png)

</details>

### Ce que montre la carte

- Pour chaque train : heures de départ et d'arrivée (l'heure théorique est barrée si le train est en retard), voies, nombre de rames, type de matériel, durée et compte à rebours (« Dans 12 min », « Dans 1 h 05 », « Dans 2 j »).
- Une barre de progression ; l'icône du train apparaît jusqu'à 10 minutes avant le départ (durée configurable), reste visible pendant le trajet et disparaît à l'arrivée.
- Un statut : `À l'heure`, `+N min`, `En circulation` ou `Arrivé`. Un retard de plus de 15 minutes passe en rouge, un retard plus court en orange.
- La cause de la perturbation (ou son message), avec un bloc « Informations complémentaires » dépliable quand le message apporte plus de détails.
- Un bouton **Voir plus** pour afficher les trains au-delà de `visible_trains`.
- Les trains supprimés sont identifiés par le statut **SUPPRIMÉ** ; l'animation et le compte à rebours sont masqués pour ces circulations.
- Les **services à bord** et les **informations du train** sont présentés dans des sections dépliables indépendantes.
- Les **arrêts intermédiaires** sont présentés dans une section dépliable. Deux options indépendantes permettent de choisir l'affichage des arrêts situés **avant la gare d'arrivée** et de ceux situés **après la gare d'arrivée** suivie. Chaque groupe est filtré séparément et la section indique le nombre d'arrêts effectivement affichés. Les arrêts dont la position par rapport à la gare d'arrivée ne peut pas être déterminée ne sont pas affichés. Lorsque Gares & Connexions fournit la durée d'arrêt, elle est affichée en minutes et secondes (par exemple `Arrêt 1 min` ou `Arrêt 30 s`). Les valeurs nulles ou absentes ne sont pas affichées.

### Paramètres de la carte

| Paramètre | Type | Défaut | Description |
| --- | --- | --- | --- |
| `device_id` | `string` ou `list` | requis | Appareil(s) SNCF à afficher |
| `title` | `string` | `Trains SNCF` | Titre de la carte |
| `visible_trains` | `number` | `3` | Trains affichés avant « Voir plus » (1 à 10 dans l'éditeur) |
| `train_lines` | `number` | `10` | Nombre maximum de trains par trajet (limité à 10, dans l'éditeur comme en YAML) |
| `animation_duration` | `number` | `10` | Minutes avant le départ à partir desquelles afficher l'icône du train (0 à 100) |
| `direction_titles` | `string` | (vide) | Titres des trajets, séparés par `\|` (sinon la direction du premier train, ou « Trajet N ») |
| `update_interval` | `number` | `30` | Rafraîchissement de l'affichage, en secondes (de 5 à 3600 dans l'éditeur). Les anciennes valeurs en millisecondes (5000 et plus) sont converties automatiquement |
| `show_countdown` | `boolean` | `true` | Compte à rebours avant le départ |
| `show_track` | `boolean` | `true` | Barre de progression du train (sinon, une simple flèche entre les deux heures) |
| `show_platform` | `boolean` | `true` | Voie de départ |
| `show_arrival_platform` | `boolean` | `true` | Voie d'arrivée |
| `show_train_units` | `boolean` | `true` | Nombre de rames, quand il est connu |
| `show_train_type` | `boolean` | `true` | Type de matériel, par exemple `Train tracté · BB 22200` |
| `show_onboard_services` | `boolean` | `true` | Afficher ou masquer la section dépliable des services à bord |
| `show_train_information` | `boolean` | `true` | Afficher ou masquer les informations opérationnelles du train |
| `show_stops_before_arrival` | `boolean` | `true` | Afficher ou masquer les arrêts précédant la gare d'arrivée suivie |
| `show_stops_after_arrival` | `boolean` | `true` | Afficher ou masquer les arrêts suivant la gare d'arrivée suivie |
| `show_duration` | `boolean` | `true` | Durée du trajet |
| `show_status` | `boolean` | `true` | Statut (à l'heure, retard, en circulation, arrivé) |
| `train_emoji` | `string` | `mdi:train` | Icône `mdi:` ou emoji affiché sur la barre |
| `train_emoji_axial_symmetry` | `boolean` | `false` | Inverser horizontalement l'icône du train |

Les deux options d'arrêts sont également disponibles séparément dans l'éditeur visuel de la carte. Pour les configurations YAML existantes, l'ancien paramètre `show_intermediate_stops` reste pris en charge comme valeur de repli pour les deux nouvelles options lorsqu'elles ne sont pas définies.

<details>
<summary>ℹ️ Prérequis et limites de la carte</summary>

- Elle lit le registre des entités : elle ne fonctionne que pour les utilisateurs **administrateurs**.
- Elle ne retient que les capteurs de l'appareil dont l' `entity_id` contient `train` et qui ont les attributs `departure_time` et `arrival_time` : ne renommez pas les capteurs « Train N » en supprimant ce mot.
- Les trains arrivés depuis plus de 30 minutes sont masqués.
- Le libellé « TER » est affiché pour tous les trains.

</details>

<img width="375" height="580" alt="Exemple de carte" src="https://github.com/user-attachments/assets/2ee6865d-4f6d-48a1-ae2c-fb44022c72b4" />

## Automatisations

Quelques exemples d'automatisations possibles. Remplacez `sensor.sncf_train_1_exemple` par l'identifiant réel de votre capteur et `notify.mobile_app_mon_telephone` par votre service de notification.

> Ces exemples notifient un **changement d'attribut**, pas chaque actualisation. Le numéro du train est inclus dans le message, car un même capteur peut représenter une autre circulation après une mise à jour.

<details>
<summary>⏱️ Exemple : notifier un retard annoncé ou modifié</summary>

```yaml
alias: "SNCF - Notification de retard"
description: "Signale un retard nouveau ou modifié sur le train suivi."
triggers:
  - trigger: state
    entity_id: sensor.sncf_train_1_exemple
    attribute: delay_minutes
conditions:
  - condition: template
    value_template: >
      {{ trigger.to_state is not none
         and trigger.to_state.attributes.get('delay_minutes', 0) | int(0) > 0 }}
actions:
  - action: notify.mobile_app_mon_telephone
    data:
      title: "🚆 SNCF - Retard"
      message: >-
        Train {{ state_attr('sensor.sncf_train_1_exemple', 'train_num') or 'inconnu' }} :
        {{ state_attr('sensor.sncf_train_1_exemple', 'delay_minutes') | int(0) }}
        min de retard.
mode: single
```

</details>

<details>
<summary>🚃 Exemple : notifier la taille et la composition du train</summary>

```yaml
alias: "SNCF - Notification de composition"
description: "Signale le nombre de rames lorsqu'il est disponible ou modifié."
triggers:
  - trigger: state
    entity_id: sensor.sncf_train_1_exemple
    attribute: train_units
conditions:
  - condition: template
    value_template: >
      {{ trigger.to_state is not none
         and trigger.to_state.attributes.get('train_units') | int(0) > 0 }}
actions:
  - action: notify.mobile_app_mon_telephone
    data:
      title: "🚃 SNCF - Composition"
      message: >-
        Train {{ state_attr('sensor.sncf_train_1_exemple', 'train_num') or 'inconnu' }} :
        {% set units = state_attr('sensor.sncf_train_1_exemple', 'train_units') | int(0) %}
        {{ units }} {{ 'rame' if units == 1 else 'rames' }}.
        {% set material = state_attr('sensor.sncf_train_1_exemple', 'train_type') %}
        {% if material %}Matériel : {{ material }}.{% endif %}
mode: single
```

</details>

<details>
<summary>📊 Exemple : carte Markdown listant les prochains trains</summary>

Voir le fichier [`exemple_dashboard`](./exemple_dashboard) : une carte Markdown qui affiche pour chaque train l'heure (barrée si retard), la direction, le statut et la voie.

</details>

<details>
<summary>🚨 Exemple : alerte sur tous les trains de la ligne</summary>

Voir le fichier [`exemple_automatisation`](./exemple_automatisation) : une alerte qui se déclenche quand un capteur « Tous les trains (ligne) » change et signale `has_delay`, puis précise pour chaque train concerné l'heure prévue et l'heure réelle.

</details>

## Aperçus

**Capteur d'un train :**

<img width="352" height="318" alt="image" src="https://github.com/user-attachments/assets/c6b14abc-dd2d-4d1b-873d-ba524c6a62d0" />

**Détails du prochain train :**

<img width="1027" height="579" alt="Détails" src="https://github.com/user-attachments/assets/cfc83131-4048-4b1e-a3eb-e114e6de3f70" />

**Tableau de bord :**

<img width="313" height="298" alt="image" src="https://github.com/user-attachments/assets/def6bfa8-4117-4101-bf79-51f116ca3fd5" />

## Mise à jour

<details>
    <summary>Cliquez pour afficher les instructions de mise à jour</summary>
    <ol>
        <li>Mettre à jour les fichiers</li>
        <ul>
            <li>
                <u>Avec HACS</u><br>
                Dans le panneau HACS, une notification apparaît quand une nouvelle version est disponible. Suivre les instructions de HACS pour mettre à jour.
            </li>
            <li>
                <u>Manuellement</u><br>
                Télécharger la <a href="https://github.com/Master13011/SNCF-API-HA/releases">dernière release</a> au format ZIP et copier le dossier <code>sncf_trains</code> dans <code>custom_components</code> pour écraser l'ancienne version.
            </li>
        </ul>
        <li>Redémarrer HA pour charger les modifications.</li>
        <li>Actualiser le cache du navigateur pour recharger la carte Lovelace.</li>
    </ol>
</details>

## Désinstaller

<details>
    <summary>Cliquez pour afficher les instructions de désinstallation</summary>
    <ol>
        <li>
            <u>Supprimer SNCF Trains de HA :</u><br>
            Aller dans 'Paramètres > Appareils et services'. Dans la section SNCF Trains, cliquer sur le bouton '...', et sélectionner 'Supprimer'.
        </li>
        <li>Supprimer les fichiers</li>
        <ul>
            <li>
                <u>Avec HACS</u><br />
                Dans le panneau HACS, aller sur les intégrations et chercher 'SNCF Trains'.
                Cliquer sur le bouton '...' et sélectionner 'Supprimer'.
            </li>
            <li>
                <u>Manuellement</u><br />
                Dans le répertoire <code>custom_components</code>, supprimer le répertoire <code>sncf_trains</code>.
            </li>
        </ul>
        <li>Redémarrer HA pour supprimer toutes les traces de l'intégration.</li>
    </ol>
</details>

## Bugs

Avant de créer un nouveau ticket de bug :

1. Vérifiez les warnings et erreurs sur la page [Logs](https://my.home-assistant.io/redirect/logs/).
2. Activez et consultez les **logs de débogage** de l'intégration (Paramètres > Appareils et services > SNCF Trains > '...' > Activer le mode debug). Voir la [documentation Home Assistant](https://www.home-assistant.io/docs/configuration/troubleshooting/#debug-logs-and-diagnostics).
3. Vérifiez les [tickets **ouverts et fermés**](https://github.com/Master13011/SNCF-API-HA/issues?q=is%3Aissue).
4. Joignez les **diagnostics** de l'intégration : Paramètres > Appareils et services > **SNCF Trains** > '...' > Télécharger les diagnostics.

*La clé API est masquée dans les diagnostics, mais vous pouvez supprimer tout ce que vous considérez comme sensible.*

## Développement

Compatible avec Home Assistant `2026.11+` et Python `3.14.2+`. Les tests s'exécutent avec **pytest** et `pytest-homeassistant` (voir [`tests/README.md`](./tests/README.md)) :

```bash
pip install -r requirements.txt
pytest -q
```
