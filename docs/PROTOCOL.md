# API WebSocket du moteur Manova (protocole v1)

Ce document est le contrat entre le moteur et l'application (UI). L'app ne fait jamais de vision elle-même : elle affiche l'état que le moteur diffuse et lui envoie des réglages.

## Connexion

| Élément | Valeur par défaut |
|---|---|
| WebSocket | `ws://127.0.0.1:8765/ws` |
| Viewer de référence | `http://127.0.0.1:8765/` |
| Santé | `http://127.0.0.1:8765/health` répond `ok` |
| Format | JSON texte, un objet par message, champ `type` obligatoire |

Le viewer de référence ([src/horizonx/server/viewer.html](../src/horizonx/server/viewer.html)) est un client complet d'environ 200 lignes. C'est le meilleur point de départ pour l'app.

**Développer l'UI sans caméra** : `horizonx demo --mode tv` rejoue en boucle une session simulée qui couvre tous les gestes TV, sur la même API.

## Sécurité

- **Origine vérifiée.** Un navigateur peut joindre `localhost` depuis n'importe quel site web. Le serveur n'accepte donc que les origines connues : le viewer lui-même, `tauri://localhost`, `http://tauri.localhost`, `https://tauri.localhost`, et celles ajoutées dans `server.extra_origins` (par exemple `http://localhost:5173` pour un serveur de dev Vite). Les clients natifs, qui n'envoient pas d'en-tête `Origin`, sont acceptés.
- **Jeton.** Si `server.token` est défini, ou si le serveur écoute sur une adresse réseau, la connexion exige `?token=...` dans l'URL. Le jeton généré est affiché au démarrage dans l'URL du viewer.
- **Surface limitée.** Les clients ne peuvent envoyer que les commandes listées plus bas, toutes validées. Aucune commande ne permet d'injecter une touche arbitraire.

## Messages du moteur vers l'app

Chaque client reçoit par défaut tous les sujets sauf `preview`. Il peut changer ses abonnements avec `subscribe`.

### `hello` : à la connexion

```json
{"type": "hello", "protocol": 1, "version": "0.1.0",
 "modes": ["desktop", "tv", "presentation"],
 "poses": ["none", "unknown", "open_palm", "fist", "point", "victory", "rock", "pinch", "pinch_middle", "thumb_up", "thumb_down"],
 "commands": ["up", "down", "left", "right", "select", "back", "home", "menu", "play_pause", "volume_up", "volume_down", "mute", "next_track", "previous_track", "click", "right_click", "double_click"],
 "topics": ["status", "frame", "gesture", "intent", "engagement", "calibration", "bindings", "config_changed", "config_saved", "preview", "error"],
 "status": {"mode": "tv", "engaged": false, "paused": false, "calibrating": false, "fps": 0.0, "hand": false, "pose": "none", "outputs": ["desktop"]}}
```

### `status` : 2 fois par seconde et à chaque changement

```json
{"type": "status", "mode": "tv", "engaged": true, "paused": false, "calibrating": false,
 "fps": 29.8, "hand": true, "pose": "open_palm", "outputs": ["adb"],
 "latency_ms": 31.2, "tracking_ms": 19.5}
```

`latency_ms` et `tracking_ms` ne sont présents qu'avec une caméra en direct (ni vidéo, ni rejeu, ni démo). `latency_ms` mesure le temps qui sépare la capture de l'image de l'envoi des commandes aux sorties, lissé sur une dizaine d'images. `tracking_ms` en est la part passée dans MediaPipe. Le délai propre à la webcam, avant la capture, n'est pas compté.

### `frame` : jusqu'à 30 fois par seconde

```json
{"type": "frame", "t": 12.3456, "size": [640, 480], "engaged": true,
 "pointer": [0.41, 0.57],
 "hand": {"handedness": "Right", "score": 0.97,
          "landmarks": [[0.52, 0.61, 0.0], "... 21 points [x, y, z]"],
          "palm": [0.5, 0.55], "size": 0.25,
          "pose": "pinch", "raw_pose": "pinch", "pose_duration": 0.12,
          "hints": ["near_edge"]}}
```

