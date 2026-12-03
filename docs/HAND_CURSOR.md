# Curseur main Manova

La main 3D remplace la flèche de la souris pendant le contrôle gestuel. Le moteur (`horizonx`) ne change pas : il déplace déjà le vrai curseur du système. L'app Tauri ajoute **une fenêtre de surcouche** qui dessine la main au même endroit et cache la flèche.

```text
caméra ─► moteur horizonx ─┬─► vrai curseur Windows (pynput, glisse à 120 Hz)
                           └─► WebSocket ws://127.0.0.1:8765/ws
                                   frame (pointer, pose) · intent (clic, volume…) · gesture (swipe) · status (pause)
                                         │
                                         ▼
                           app Tauri ─► fenêtre « hand-cursor » transparente, au premier plan, qui ne capte aucun clic
                                         dessine la main 24 px, son point actif posé sur le curseur
```

## Fichiers

| Fichier | Rôle |
|---|---|
| [ui/hand-cursor.js](../ui/hand-cursor.js) | Module sans dépendance : `HandCursorState` (logique pure) et `mountHandCursor` (rendu) |
| [ui/overlay.html](../ui/overlay.html) | Page de la fenêtre de surcouche et pont avec Tauri ; `?test` ajoute un fond pour l'essayer dans un navigateur |
| [ui/cursors/](../ui/cursors) | Les 13 mains en 48 et 96 px (24 px affichés, nettes jusqu'à 400 % de zoom Windows) et `hotspots.json` |
| [src-tauri/src/lib.rs](../src-tauri/src/lib.rs) | Fenêtres, commandes `cursor_position` et `set_cursor_hidden` |
| [src-tauri/src/system_cursor.rs](../src-tauri/src/system_cursor.rs) | Masquage et restauration de la flèche Windows |
| `src-tauri/blank.cur` | Curseur Windows transparent, embarqué comme ressource de l'app |
| [tests/ui/hand-cursor.test.mjs](../tests/ui/hand-cursor.test.mjs) | 10 tests de la logique : `npm test` |
| [scripts/probe-hand-cursor.mjs](../scripts/probe-hand-cursor.mjs) | Branche la logique sur un moteur lancé et résume ce que la main montrerait : `npm run probe` |

## Lancer

```powershell
# Terminal 1 : le moteur
.venv\Scripts\horizonx run --mode desktop        # ou : horizonx demo --mode desktop (sans caméra)
# Terminal 2 : l'app (fenêtre principale + surcouche)
npm run dev
```

Le moteur accepte déjà les origines de Tauri (`tauri://localhost`, `http(s)://tauri.localhost`) : aucun réglage côté moteur.

### Essayer la surcouche dans un navigateur, sans Tauri ni caméra

```powershell
# 1. autoriser la page de test à parler au moteur, dans config/horizonx.toml :
#    [server]
#    extra_origins = ["http://localhost:5173"]
.venv\Scripts\horizonx demo --mode desktop -c config/horizonx.toml
# 2. servir le dossier ui/
py -m http.server 5173 --directory ui
# 3. ouvrir http://localhost:5173/overlay.html?test   (ajouter &size=48 pour voir la main en grand)
```

`--mode tv` montre aussi le balayage, OK, Retour et Lecture / pause.

## Ce que la main affiche

| État du moteur | Main affichée | Détail |
|---|---|---|
| Main visible, moteur en veille | Paume estompée (55 %) | Un anneau rose se remplit pendant les 0,6 s de paume ouverte |
| `open_palm`, `point` | `palm`, `point` | Déplacement du curseur |
| `intent` `button_down` gauche | `pinch`, animée | Appui 100 ms vers le point de contact, onde rose ; badge ✥ si le pointeur bouge (glisser) |
| `intent` `button_down` droit | `pinch_two`, animée | Clic droit |
| `fist` en mode bureau | `fist` + badge ⏸ | Le moteur fige le curseur pour repositionner la main |
| `victory` + `intent` `scroll` | `victory` + badge ↕ | Défilement |
| `rock`, `thumb_up`, `thumb_down` | images correspondantes | Bulle « Lecture / pause », « Volume + »… |
| `gesture` `swipe` (TV, présentation) | `swipe` 0,45 s, retournée vers la gauche | Ignoré en mode bureau, où il ne déclenche rien |
| `hand: null` | Dernière main estompée (40 %) | « Main perdue » |
| `status.paused` | Rien | La flèche Windows revient |

`pinch_three` et `spread` sont déjà câblés : ils s'afficheront dès que le moteur reconnaîtra ces poses (phase 2).

## Point actif et position

Le moteur vise avec le **centre de la paume** et fige le curseur pendant un pincement : le clic tombe là où était le curseur. La surcouche place donc le **point actif de l'image** (bout de l'index, contact pouce-index…) exactement sur cette position. Les coordonnées sont dans `HOTSPOTS`.

Deux façons de suivre le curseur :

1. **Recommandé dans Tauri** : lire la vraie position du curseur à chaque image d'écran et la passer à `cursorPos`. La main colle alors au curseur que le moteur fait glisser à 120 Hz.
2. **Sans accès au système** (navigateur, hub) : `frame.pointer` arrive à 30 Hz ; le module le lisse lui-même.

## Intégration Tauri (implémentée)

**Fenêtre.** `tauri.conf.json` déclare la fenêtre `hand-cursor` (`overlay.html`) : transparente, sans bordure, toujours au premier plan, hors de la barre des tâches, cachée au départ. Au démarrage, `setup_overlay` l'étend sur l'écran principal, la rend transparente aux clics (`set_ignore_cursor_events`) puis l'affiche.

**Position.** `overlay.html` interroge la commande `cursor_position` toutes les 8 ms (~120 Hz) et la passe à `mountHandCursor` comme `cursorPos`.

**Flèche Windows.** La surcouche ne peut pas cacher le curseur des autres applications : l'app remplace les curseurs système par `blank.cur` pendant le contrôle, puis les restaure (`system_cursor.rs`). Règles appliquées :

- **cacher** sur `engagement` `engaged: true`, ou sur un `status` actif et hors pause ;
- **restaurer** sur veille, `status.paused` (donc aussi après `Ctrl+Alt+H`), perte de connexion au moteur, fermeture de la fenêtre principale ;
- **restaurer aussi au démarrage de l'app et sur un panic Rust** : après un plantage, la flèche ne doit jamais rester invisible.

La fermeture de la fenêtre principale quitte l'app : sans cela, la surcouche invisible la garderait en vie.

## Taille et accessibilité

- 24 px par défaut : la main a la même hauteur visible que la flèche de Windows. Proposer 32 et 48 px dans les réglages (`size`).
- Sur la TV (hub), passer à 48 px pour être vu à 3 m.
- `prefers-reduced-motion` coupe l'onde et l'animation d'appui.
- Les 6 couleurs de peau ne sont pas encore produites : en attendant, garder le jaune.

## Pas encore fait

- Écran secondaire : la surcouche suit `outputs.desktop.screen = "primary"`. Pour `"virtual"`, ouvrir une surcouche par écran.
- macOS et Linux : même principe pour la surcouche ; pour cacher le curseur, `CGDisplayHideCursor` ne marche que pour son app, donc à étudier.
- Le moteur ne diffuse pas encore la position glissée à 120 Hz sur l'API ; d'où la lecture du curseur système dans Tauri.
