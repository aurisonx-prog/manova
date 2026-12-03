# Étude de faisabilité : Manova

Contrôler ordinateurs, Smart TV et écrans par le geste, avec une simple caméra. Un projet conçu par AurisonX.

## En une minute

- **PC (Windows, macOS, Linux X11) : faisable maintenant.** C'est le MVP de ce dépôt, testé sur ce PC et sur de vraies données MediaPipe.
- **Smart TV : faisable maintenant, mais pas « dans » la TV.** La vision tourne sur un appareil qui voit l'utilisateur (PC, mini-PC, boîtier, téléphone) et pilote la TV par le réseau, le HDMI-CEC, l'USB ou l'infrarouge. Android TV, Fire TV et Roku sont déjà pilotables depuis le moteur. Samsung, LG webOS et Android TV sans mode développeur (protocole Remote v2) sont écrits en expérimental, mais pas encore testés sur une vraie TV.
- **Application native sur la TV : seulement sur Android TV / Google TV**, et seulement si la TV accepte une caméra USB. Sur Samsung (Tizen) et LG (webOS), une app tierce ne peut pas piloter le système, sauf partenariat constructeur.
- **Le vrai défi n'est pas la détection**, qui est mûre, mais l'expérience : faux déclenchements, fatigue du bras, distance de 2 à 4 m devant une TV, plusieurs personnes dans le champ. L'architecture du MVP traite déjà les trois premiers points.
- **Recommandation** : sortir d'abord l'app PC (souris aérienne + présentation) pour valider l'usage et collecter des données, puis un hub TV universel, et viser des pilotes B2B (bornes sans contact, santé, éducation) comme source de revenus.

## 1. Ce que l'histoire du marché nous apprend

Le geste comme interface **principale** de la TV a déjà échoué plusieurs fois. Samsung a intégré une caméra et un contrôle gestuel dans ses TV haut de gamme vers 2012 et 2013, puis l'a abandonné. Microsoft a arrêté la production de Kinect en 2017. Google a retiré le radar gestuel du Pixel 4 dès le modèle suivant. Les causes reviennent toujours : fatigue du bras, gestes peu fiables, inquiétude sur la caméra dans le salon, et une télécommande qui reste plus rapide pour les tâches courantes.

Le geste réussit comme interface **complémentaire et contextuelle** : quand les mains sont occupées, sales ou gantées (cuisine, atelier), quand toucher pose un problème d'hygiène (bornes, hôpitaux), quand on présente debout, quand on a un handicap moteur, ou dans la voiture (BMW le propose depuis 2015).

**Conséquence pour Manova** : se positionner « sans contact quand c'est utile », pas « remplacer la télécommande ». Et faire de la fiabilité l'argument numéro un.

## 2. Matrice des plateformes

Légende : ✅ faisable, 🟠 faisable avec conditions, 🔴 non faisable en app tierce. Dans la dernière colonne, 🧪 expérimental = code écrit et testé contre une TV simulée, jamais sur une vraie TV.