- `landmarks` et `palm` sont normalisés entre 0 et 1, déjà en miroir (vue selfie) : on peut dessiner directement.
- `pointer` est la position écran visée, entre 0 et 1, en mode desktop. Il vaut `null` dans les autres modes.
- `hand` vaut `null` quand aucune main n'est visible.
- `size` est la taille apparente de la paume.
- `hints` sert aux écrans d'accueil. Valeurs possibles : `too_far` (« rapprochez-vous »), `too_close` (« reculez »), `near_edge` (« ramenez la main vers le centre »), `low_confidence` (détection hésitante, souvent la lumière). Liste vide quand tout va bien. Les seuils sont dans la section `[quality]` des réglages.

### `gesture` : événements reconnus

```json
{"type": "gesture", "event": "swipe", "t": 3.21, "pose": "open_palm", "direction": "left"}
{"type": "gesture", "event": "pose_start", "t": 4.02, "pose": "pinch"}
{"type": "gesture", "event": "tap", "t": 4.25, "pose": "pinch", "duration": 0.23}
{"type": "gesture", "event": "hand_lost", "t": 9.8}
```

Valeurs de `event` : `hand_found`, `hand_lost`, `pose_start`, `pose_end`, `tap`, `swipe`.

### `intent` : ce que le moteur exécute

```json
{"type": "intent", "kind": "command", "command": "select"}
{"type": "intent", "kind": "command", "command": "volume_up", "repeat": true}
{"type": "intent", "kind": "button_down", "button": "left"}
{"type": "intent", "kind": "scroll", "x": 0, "y": 2}
```

Les déplacements de pointeur ne sont pas diffusés ici, car ils arrivent déjà dans `frame.pointer`. Ce flux sert aux retours visuels (« OK », « Retour », volume).

### Autres sujets

```json
{"type": "engagement", "engaged": true}
{"type": "calibration", "state": "done", "zone": [0.27, 0.2, 0.73, 0.68], "samples": 142}
{"type": "bindings", "mode": "tv", "bindings": {"tap:pinch": "select", "hold:fist": {"command": "back", "after": 0.5, "every": 0.25}}}
{"type": "config_changed", "applied": ["pointer.beta"], "restart_required": ["camera.index"]}
{"type": "config_saved", "path": "C:\\Users\\...\\AppData\\Roaming\\HorizonX\\config.toml"}
{"type": "preview", "w": 480, "h": 360, "jpeg": "<base64>"}
{"type": "error", "message": "Unknown mode 'spaceship'", "command": "set_mode"}
```

`calibration.state` vaut `started`, `done`, `cancelled` ou `reset`.

## Messages de l'app vers le moteur

Tout message peut porter un champ `id`, recopié dans la réponse (`ack`, `error`, `status`, `config`).

| Message | Effet | Réponse |
|---|---|---|
| `{"type": "subscribe", "topics": ["status", "frame", "preview"]}` | Remplace les abonnements du client | `ack` |
| `{"type": "get_status"}` | Statut immédiat | `status` |
| `{"type": "get_config"}` | Configuration complète et bindings de chaque mode | `config` |
| `{"type": "set_mode", "mode": "tv"}` | Change de mode, relâche tout ce qui est tenu | `ack` |
| `{"type": "pause"}`, `{"type": "resume"}`, `{"type": "toggle_pause"}` | Pause globale | `ack` |
| `{"type": "engage"}`, `{"type": "disengage"}` | Force l'activation ou la veille | `ack` |
| `{"type": "calibrate", "action": "start"}` | Début de calibration : l'utilisateur balaie sa zone confortable | `ack` puis `calibration` |
| `{"type": "calibrate", "action": "finish"}` | Calcule la nouvelle zone active | `ack` puis `calibration` |
| `{"type": "calibrate", "action": "cancel"}` ou `"reset"` | Annule, ou revient à la zone par défaut | `ack` puis `calibration` |
| `{"type": "set_bindings", "mode": "tv", "bindings": {...}}` | **Remplace** toute la table du mode | `ack` puis `bindings` |
| `{"type": "update_config", "changes": {"pointer": {"beta": 4.0}}}` | Modifie des réglages, tout ou rien | `ack` puis `config_changed` |
| `{"type": "save_config"}` | Écrit les réglages actuels dans le fichier de l'utilisateur | `ack` puis `config_saved` |

