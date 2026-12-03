# Suivi du moteur : décisions, mesures et prochaines étapes

Ce document résume, pour toute l'équipe AurisonX, ce qui a été décidé et mesuré sur le moteur Manova (`horizonx`) le 17 octobre 2026. Les détails techniques sont dans les autres documents, cités à chaque section.

## 1. Où en est le moteur

- Le MVP du moteur est complet côté code : suivi de la main, 11 poses, gestes, 3 modes (PC, TV, présentation), 7 sorties, API WebSocket, enregistrement et rejeu, mode démo.
- **268 tests automatisés** passent. Ils n'utilisent ni caméra ni écran.
- Restent à faire hors moteur : l'**app** (UI), l'**installeur Windows**, les **séances avec 10 à 20 participants**, la **validation sur de vraies TV** (Samsung, Android TV sans mode développeur, LG : jamais testées sur du vrai matériel).

## 2. Fluidité : ce qui a été mesuré et corrigé

**Constat** lors des premiers essais réels : un curseur en retard et saccadé.

**Cause principale trouvée dans les journaux** : la webcam du PC de test ne livrait que **8 images/s au lieu de 30**, pendant toute la session de 28 minutes, alors que l'image était bien éclairée. En exposition automatique, la webcam allonge son temps de pose dans une pièce peu lumineuse : l'image reste claire, mais la cadence s'effondre. À 8 images/s, chaque mouvement arrive avec plus de 120 ms de retard.

Mesures directes sur la webcam :

| Réglage | Images/s | Luminosité de l'image (0-255) |
|---|---|---|
| Exposition automatique (avant) | 8 | 129 |
| Exposition fixe -5 (1/32 s) | 30 | 55 (trop sombre) |
| Exposition fixe -5 + luminosité du pilote 32 | **30** | **92** |

**Corrections apportées :**

| Correction | Effet | Réglage |
|---|---|---|
| Garde de cadence automatique | Si la caméra tombe sous 70 % de sa cadence, le moteur fixe l'exposition puis monte la luminosité du pilote. Vérifié sur la vraie webcam : de 8,5 à 29,8 images/s en 6 s. Les réglages d'origine de la caméra sont remis à la fermeture. | `camera.fps_guard` |
| Curseur à 120 Hz | Le curseur glisse entre deux images au lieu de sauter | `outputs.desktop.pointer_hz` |
| Lissage plus réactif | Retard du filtre divisé par deux environ (85 ms → 47 ms sur un mouvement lent) | `pointer.min_cutoff`, `pointer.beta` |
| Zone calibrée jamais minuscule | La calibration de test avait produit une zone de 15 % de l'image : le moindre tremblement faisait sauter le curseur. Taille minimale portée à 30 %. | touche `c` |
| Mesure de latence | Affichée dans la fenêtre de debug et envoyée à l'app (`latency_ms`, `tracking_ms`) | — |

Autre mesure : MediaPipe prend **28 ms par image** en médiane sur ce PC (38 ms quand il cherche une main). C'est juste sous la limite de 33 ms d'une caméra à 30 images/s : un PC plus lent ne tiendra pas 30 images/s. À surveiller pour le choix du matériel du hub TV.

Détails : [GESTURES.md](GESTURES.md), section « Conseils d'usage et de réglage ».

## 3. Journaux de session : comment on diagnostique

Chaque `horizonx run` écrit un dossier dans `%APPDATA%\HorizonX\logs\` (20 sessions gardées) :

- `engine.log` : journal complet ;
- `events.jsonl` : gestes, commandes, activations, et chaque seconde les fps, la latence, la luminosité, la présence de la main ;
- `landmarks.jsonl` : les points de la main, **sans aucune image**, rejouables avec `horizonx replay` ;
- `summary.json` : environnement, réglages, statistiques et **diagnostic automatique** (caméra lente, image sombre, main trop loin, zone trop petite, poses non reconnues…).

`horizonx logs` affiche le diagnostic de la dernière session, et `horizonx logs --list` les liste toutes. Méthode de travail : après chaque essai, on lit les journaux au lieu de décrire les problèmes de mémoire. Notez l'heure approximative d'un geste raté pour le retrouver.

## 4. Stratégie IA

Il y a **deux usages distincts** de l'IA, à ne pas confondre.

### Reconnaissance des gestes : un petit modèle maison, en local

- **On garde MediaPipe** (Google) pour trouver les 21 points de la main. Déjà empaqueté (7,8 Mo), gratuit, sur processeur, multiplateforme. Le réentraîner demanderait des centaines de milliers d'images annotées : inutile.
- **On entraîne nous-mêmes un petit classifieur** derrière MediaPipe, sur les points de la main (pas sur des images : données privées, entraînement léger). Données : séances `horizonx collect` et journaux de session. Modèle de quelques dizaines de Ko, entraîné en minutes sans carte graphique, exporté en ONNX ou TFLite pour l'installeur puis Android TV.
- Il ne remplace les règles actuelles que s'il fait mieux sur des personnes absentes de l'entraînement (`horizonx evaluate`).
- **Un LLM (Mistral, Claude…) ne convient pas ici** : trop lent (centaines de ms) et fait pour le texte, pas pour suivre une main image par image.

### Assistant autour du produit : un LLM, plus tard (phase 3)

Exemples : réglages en langage naturel (« rends le clic moins sensible » traduit en `update_config`), coaching pendant l'apprentissage des gestes, « pointer et parler ». **Jamais dans la boucle temps réel.**

| Option | Pour | Contre |
|---|---|---|
| Mistral (API ou modèles ouverts en local) | Français : argument de souveraineté européenne | Qualité un cran en dessous des meilleurs |
| Modèle de pointe par API (Claude…) | Meilleure compréhension, rien à empaqueter | Payant à l'usage, besoin d'Internet |
| Petit modèle ouvert en local (Ollama, llama.cpp) | Hors ligne, gratuit | 2 à 5 Go : trop lourd pour l'installeur PC, acceptable sur un hub |

Recommandation : rien avant que les gestes soient solides. Ensuite, une couche qui permet de changer de fournisseur, en commençant par une API, avec un petit modèle local en secours hors ligne. Le choix exact du modèle se fera à ce moment-là. **Aucune image de la caméra n'est envoyée dans le cloud** sans accord explicite.

### Auto-ajustement : encadré, jamais libre

Le moteur n'apprend pas tout seul en continu, et c'est voulu : un système qui change sans limites sa façon de réagir devient imprévisible. On ajoute plutôt des **ajustements encadrés et tracés dans les journaux** :

- fait : la cadence de la caméra (exposition, luminosité) ;
- prévu : zone du curseur recalée sur l'usage réel, seuil de pincement par personne, zoom automatique quand la main est trop loin.

## 5. L'API pour l'équipe app

L'API **existe déjà** : WebSocket local `ws://127.0.0.1:8765/ws`, messages JSON. Contrat complet : [PROTOCOL.md](PROTOCOL.md).

