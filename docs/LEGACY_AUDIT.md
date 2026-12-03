# Audit du prototype de 2022

Les deux scripts d'origine sont conservés tels quels dans [legacy/](../legacy). Ils prouvaient l'idée : une webcam suffit pour piloter une souris. Voici ce qui les empêchait de devenir un produit, et comment la nouvelle architecture le règle.

## Bugs bloquants

| Problème | Où | Effet | Correction |
|---|---|---|---|
| `fingers` utilisé hors du bloc où il est défini | `Main_AI.py`, bloc de défilement | Plantage `NameError` si aucune main n'est vue à la première image | Le moteur traite chaque image dans un état explicite (`HandState`) |
| `autopy.mouse.move` reçoit exactement la largeur de l'écran | `map_range` vers `(0, wScr)` | Erreur « point out of bounds » quand la main atteint le bord | Coordonnées normalisées bornées à [0, 1], puis converties en `largeur - 1` |
| Sécurité anti-coin de `pyautogui` | Curseur envoyé en (0, 0) puis `pyautogui.click()` | `FailSafeException` et arrêt du programme | Plus de `pyautogui` : injection native via pynput |
| `cap.read()` non vérifié | Les deux scripts | Plantage si la caméra rend une image vide | Caméra dans un thread, erreurs remontées proprement |
| API `mp.solutions` | `HandTrackingModule.py` | Supprimée des versions récentes de MediaPipe (0.10.31 et plus) : le script ne démarre plus sur une installation neuve | API MediaPipe Tasks, l'API legacy ne sert plus que de secours |

## Limites de conception

| Problème | Effet | Correction |
|---|---|---|
| Doigt « levé » = bout du doigt plus haut que l'articulation (axe Y de l'image) | Faux dès que la main penche ou pivote | Classifieur par angles et distances 3D, testé de -60° à +90° de roulis |
| Test du pouce selon l'axe X | Inversé entre main gauche et main droite | Le pouce est jugé par sa flexion et son écartement, sans dépendre de la main |
| Seuils en pixels | Changent avec la distance à la caméra | Unités « paume » : mêmes réglages à 50 cm et à 3 m |
| Aucune activation | Toute main qui passe peut bouger la souris ou cliquer | Paume ouverte 0,6 s pour activer, mise en veille après 4 s sans main |
| Clic au poing, sans anti-rebond | Clics multiples sur une détection qui clignote | Poses stabilisées dans le temps, pincement avec hystérésis |
| Le curseur saute au moment du clic | Clic à côté de la cible | Pointeur ancré sur la paume, figé pendant le pincement tant qu'aucun glisser n'est engagé |
| Défilement = écart vertical index-majeur | Défile tout seul, l'écart dépend de l'anatomie | Joystick : on défile en éloignant la main de sa position de départ |
| Lissage fixe à 1/3 | Tremblement à l'arrêt ou retard en mouvement | Filtre One Euro : stable à l'arrêt, réactif en mouvement |
| Calibration au clavier (touche `c` dans une fenêtre) | Impossible sur une TV | Zone active par défaut, calibration pilotable depuis l'app (API) |
| Une seule boucle bloquante | Latence qui s'accumule, rien de réutilisable | Moteur découpé en couches, testable sans caméra |
| `print("dy:", dy)` à chaque image | Console inondée | Journalisation par niveaux |

## Ce qui a été gardé

- L'idée du **mappage d'une zone de l'image vers l'écran entier**, devenue la zone active calibrable.
- L'ancrage du pointeur sur la **paume** (le point 9 du prototype), généralisé à la moyenne poignet + articulations des doigts.
- Le nom **HorizonX**, titre de la fenêtre du prototype, resté le nom de travail du code (`horizonx`). Depuis le 16 octobre 2026, le produit s'appelle Manova et la société qui le conçoit, AurisonX.