| Cible | Où tourne la vision | Comment Manova agit | Faisabilité | Effort | Dans ce dépôt |
|---|---|---|---|---|---|
| Windows | Webcam du PC | Événements natifs (SendInput via pynput) | ✅ | Faible | ✅ testé |
| macOS | Webcam du Mac | Quartz, autorisation *Accessibilité* | ✅ | Faible | ✅ non testé ici |
| Linux X11 | Webcam | XTest | ✅ | Faible | ✅ non testé ici |
| Linux Wayland | Webcam | Injection bloquée par conception : uinput (droits) ou portails libei | 🟠 | Moyen | ❌ |
| Android TV / Google TV | Hub ou PC | ADB réseau (MVP), puis protocole Android TV Remote v2 (appairage par code, sans mode développeur) | ✅ | Faible puis moyen | ✅ ADB, 🧪 Remote v2 expérimental |
| Fire TV | Hub ou PC | ADB réseau | ✅ | Faible | ✅ |
| Roku | Hub ou PC | API HTTP locale ECP (port 8060) | ✅ | Faible | ✅ |
| Samsung Tizen | Hub ou PC | API WebSocket locale (ports 8001/8002), autorisation à l'écran au premier appairage | ✅ à valider | Moyen | 🧪 expérimental |
| LG webOS | Hub ou PC | API SSAP (WebSocket 3000/3001) + socket de pointeur : on peut piloter le curseur Magic Remote | ✅ | Moyen | 🧪 expérimental, curseur compris |
| Apple TV | Hub ou PC | Protocole Companion (bibliothèque pyatv) | 🟠 | Moyen | ❌ |
| Toute TV avec HDMI | Raspberry Pi branché en HDMI | HDMI-CEC (touches de télécommande) | 🟠 selon le support CEC | Moyen | ❌ |
| Toute TV ou PC avec USB | Dongle USB (RP2040, ESP32-S3, Pi Zero 2 W) | Se présente comme clavier, souris et touches média | ✅ universel | Moyen (matériel) | ❌ |
| TV non connectée | Boîtier avec LED infrarouge | Codes IR de la télécommande | ✅ | Moyen | ❌ |
| Android TV en natif | Caméra USB sur la TV | Service d'accessibilité : D-pad natif depuis Android 13, retour, accueil, gestes tactiles | 🟠 selon le support caméra | Élevé | ❌ |
| Tizen / webOS en natif | Caméra de la TV | Une app tierce reste dans son bac à sable : aucun contrôle du système | 🔴 | — | Partenariat constructeur |
| Téléphone comme caméra | App mobile (MediaPipe Android/iOS) | Envoie les commandes au hub ou à la TV | ✅ | Moyen | ❌ |
| Navigateur web | MediaPipe JavaScript (WASM) | Contrôle la page seulement | ✅ démo | Faible | ❌ |
| Bornes, écrans publics | PC embarqué + caméra | Modes desktop et présentation | ✅ | Faible | ✅ même moteur |

Certaines TV récentes acceptent une caméra USB pour la visio, mais l'accès est réservé aux apps du constructeur ou à des API restreintes. C'est à vérifier modèle par modèle avant toute promesse.

## 3. Trois architectures de déploiement

**A. Tout-en-un sur PC (le MVP).** Caméra, vision, actions et app sur la même machine. Aucun matériel à fabriquer.

**B. Hub Manova pour la TV.** Un petit boîtier avec caméra voit le salon et pilote la TV. C'est l'option universelle : elle marche avec toutes les marques via le réseau, et même avec des TV non connectées via CEC, USB ou infrarouge.

```mermaid
flowchart LR
    U((Utilisateur)) -- geste --> CAM[Caméra du hub]
    subgraph HUB[Hub Manova : mini-PC ou Raspberry Pi]
        CAM --> ENGINE[Moteur Manova]
    end
    ENGINE -- Wi-Fi --> NET[Android TV / Roku / Samsung / LG]
    ENGINE -- HDMI-CEC --> CEC[TV HDMI]
    ENGINE -- USB HID --> USB[TV ou PC]
    ENGINE -- infrarouge --> IR[TV ancienne]
    ENGINE <-- WebSocket --> APP[App téléphone<br/>réglages, appairage]
```

Le moteur actuel tourne tel quel sur un mini-PC x86. Sur ce portable, MediaPipe prend 20 ms par image pour une main, soit une marge confortable à 30 images par seconde. Un Raspberry Pi 5 est plausible mais doit être mesuré avant de choisir le matériel.

**C. Natif sur chaque plateforme.** App Android TV, app mobile « téléphone = caméra ». Le cœur gestuel du moteur a été écrit sans aucune entrée-sortie pour pouvoir être porté (Kotlin, Swift, C++) en gardant les mêmes tests comme référence.

## 4. Contraintes techniques et risques

