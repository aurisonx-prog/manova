# Manova

Contrôle gestuel sans contact pour ordinateurs, Smart TV et écrans publics. Une webcam, une main, aucun accessoire. Un projet conçu par **AurisonX**.

> **Statut : MVP (v0.1.0).** Le moteur tourne en local, pilote un PC, une Android TV / Google TV / Fire TV (ADB) et un Roku, et expose une API WebSocket. Trois sorties sont **expérimentales et jamais testées sur une vraie TV** : Samsung Tizen, Android TV Remote v2 (sans mode développeur) et LG webOS.

Le dépôt contient deux briques qui communiquent par WebSocket :

| Brique | Dossier | Techno | Rôle |
|---|---|---|---|
| **Moteur** `horizonx` | [src/horizonx/](src/horizonx) | Python 3.11+, MediaPipe, OpenCV | Voit la main, reconnaît les gestes, pilote le PC ou la TV |
| **App de bureau** Manova | [src-tauri/](src-tauri) + [ui/](ui) | Tauri 2 (Rust) + HTML/JS | Fenêtre de contrôle et curseur « main » affiché par-dessus l'écran |

Le moteur garde son nom de travail : le paquet Python et la commande s'appellent `horizonx`.

## Sommaire

- [Fonctionnalités](#fonctionnalités)
- [Prérequis](#prérequis)
- [Démarrage rapide](#démarrage-rapide)
- [Commandes du moteur](#commandes-du-moteur)
- [Configuration](#configuration)
- [Gestes par défaut](#gestes-par-défaut)
- [Piloter une TV sans mode développeur](#piloter-une-tv-sans-mode-développeur-expérimental)
- [Journaux de session](#journaux-de-session)
- [Architecture](#architecture)
- [Structure du dépôt](#structure-du-dépôt)
- [Développement et tests](#développement-et-tests)
- [Documentation](#documentation)

## Fonctionnalités

- **Suivi de la main** avec MediaPipe Tasks : 21 points 3D, sur CPU, environ 20 ms par image.
- **11 poses** reconnues quel que soit l'angle de la main : paume ouverte, poing, index, V, 🤘, pincements, pouce haut/bas…
- **Gestes temporels** : tap, maintien, répétition, swipe, joystick.
- **Activation volontaire** : paume ouverte 0,6 s. Une main qui passe devant la caméra ne déclenche rien.
- **3 modes** : `desktop` (souris aérienne), `tv` (navigation D-pad), `presentation` (diapositives).
- **7 sorties** : PC (souris, clavier, touches média), ADB, Roku, journal, et en expérimental Samsung, Android TV Remote v2 et LG webOS (curseur Magic Remote).
- **API WebSocket locale** et page de visualisation de référence.
- **Curseur main** : une main 3D remplace la flèche Windows pendant le contrôle (app Tauri).
- **Enregistrement et rejeu** des sessions (points de la main uniquement, jamais d'image) et **mode démo** sans caméra.
- **Réglages pilotables depuis l'app** : modification à chaud, sauvegarde par utilisateur, indices « rapprochez-vous ».
- **Collecte et évaluation sur de vraies mains** : séance guidée, rapport de précision, recherche automatique de seuils.

## Prérequis

| Pour | Il faut |
|---|---|
| Le moteur | Python **3.11+** (validé avec MediaPipe 0.10.14, 0.10.35 et 1.1.1) et une webcam |
| L'app de bureau | Node.js **20+**, Rust **1.90+** et, sous Windows, Visual Studio Build Tools avec le **SDK Windows** (voir les [prérequis Tauri](https://tauri.app/start/prerequisites/)) |

Sur macOS, autoriser le terminal dans *Accessibilité*. Sous Linux, l'injection d'entrées demande une session X11.

## Démarrage rapide

Exemples sous Windows (PowerShell).

### 1. Le moteur

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
.venv\Scripts\horizonx doctor     # diagnostic de l'environnement
.venv\Scripts\horizonx run        # contrôle en direct depuis la webcam
```

Paume ouverte face à la caméra 0,6 s pour activer, déplacer la main pour bouger le curseur, pincer pouce et index pour cliquer.

- **Fenêtre de debug** : `q` quitter, `p` pause, `m` changer de mode, `e` activer/désactiver, `c` calibrer la zone de la main.
- **Pause globale** à tout moment : `Ctrl+Alt+H`.
- **Viewer web** : http://127.0.0.1:8765/ (squelette de la main, gestes, commandes, réglages).

Pas de caméra sous la main ? `horizonx demo --mode desktop` sert une session simulée sur l'API.

### 2. L'app de bureau (facultatif)

Le moteur doit tourner dans un autre terminal.

```powershell
npm install
npm run dev       # fenêtre principale + surcouche du curseur main
npm run build     # installeur dans src-tauri/target/release/bundle/
```

Détails du curseur main : [docs/HAND_CURSOR.md](docs/HAND_CURSOR.md).

## Commandes du moteur

| Commande | Rôle |
|---|---|
| `horizonx run` | Contrôle en direct depuis la webcam |
| `horizonx run --mode tv --output adb` | Piloter une Android TV / Fire TV |
| `horizonx pair androidtv --host IP` | Appairer une Android TV / Google TV avec le code affiché (expérimental) |
| `horizonx run --mode tv --output androidtv` | La piloter sans mode développeur (expérimental) |
| `horizonx pair lgwebos --host IP` | Autoriser le moteur sur une TV LG (expérimental) |
| `horizonx run --mode tv --output lgwebos` | Piloter une TV LG ; en mode `desktop`, la main déplace le curseur Magic Remote (expérimental) |
| `horizonx run --dry-run` | Tout journaliser, ne rien exécuter |
| `horizonx run --record session.jsonl` | Enregistrer les points de la main |
| `horizonx run --source video.mp4` | Utiliser une vidéo au lieu de la caméra |
| `horizonx replay session.jsonl --mode tv` | Rejouer une session dans le moteur |
| `horizonx demo --mode tv` | Session simulée servie sur l'API, pour l'UI sans caméra |
| `horizonx collect --participant p01` | Séance guidée d'enregistrement d'un participant |
| `horizonx evaluate recordings --suggest` | Précision sur les enregistrements et seuils suggérés |
| `horizonx logs` | Diagnostic de la dernière session (`--list` pour toutes, `--json` pour le détail) |
| `horizonx config` | Fichier de réglages utilisé et valeurs modifiées |
| `horizonx doctor` | Diagnostic de l'environnement |
| `horizonx models download` | Retélécharger le modèle MediaPipe (déjà fourni dans `models/`) |

## Configuration

Toutes les options sont réglables dans un fichier TOML.

- [config/horizonx.example.toml](config/horizonx.example.toml) : modèle commenté, avec **toutes les valeurs par défaut** (un test vérifie qu'il reste à jour).
- `config/horizonx.toml` : votre copie locale, **non versionnée**. Par exemple pour changer de caméra (`[camera] index = 1`) ou autoriser un serveur de dev (`[server] extra_origins`).

```powershell
Copy-Item config\horizonx.example.toml config\horizonx.toml
.venv\Scripts\horizonx run -c config\horizonx.toml
```

Les réglages sauvegardés depuis l'app vont dans un fichier par utilisateur, relu à chaque démarrage : voir [docs/PROTOCOL.md](docs/PROTOCOL.md).

## Gestes par défaut

| Geste | Mode desktop | Mode TV |
|---|---|---|
| ✋ Paume ouverte 0,6 s | Activer | Activer |
| ✋ Paume qui bouge | Déplacer le curseur | Swipe = 1 cran ← → ↑ ↓ |
| ☝️ Index pointé + déplacement | Déplacer le curseur | Joystick avec répétition |
| 🤏 Pincement pouce-index | Clic gauche / glisser | OK (rapide), Menu (1,2 s) |
| Pincement pouce-majeur | Clic droit | — |
| ✌️ V + déplacement / maintien | Défilement | Lecture/pause (0,6 s) |
| ✊ Poing | Figer le curseur | Retour (0,5 s) |
| 🤘 Index + auriculaire | Lecture/pause | Accueil (0,8 s) |
| 👍 / 👎 maintenus | Volume + / − | Volume + / − |

Détails, réglages et remappage : [docs/GESTURES.md](docs/GESTURES.md).

## Piloter une TV sans mode développeur (expérimental)

Pour le hub TV : un PC ou un mini-PC voit l'utilisateur et pilote la TV par le réseau local.

```powershell
.venv\Scripts\python -m pip install -e ".[tv]"
.venv\Scripts\horizonx pair androidtv --host 192.168.1.20
.venv\Scripts\horizonx run --mode tv --output androidtv
```

- **Android TV / Google TV** : protocole Android TV Remote v2, celui de l'app Google TV. Ni ADB ni mode développeur. `pair` affiche un code à 6 caractères sur la TV, à taper dans le terminal. Le certificat client est rangé dans `~/.horizonx/`.
- **LG webOS** : API locale SSAP (ports 3000/3001), rien à installer de plus. `horizonx pair lgwebos --host IP` affiche une demande sur la TV, à accepter avec la télécommande ; la clé obtenue est rangée dans `~/.horizonx/`. Les flèches, OK, retour, accueil et menu passent par le socket de pointeur, comme la Magic Remote ; le volume et la lecture par des requêtes SSAP. En mode `desktop`, la main déplace le curseur et le pincement clique.
- `pair` enregistre l'adresse de la TV dans les réglages de l'utilisateur : `run` n'en a plus besoin.

> **Non testé sur une vraie TV.** Ces sorties sont vérifiées contre des TV simulées (faux transports, serveur local TLS + protobuf pour Android TV, serveur WebSocket local pour LG). Restent à valider sur du vrai matériel : l'appairage, la latence réelle, le curseur Magic Remote et les touches lecture/pause et muet selon les firmwares.

## Journaux de session

Chaque `horizonx run` écrit un dossier dans `%APPDATA%\HorizonX\logs\` (les 20 dernières sessions sont gardées) :

- `engine.log` : le journal complet ;
- `events.jsonl` : gestes, commandes, activations, erreurs et, chaque seconde, fps, latence, luminosité et part de temps où la main est visible ;
- `landmarks.jsonl` : les points de la main de chaque image (aucune image caméra), rejouables avec `horizonx replay` ;
- `summary.json` : environnement, réglages, statistiques et diagnostic automatique (image trop sombre, caméra lente, main trop loin…).

`horizonx logs` affiche ce diagnostic en clair. `--no-logs` désactive les journaux ; la section `[diagnostics]` des réglages les règle.

## Architecture

```mermaid
flowchart LR
    CAM[Caméra] --> TRK[MediaPipe<br/>21 points 3D]
    TRK --> FEAT[Caractéristiques<br/>invariantes]
    FEAT --> POSE[Poses]
    POSE --> REC[Gestes temporels<br/>tap, maintien, swipe]
    REC --> ENG[Activation]
    ENG --> MODE[Mode<br/>desktop, tv, présentation]
    MODE --> INT[Intentions<br/>abstraites]
    INT --> OUT[Sorties<br/>PC, ADB, Roku, Samsung,<br/>Android TV, LG]
    REC -. événements .-> WS[API WebSocket]
    WS <--> APP[App Manova<br/>Tauri]
```

Le principe clé : un **mode** décide *ce que veut l'utilisateur*, une **sortie** décide *comment l'exécuter*. Le même mode TV pilote une Android TV, un Roku ou Kodi sur PC. Détails : [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Structure du dépôt

```text
.
├── src/horizonx/          moteur Python
│   ├── core/              types partagés, points de la main, bus d'événements
│   ├── capture/           caméra à faible latence, lecture de vidéo
│   ├── tracking/          MediaPipe Tasks (+ API legacy en secours)
│   ├── gestures/          caractéristiques, poses, gestes temporels, bindings
│   ├── interaction/       filtre One Euro, pointeur, joystick, activation, modes
│   ├── outputs/           PC, ADB, Roku, Samsung, Android TV, LG webOS, journal, routeur
│   ├── server/            API WebSocket + viewer de référence (viewer.html)
│   ├── recording/         enregistrement et rejeu JSONL
│   ├── data/              collecte guidée, évaluation, recherche de seuils
│   ├── diagnostics/       journaux de session et diagnostic automatique
│   ├── ui/                fenêtre de debug OpenCV
│   ├── engine.py          orchestration image par image
│   └── app.py, cli.py     assemblage et ligne de commande
├── ui/                    pages de l'app de bureau (servies par Tauri)
│   ├── index.html         fenêtre principale (copie du viewer, vérifiée par un test)
│   ├── overlay.html       surcouche transparente du curseur main
│   ├── hand-cursor.js     logique et rendu du curseur main
│   └── cursors/           images des mains (48 et 96 px) et points actifs
├── src-tauri/             app de bureau Tauri 2 (Rust)
│   ├── src/lib.rs         fenêtres et commandes exposées à la page
│   └── src/system_cursor.rs  masquage et restauration de la flèche Windows
├── tests/                 tests Python (mains synthétiques, données réelles, TV simulées)
│   └── ui/                tests JS du curseur main
├── scripts/               outils de développement (sonde du curseur main)
├── config/                modèle de configuration commenté
├── models/                modèle MediaPipe hand_landmarker.task
├── docs/                  documentation (voir ci-dessous)
└── legacy/                les deux scripts du prototype de 2022, conservés tels quels
```

## Développement et tests

```powershell
.venv\Scripts\python -m pytest            # moteur : aucune caméra ni écran nécessaire
.venv\Scripts\python -m ruff check        # lint Python (règles dans pyproject.toml)
npm test                                  # logique du curseur main (Node, sans navigateur)
```

Les tests Python s'appuient sur des mains synthétiques anatomiquement plausibles (`horizonx.simulation`) et sur des landmarks MediaPipe réels enregistrés, qui pilotent tout le pipeline.

Pour modifier le viewer, éditer [src/horizonx/server/viewer.html](src/horizonx/server/viewer.html) puis le recopier sur `ui/index.html` : `tests/test_ui_assets.py` échoue si les deux divergent.

## Documentation

| Document | Pour qui |
|---|---|
| [docs/SUIVI.md](docs/SUIVI.md) | Toute l'équipe : décisions, mesures réelles, stratégie IA, API, points ouverts |
| [docs/FEASIBILITY.md](docs/FEASIBILITY.md) | Étude de faisabilité : plateformes, risques, options produit, feuille de route |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Développeurs du moteur |
| [docs/PROTOCOL.md](docs/PROTOCOL.md) | Développeurs de l'app (contrat de l'API WebSocket) |
| [docs/HAND_CURSOR.md](docs/HAND_CURSOR.md) | Curseur main : états affichés, intégration Tauri, flèche Windows |
| [docs/GESTURES.md](docs/GESTURES.md) | Design, UX, réglages des gestes |
| [docs/DATA_COLLECTION.md](docs/DATA_COLLECTION.md) | Séances avec de vrais participants, mesure et réglage des seuils |
| [docs/LEGACY_AUDIT.md](docs/LEGACY_AUDIT.md) | Audit du prototype de 2022 (dossier `legacy/`) |