Pour `set_bindings`, récupérer d'abord la table avec `get_config`, la modifier, puis la renvoyer en entier. La syntaxe des déclencheurs est décrite dans [GESTURES.md](GESTURES.md). Une table invalide est refusée avec un `error` explicite, avant d'atteindre le moteur.

## Écran de réglages : modifier et sauvegarder

`update_config` prend un objet partiel qui reprend la structure de [config/horizonx.example.toml](../config/horizonx.example.toml). Le changement est validé en entier avant d'être appliqué : une seule valeur invalide et rien ne change, avec un `error` qui nomme la clé fautive.

- **Appliqués à chaud**, donnés dans `config_changed.applied` : `mode`, `poses`, `recognizer`, `engagement`, `pointer`, `joystick`, `quality`, `modes`, et les fréquences du serveur. L'utilisateur reste activé.
- **Pris en compte au prochain démarrage**, donnés dans `config_changed.restart_required` : caméra, suivi, sorties, adresse et port du serveur. L'app peut afficher « redémarrage nécessaire ».

Rien n'est écrit sur le disque tant que l'app n'envoie pas `save_config`. Le fichier ne contient que les valeurs qui diffèrent des réglages par défaut, y compris la zone calibrée, le mode courant et les gestes remappés. Il est relu automatiquement au démarrage :

| Système | Fichier |
|---|---|
| Windows | `%APPDATA%\HorizonX\config.toml` |
| macOS | `~/Library/Application Support/HorizonX/config.toml` |
| Linux | `~/.config/horizonx/config.toml` |

Un fichier passé avec `--config` remplace ce fichier par défaut, pour la lecture comme pour l'écriture. `horizonx config` affiche le chemin utilisé et les valeurs modifiées.

`ack` signifie « commande acceptée et mise en file ». Le moteur l'applique à l'image suivante, puis publie un `status` à jour.

## Exemple de client minimal (JavaScript)

```js
const ws = new WebSocket("ws://127.0.0.1:8765/ws");
ws.onmessage = (event) => {
  const msg = JSON.parse(event.data);
  if (msg.type === "frame" && msg.hand) drawHand(msg.hand.landmarks, msg.hand.pose);
  if (msg.type === "intent" && msg.kind === "command") showToast(msg.command);
  if (msg.type === "status") setBadge(msg.engaged ? "actif" : "en veille");
};
ws.onopen = () => ws.send(JSON.stringify({ id: 1, type: "set_mode", mode: "tv" }));
```

## Intégration recommandée côté app

- **Desktop (Windows, macOS, Linux)** : l'app Tauri ou Electron lance le moteur comme processus compagnon (`horizonx run --no-window`), puis s'y connecte. Tauri le prévoit nativement (*sidecar*). Le moteur se package en exécutable avec PyInstaller ou Nuitka.
- **Hub TV** : le moteur tourne sur le boîtier (mini-PC, Raspberry Pi). L'app, sur téléphone ou TV, s'y connecte par le réseau local avec un jeton.
- **Plus tard, natif** : le cœur gestuel pur sera porté (Kotlin, Swift ou C++). Ce protocole restera l'interface entre moteur et UI.

## Versionnage

`hello.protocol` vaut 1. Un champ ajouté ne change pas la version, et les clients doivent ignorer les champs inconnus. Un champ retiré ou dont le sens change incrémente la version.
