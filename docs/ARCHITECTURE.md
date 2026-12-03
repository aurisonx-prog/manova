# Architecture du moteur Manova

Le paquet Python garde le nom de travail du projet, `horizonx`.

## Vue d'ensemble

```mermaid
flowchart TB
    subgraph Capture["Capture (thread caméra)"]
        CAM[Camera / VideoFile<br/>dernière image seulement]
    end
    subgraph Vision["Vision"]
        TRK[HandTracker<br/>MediaPipe Tasks]
    end
    subgraph Core["Cœur gestuel (pur, sans entrées/sorties)"]
        FEAT[features.py<br/>portée, flexion, pincement]
        POSE[poses.py<br/>11 poses]
        REC[recognizer.py<br/>anti-rebond, tap, swipe]
        BIND[bindings.py<br/>déclencheur vers commande]
    end
    subgraph Interaction["Interaction"]
        ENG[engagement.py]
        MODES[modes : desktop, tv, presentation]
        PTR[pointer.py + One Euro]
        JOY[joystick.py]
    end
    subgraph Outputs["Sorties"]
        ROUTER[Router]
        DESK[DesktopSink<br/>pynput]
        ADB[AdbSink]
        ROKU[RokuSink]
        SAM[SamsungSink]
        ATV[AndroidTvSink<br/>Remote v2]
        LG[LgWebOsSink<br/>SSAP + pointeur]
        LOG[LogSink]
    end
    subgraph API["API locale (thread asyncio)"]
        WS[WsServer<br/>/ws + viewer]
    end
    CAM --> TRK --> FEAT --> POSE --> REC
    REC --> ENG --> MODES
    MODES --> PTR & JOY & BIND
    MODES -->|Intent| ROUTER --> DESK & ADB & ROKU & SAM & ATV & LG & LOG
    REC -. bus d'événements .-> WS
    MODES -. bus d'événements .-> WS
    WS -. commandes .-> ENG
```

## Les couches

| Couche | Modules | Entrée | Sortie |
|---|---|---|---|
| Capture | `capture/sources.py` | caméra ou vidéo | image BGR + horodatage |
| Vision | `tracking/` | image | `TrackingResult` : mains, 21 points normalisés et 3D en mètres |
| Caractéristiques | `gestures/features.py` | une main | `HandFeatures` : portée et flexion par doigt, pincements, centre et taille de la paume |
| Poses | `gestures/poses.py` | caractéristiques | `Pose` : open_palm, fist, point, victory, rock, pinch, pinch_middle, thumb_up, thumb_down |
| Temps | `gestures/recognizer.py` | pose brute + position | `HandState` stabilisé + `GestureEvent` (pose_start/end, tap, swipe, hand_found/lost) |
| Activation | `interaction/engagement.py` | état de la main | actif ou en veille |
| Modes | `interaction/modes/` | état + événements | `Intent` : pointeur, boutons, défilement, commandes |
| Sorties | `outputs/` | intentions | actions sur l'appareil cible |
| API | `server/` | bus d'événements | WebSocket JSON pour les apps |
| Données | `data/` | enregistrements étiquetés | rapports de précision, seuils suggérés |

## Principes de conception

1. **Un cœur pur et déterministe.** Les caractéristiques, poses, gestes temporels, bindings et modes ne lisent ni caméra, ni horloge, ni réseau. Le temps vient des images. Conséquence : tout se teste sans matériel, une session enregistrée se rejoue à l'identique, et ce cœur pourra être porté en Kotlin, Swift ou C++ pour Android TV et mobile, en gardant les mêmes tests comme référence.
2. **Intentions abstraites, sorties interchangeables.** Un mode produit `Command.SELECT`, pas « touche Entrée ». Chaque sortie traduit : `KEYCODE_DPAD_CENTER` pour ADB et Android TV Remote v2, `Select` pour Roku, `KEY_ENTER` pour Samsung, le bouton `ENTER` du socket de pointeur pour LG, Entrée pour le PC. Ajouter une marque de TV ne touche jamais aux gestes.
3. **Les gestes sont des données.** Les associations geste vers commande vivent dans la configuration TOML et se modifient à chaud par l'API. Un écran de réglages dans l'app suffit pour remapper.
4. **Unités « paume ».** Tous les seuils de mouvement sont exprimés en longueurs de paume apparentes. Le même réglage marche près d'un laptop et loin d'une TV.
5. **Activation explicite.** Rien ne s'exécute avant le geste d'activation : c'est la réponse au problème du « toucher de Midas » des interfaces gestuelles.
6. **Local d'abord.** Aucune image ne quitte la machine. L'aperçu caméra de l'API est désactivé par défaut et ne sert qu'aux écrans d'accueil.

## Threads et concurrence