| Risque | Pourquoi c'est dur | Déjà dans le MVP | Prochaine étape |
|---|---|---|---|
| **Distance TV (2 à 4 m)** | La main ne fait plus que quelques dizaines de pixels et la détection décroche | Zoom numérique, seuils en unités « paume » indépendants de la distance | Mesurer la portée réelle. Capture 720p ou 1080p avec recadrage autour de la personne, ou caméra à champ plus étroit |
| **Faux déclenchements** | Toute main qui passe devient une commande | Activation par paume ouverte 0,6 s, anti-rebond, hystérésis, garde-fous du pincement (dont un trouvé sur données réelles) | Classifieur appris sur les données collectées |
| **Fatigue du bras** | Tenir le bras levé fatigue en moins d'une minute | Zone active calibrable, joystick à petits mouvements, gestes discrets en mode TV | Tests utilisateurs, mode « coude posé », combinaison avec la voix |
| **Latence** | Au-delà de 150 ms, le pointeur paraît mou | Environ 100 à 150 ms du pincement au clic sur PC, moteur à 0,3 ms par image. Sortie Android TV Remote v2 écrite pour remplacer ADB (0,2 à 0,5 s par touche) | Mesurer sur une vraie TV la latence des sorties Remote v2 et LG |
| **Lumière, contre-jour** | La détection chute dans le noir ou face à une fenêtre | Rien de spécifique | Tests en conditions réelles, évaluer les caméras infrarouges |
| **Plusieurs personnes** | Qui a la main ? | Une seule main suivie, on garde la plus proche de celle déjà suivie | Verrouiller sur la personne qui active ; deux mains coûtent deux fois plus cher (37 ms au lieu de 20) |
| **Vie privée** | Une caméra allumée dans le salon inquiète | Tout est local, aucune image ne quitte la machine, aperçu caméra désactivé par défaut | En faire un argument commercial (RGPD), voyant visible, mode veille réel |
| **Systèmes d'exploitation** | Wayland bloque l'injection, macOS exige une autorisation, Windows interdit de piloter une fenêtre administrateur depuis une app normale | pynput, prise en charge du DPI Windows | Service Windows signé, solutions Wayland |
| **Dépendances** | MediaPipe 1.x vient de sortir, l'ancienne API a été supprimée | Moteur validé sur MediaPipe 0.10.14, 0.10.35 et 1.1.1 avec OpenCV 5 : tous les tests passent, 14 ms par image en 1.1.1 | Suivre les versions avec la suite de tests |
| **Distribution** | Python + MediaPipe + OpenCV forment un paquet lourd | — | Mesurer un exécutable PyInstaller ou Nuitka, puis l'alléger |

## 5. Options produit

| Option | Cibles | Pour | Contre | Délai |
|---|---|---|---|---|
| **1. App PC : souris aérienne + présentation** | Présentateurs, enseignants, grand public curieux, accessibilité | Faisable maintenant, aucun matériel, collecte de données d'usage | Marché de niche, il faut un vrai plus en fiabilité | Semaines |
| **2. Hub TV universel** | Salons, hôtels, salles de réunion | Marche avec toutes les TV, très différenciant | Matériel : coûts, certification, logistique, SAV | Mois |
| **3. App Android TV native** | Google TV, Android TV | Distribution par le Play Store | Peu de TV acceptent une caméra USB | Mois |
| **4. SDK et licences B2B** | Bornes sans contact, blocs opératoires (consulter des images sans toucher), cuisines, industrie (gants), retail | Besoin réel d'hygiène ou de mains libres, revenus B2B | Cycles de vente longs, exigences de fiabilité | Pilotes en quelques mois |
| **5. Accessibilité** | Personnes à mobilité réduite | Impact social fort, financements possibles | Exigences de fiabilité très élevées, besoins très variés | Après validation |

**Recommandation** : démarrer par l'option 1 pour apprendre vite avec de vrais utilisateurs et constituer le jeu de données. En parallèle, prototyper l'option 2 sur un mini-PC, et chercher deux ou trois pilotes B2B (option 4). L'app TV native (option 3) vient en dernier, quand le cœur aura été porté.

## 6. Où l'IA générative aide vraiment

**Pas dans la boucle temps réel.** Un appel à un grand modèle prend de quelques centaines de millisecondes à quelques secondes, alors que la boucle gestuelle doit rester sous 50 ms et marcher hors ligne. La détection (MediaPipe) et la logique gestuelle restent locales.

**Utile autour de la boucle :**

