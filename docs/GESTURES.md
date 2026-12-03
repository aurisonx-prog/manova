# Gestes Manova

## Les poses reconnues

Chaque pose est jugée sur la géométrie 3D de la main (portée et flexion de chaque doigt, distances au pouce). Elle reste reconnue quand la main penche, pivote, s'éloigne ou se rapproche.

| Pose | Description | Identifiant |
|---|---|---|
| ✋ Paume ouverte | Les quatre doigts tendus | `open_palm` |
| ✊ Poing | Les quatre doigts repliés, pouce replié | `fist` |
| ☝️ Index | Index tendu, les autres repliés | `point` |
| ✌️ V | Index et majeur tendus | `victory` |
| 🤘 Cornes | Index et auriculaire tendus | `rock` |
| 🤏 Pincement | Bout du pouce contre bout de l'index | `pinch` |
| Pincement majeur | Bout du pouce contre bout du majeur | `pinch_middle` |
| 👍 Pouce levé | Poing, pouce tendu vers le haut | `thumb_up` |
| 👎 Pouce baissé | Poing, pouce tendu vers le bas | `thumb_down` |

Une pose doit tenir 80 ms (50 ms pour un pincement) avant d'être acceptée : les états de transition sont ignorés.

## Activation

| Action | Effet |
|---|---|
| Paume ouverte face à la caméra pendant 0,6 s | Le moteur devient **actif** |
| Main absente pendant 4 s | Retour en **veille** |
| `Ctrl+Alt+H` (PC) ou bouton de l'app | Pause globale, à tout moment |

Le geste qui active ne déclenche rien d'autre.

## Mode `desktop` : souris aérienne

| Geste | Action |
|---|---|
| ✋ Paume ou ☝️ index qui bouge | Déplace le curseur |
| 🤏 Pincement bref | Clic gauche |
| 🤏 Pincement maintenu puis déplacement | Glisser-déposer |
| Pincement pouce-majeur bref | Clic droit |
| ✌️ V puis main vers le haut ou le bas | Défilement, plus rapide quand la main s'éloigne |
| ✌️ V puis main vers la gauche ou la droite | Défilement horizontal |
| ✊ Poing | Fige le curseur (pour repositionner la main) |
| 🤘 maintenu 0,6 s | Lecture/pause |
| 👍 / 👎 maintenus | Volume + / −, répété toutes les 0,25 s |

Le curseur suit le **centre de la paume**, qui ne bouge presque pas quand on pince : le clic tombe là où était le curseur. Pendant un pincement, le curseur reste figé tant que la main n'a pas parcouru un quart de paume, ce qui distingue le clic du glisser.

## Mode `tv` : navigation D-pad

| Geste | Action |
|---|---|
| ✋ Swipe rapide ← → ↑ ↓ | Un cran dans la direction |
| ☝️ Index pointé puis main déplacée | Joystick : un cran immédiat, puis répétition, plus rapide si la main va plus loin |
| 🤏 Pincement bref | OK |
| 🤏 Pincement maintenu 1,2 s | Menu (appui long) |
| ✊ Poing maintenu 0,5 s | Retour |
| ✌️ V maintenu 0,6 s | Lecture/pause |
| 🤘 maintenu 0,8 s | Accueil |
| 👍 / 👎 maintenus | Volume + / −, répété |

Après un swipe, le retour de la main dans l'autre sens est ignoré pendant 0,8 s.

## Mode `presentation`

| Geste | Action |
|---|---|
| ✋ Swipe vers la gauche | Diapositive suivante (le contenu suit la main, comme sur un téléphone) |
| ✋ Swipe vers la droite | Diapositive précédente |
| 🤏 Pincement bref | Diapositive suivante (comme une télécommande) |
| ✌️ V maintenu | Lecture/pause d'une vidéo |

## Remapper les gestes

Chaque mode a une table « déclencheur = commande », modifiable dans le TOML ou à chaud par l'API (`set_bindings`).

```toml
[modes.tv.bindings]
"hold:fist" = { command = "back", after = 0.5 }   # maintenu 0,5 s
"repeat:thumb_up" = { command = "volume_up", after = 0.4, every = 0.25 }
"swipe:up" = "none"                                # désactive un geste par défaut
"tap:rock" = "mute"
```

| Déclencheur | Se produit quand |
|---|---|
| `tap:<pose>` | La pose a duré moins de 0,4 s sans que la main bouge |
| `hold:<pose>` | La pose est tenue `after` secondes (une fois par pose) |
| `repeat:<pose>` | Tenue `after` secondes, puis toutes les `every` secondes |
| `start:<pose>` | Dès que la pose est reconnue |
| `swipe:<left\|right\|up\|down>` | Swipe paume ouverte dans cette direction |

Commandes disponibles : `up`, `down`, `left`, `right`, `select`, `back`, `home`, `menu`, `play_pause`, `volume_up`, `volume_down`, `mute`, `next_track`, `previous_track`, `click`, `right_click`, `double_click`.

## Conseils d'usage et de réglage

- **Distance** : la portée réelle reste à mesurer. Si la main décroche quand on s'éloigne, monter la résolution (`camera.width`, `camera.height`) ou utiliser `camera.zoom`.
- **Lumière** : éviter le contre-jour (fenêtre derrière l'utilisateur). Dans une pièce sombre, la plupart des webcams allongent l'exposition et tombent à 15 images par seconde ou moins : chaque mouvement prend alors du retard et devient flou. La fenêtre de debug affiche les fps et la latence, et le journal prévient si la caméra ralentit. Le moteur corrige seul (`camera.fps_guard`, actif par défaut) : il fixe l'exposition la plus longue compatible avec 30 images/s, puis monte la luminosité du pilote jusqu'à une image assez claire. Sur la webcam de test, la cadence passe de 8 à 30 images/s en 6 s. Les réglages de la caméra sont remis à l'origine à la fermeture. Réglage manuel possible : `camera.auto_exposure = false`, `camera.exposure = -5`, `camera.brightness = 32`.
- **Fluidité du curseur** : entre deux images de la caméra, le curseur glisse à 120 Hz (`outputs.desktop.pointer_hz`, 0 pour désactiver). Le lissage se règle avec `pointer.min_cutoff` et `pointer.beta` : monter `beta` réduit le retard en mouvement, baisser `min_cutoff` réduit le tremblement à l'arrêt.
- **Fatigue** : calibrer la zone active (`c` dans la fenêtre de debug, ou depuis l'app) pour couvrir l'écran avec de petits mouvements, coude posé si possible.
- **Seuils à valider sur données réelles** : les seuils du pincement et du pouce viennent de modèles anatomiques et de premières données MediaPipe. Ils doivent être affinés avec des enregistrements (`horizonx run --record`) de plusieurs personnes, mains et éclairages.