| Thread | Rôle |
|---|---|
| Principal | Boucle du moteur et fenêtre de debug OpenCV (macOS impose le thread principal pour l'affichage) |
| `camera` | Lit la caméra en continu et ne garde que la dernière image : la latence ne s'accumule jamais |
| `ws-server` | Boucle asyncio du serveur WebSocket |
| `sink-adb`, `sink-roku`, `sink-samsung`, `sink-lgwebos` | Envois réseau ou sous-processus, en lots, sans bloquer la vision |
| `sink-androidtv` | Boucle asyncio de la bibliothèque androidtvremote2 : envoie les touches et répond aux pings de la TV entre deux commandes |
| pynput | Raccourci clavier global de pause |

Seul le thread du moteur modifie l'état du moteur. Les autres threads lui parlent par `Engine.submit()` (file thread-safe), et le moteur leur parle par le bus d'événements. Il n'y a donc aucun verrou dans le cœur.

## Une image, étape par étape

1. Appliquer les commandes reçues (changement de mode, pause, calibration, bindings).
2. Choisir la main suivie : main préférée si configurée, sinon la plus proche de la main déjà suivie.
3. Calculer les caractéristiques, puis la pose brute (avec hystérésis du pincement).
4. Stabiliser la pose dans le temps, détecter tap, maintien, swipe, perte de la main (période de grâce de 0,3 s).
5. Mettre à jour l'activation. Si le moteur est actif, non en pause et hors calibration, le mode produit des intentions.
6. Router les intentions vers les sorties capables de les exécuter.
7. Publier sur le bus : événements, intentions, image de la main (30 Hz), statut (2 Hz), aperçu caméra si demandé.

## Budget de latence mesuré

Mesures sur le portable de développement (Intel 8e génération, 8 threads, CPU seul) :

| Étape | Coût |
|---|---|
| Capture à 30 images/s | 0 à 33 ms d'attente de l'image suivante |
| MediaPipe Tasks, 1 main, 640x480 | 19,5 ms médiane, 23,6 ms au 95e centile |
| MediaPipe Tasks, 2 mains | 37 ms médiane, 74 ms au 95e centile |
| MediaPipe 1.1.1, 1 main, 640x480 | 14,2 ms médiane |
| Moteur complet (caractéristiques à routage) | 0,29 ms |
| Anti-rebond d'une pose | 50 à 80 ms, volontaire |

Le pincement est donc reconnu environ 100 à 150 ms après le geste physique sur PC. Le suivi d'une seule main reste le défaut tant qu'un cas d'usage n'exige pas deux mains.

## Réglages

La configuration est une arborescence de dataclasses typées. Elle est lue au démarrage depuis `--config`, sinon depuis le fichier de l'utilisateur. L'app la modifie à chaud par `update_config` : le changement est validé sur une copie, puis le moteur reconstruit le classifieur, le temporel, l'activation et les modes, sans désactiver l'utilisateur. `save_config` n'écrit que les valeurs qui diffèrent des défauts, de façon atomique. Les gestes remappés par `set_bindings` sont rangés comme des écarts aux défauts, pour survivre aux futures évolutions de ces défauts.

## Étendre le moteur

**Ajouter une sortie** (une nouvelle marque de TV) :

1. Créer `outputs/ma_tv.py` avec une classe héritant de `ThreadedSink` (réseau) ou `Sink` (local).
2. Déclarer `name`, l'ensemble `commands` supporté et implémenter `send()`.
3. L'enregistrer dans `create_sinks()` et ajouter son nom à `OUTPUT_NAMES`, avec sa section de configuration.
4. Importer les bibliothèques propres à la marque dans le module de la sortie, pas au niveau du paquet, et les déclarer comme dépendance optionnelle (`pip install -e ".[tv]"`) : le moteur doit démarrer sans elles.
5. Si la bibliothèque est asynchrone, faire tourner sa boucle asyncio dans le thread de la sortie, comme `androidtv.py`. Le thread de la vision ne fait que déposer les intentions dans la file.
6. Tester sans matériel : un faux transport pour le format des messages, puis une TV simulée en local quand c'est possible. Voir `tests/test_tv_outputs.py`.

**Ajouter un mode** :

1. Hériter de `Mode`, implémenter `continuous()` pour les comportements continus et `release()` pour relâcher ce qui est tenu.
2. L'ajouter à `MODE_CLASSES` et à `MODE_NAMES`, avec ses bindings par défaut dans `DEFAULT_BINDINGS`.

**Ajouter une pose** :

1. Ajouter la valeur à `Pose` et sa règle dans `PoseClassifier.classify()`.
2. Ajouter sa forme dans `simulation.POSES`. Le balayage de rotations des tests la couvre alors automatiquement.

## Conventions

- Code, noms et commentaires en anglais. Documentation produit en français.
- Python 3.11+, typage complet, dataclasses.
- Chaque bug réel devient un test : voir `tests/fixtures/` pour les landmarks MediaPipe réels.