| Usage | Exemple | Modèle adapté |
|---|---|---|
| Configuration en langage naturel | « Quand je fais pouce levé sur Netflix, avance de 10 secondes » devient une table de bindings, validée par le moteur puis envoyée par `set_bindings` | Claude Haiku 5.5 (`claude-haiku-5-5`) : rapide et très bon marché, avec sorties structurées pour garantir un JSON valide |
| Pointer et parler | L'utilisateur pointe un élément de l'écran et dit « ouvre ça » : capture d'écran + position du pointeur + phrase | Claude Opus 5.5 (`claude-opus-5-5`), vision et outils de pilotage d'ordinateur ; uniquement avec consentement explicite, car l'écran quitte la machine |
| Coach d'apprentissage | Expliquer pourquoi un geste échoue à partir des points de la main enregistrés, sans aucune image | Claude Haiku 5.5 |
| Réglage des seuils | Analyser des sessions enregistrées (anonymes, points seulement) et proposer des réglages | Claude Opus 5.5 |
| Développement | Écrire, tester et porter le moteur plus vite | Ce MVP en est l'exemple |

**Règle de vie privée** : aucune image envoyée dans le cloud sans accord explicite. Les points de la main suffisent pour la configuration, le coaching et le réglage.

## 7. Feuille de route

**Phase 0, faite : ce dépôt.** Moteur structuré, 3 modes, 5 sorties, API WebSocket, viewer de référence, enregistrement et rejeu, mode démo, validation sur données MediaPipe réelles.

**Phase 1, côté moteur, faite le 16 octobre 2026.** Réglages modifiables à chaud et sauvegardés depuis l'app, indices pour l'écran d'accueil, séance de collecte guidée, rapport de précision et recherche de seuils, compatibilité MediaPipe 1.x, 208 tests. Reste à faire : les séances avec de vrais participants, l'app elle-même et l'installeur.

**Prototype du hub TV, côté moteur, commencé le 16 octobre 2026.** Deux nouvelles sorties pilotent une TV depuis un PC ou un mini-PC sans mode développeur. Android TV / Google TV passe par le protocole Remote v2 : appairage par code avec `horizonx pair androidtv`, certificat client rangé dans `~/.horizonx/`. LG webOS passe par l'API SSAP : demande acceptée sur la TV, touches par le socket de pointeur, volume et lecture par SSAP, curseur Magic Remote en mode desktop. Les deux sont **expérimentales** : testées contre des TV simulées seulement. Reste à les valider sur de vraies TV (appairage, latence, curseur), avec la sortie Samsung.

**Phase 1 : 2 à 4 semaines.**

- Brancher l'app de l'équipe sur l'API (Tauri recommandé : léger, moteur lancé comme processus compagnon).
- Écrans d'accueil : apprentissage des gestes, calibration guidée, indicateur « rapprochez-vous ».
- Enregistrer 10 à 20 personnes (mains, éclairages, distances), affiner les seuils, transformer chaque échec en test.
- Persistance des réglages depuis l'app, démarrage automatique, installeur Windows.
- Premiers tests utilisateurs en modes desktop et présentation.

**Phase 2 : 1 à 2 mois.**

- Hub TV sur mini-PC : valider sur de vraies TV les sorties Android TV Remote v2, LG webOS (avec pointeur) et Samsung, déjà écrites ; ajouter HDMI-CEC.
- Mode longue distance (recadrage autour de la personne).
- Classifieur appris sur les données collectées, gestes dynamiques (cercle, double tap).
- Deux mains (zoom, rotation) si un cas d'usage le justifie.

**Phase 3 : 3 à 6 mois.**

- Portage du cœur gestuel en Kotlin : app Android TV native, app mobile « téléphone = caméra ».
- Dongle USB universel.
- Couche IA : configuration en langage naturel, puis « pointer et parler ».
- SDK B2B et pilotes (bornes, santé, éducation).

## 8. Décisions à prendre ensemble

1. **Cible numéro un** : PC d'abord pour valider l'usage, ou TV d'abord pour la vision produit ?
2. **Technologie de l'app** : Tauri, Electron ou Flutter ? Le protocole convient aux trois.
3. **Matériel** : faire un hub ou non, et avec quelle caméra de référence ?
4. **Modèle économique** : freemium logiciel, vente de matériel, licences B2B ?
5. **Ouverture** : moteur open source ou propriétaire ?
6. **Marque** : décidé le 16 octobre 2026. Le produit s'appelle Manova (du latin *manus*, la main, et *nova*, nouvelle). Il est conçu par AurisonX, future startup. Reste à vérifier que le nom est libre (OAPI, nom de domaine) avant de le déposer. Le code garde son nom de travail, `horizonx`.