- **Le moteur envoie** : `status` (mode, actif, fps, latence), `frame` (jusqu'à 30 fois par seconde : 21 points de la main, pose, curseur, indices « rapprochez-vous »), `gesture` et `intent` (« swipe », « OK », « volume + »), `calibration`, `config_changed`, `preview` (petite image pour l'accueil), `error`.
- **L'app envoie** : `set_mode`, `pause`, `engage`, `calibrate`, `set_bindings` (remappage), `update_config` (réglages à chaud), `save_config`.
- **Sécurité** : origines vérifiées, jeton obligatoire sur le réseau, aucune commande pour taper une touche arbitraire.
- **Commencer sans caméra** : `horizonx demo --mode tv`, puis ouvrir http://127.0.0.1:8765/ (le viewer de référence, un client complet d'environ 200 lignes).

Utilisation prévue :
1. **PC** : l'app (Tauri recommandé) lance le moteur en arrière-plan (`horizonx run --no-window`) et s'y connecte.
2. **Hub TV** : le moteur tourne sur le mini-PC, l'app du téléphone s'y connecte par le Wi-Fi avec le jeton.
3. **Plus tard** : le cœur porté sur Android TV garde la même API, donc l'app ne change pas.

Pas encore fait : l'app elle-même, une API distante ou cloud, un SDK partenaires, un client TypeScript prêt à l'emploi.

## 6. Deuxième essai réel (17 octobre au soir)

Deux sessions (7 min 45 s et 2 min 40 s), avec la garde de cadence active. Ressenti de la personne qui testait : calibration difficile, bras vite fatigué, clic qui répond mal, volume qui ne réagit plus, main (landmarks) qui disparaît.

**Ce qui est réglé** : la caméra passe de 8 à 32 images/s en quelques secondes à chaque démarrage. La latence côté moteur est de 16 à 31 ms en médiane.

**Ce que les journaux ont montré, et ce qui a été corrigé :**

| Problème ressenti | Cause trouvée dans les données | Correction |
|---|---|---|
| Clic qui répond mal | Sur 105 fins de pincement, 97 étaient fausses : le pouce touchait encore l'index (0,3 paume), mais le garde-fou « le pouce touche le bout du doigt » échouait dès que l'index se pliait. Le clic se coupait en deux ou n'était pas reconnu. | Garde-fous stricts pour **commencer** un pincement, souples pour le **tenir** (`poses.pinch_hold_tip_ratio`, `poses.pinch_hold_min_reach`). En rejouant les sessions : 29 → 38 clics et 6 → 8 clics reconnus, et beaucoup moins de pincements coupés en plein milieu (86 → 24 et 23 → 1). Test de non-régression sur un vrai pincement de 2,5 s. |
| Main qui disparaît | Main absente 19 à 21 % du temps pendant l'utilisation. Ni la vitesse ni le bord de l'image : la main décroche au centre, presque immobile, surtout de profil (pouce, poing), et revient au bout d'environ 1,5 s. | Seuils de détection de MediaPipe abaissés (`tracking.min_detection` 0,6 → 0,5, `min_presence` et `min_tracking` 0,5 → 0,4) pour retrouver la main plus vite. **À vérifier au prochain essai** : le taux de main absente doit baisser. |
| Volume qui ne réagit plus | Les 8 pouces levés ou baissés se terminent tous par une perte de la main, 0,4 à 1 s plus tard. Le volume demande 0,5 s de pouce stable. | Même cause que la ligne précédente : même correction. |
| Bras fatigué | Après la calibration, la zone couvrait 63 % × 64 % de l'image : il fallait tendre le bras jusqu'à ses limites pour chaque bord de l'écran. | La calibration ne garde plus que les 75 % centraux du balayage. Nouveau diagnostic « zone grande ». |

Pistes suivantes si la main décroche encore : correction de luminosité logicielle au lieu de la luminosité du pilote (qui réduit le contraste), et un geste de volume qui ne mette pas la main de profil.

## 7. Points ouverts

- **Volume** : 279 commandes volume pendant la session de test. Les pouces maintenus jusqu'à 14 s semblent volontaires, mais 8 « pouce en bas » sont apparus juste après un poing (le pouce ressort quand on ouvre la main). À confirmer avec la personne qui a testé. Si c'est involontaire, il faudra durcir la reconnaissance du pouce.
- Décisions produit toujours ouvertes : voir la section 8 de [FEASIBILITY.md](FEASIBILITY.md) (cible PC ou TV d'abord, techno de l'app, hub matériel, modèle économique, open source, disponibilité du nom Manova).
