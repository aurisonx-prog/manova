# Collecte de données réelles

Le moteur reconnaît parfaitement les mains synthétiques des tests. Seules de vraies mains disent ce qu'il vaut. Ce guide décrit comment enregistrer des participants, mesurer la reconnaissance et ajuster les seuils.

## Ce qui est enregistré

- **Les 21 points de chaque main**, image par image, avec l'étiquette du geste demandé à ce moment.
- **Des métadonnées** : code anonyme du participant, main utilisée, distance, lumière, caméra, version du moteur, script suivi.
- **Rien d'autre** : aucune image, aucun son, aucun nom. Les fichiers vont dans `recordings/`, que git ignore.

Les points de la main ne permettent pas de reconnaître une personne, mais ce sont des données de mesure. Recueillir l'accord écrit de chaque participant, et ne jamais utiliser son nom comme code : la commande refuse les espaces.

## Lancer une séance

Placer la caméra à sa position finale, puis :

```bash
.venv/Scripts/horizonx collect --participant p01 --hand right --distance 0.6 --light normal
```

Une fenêtre affiche chaque consigne, un compte à rebours et une barre de progression. Une pause de 2,5 s précède chaque étape : ces images ne sont pas étiquetées, donc les transitions ne faussent pas les mesures. La touche `q` interrompt la séance et garde le fichier partiel. L'option `--script quick` lance une version d'une minute pour vérifier une installation.

La séance complète dure environ 2 min 20 :

| Étape | Durée | Ce qu'on mesure |
|---|---|---|
| Main hors champ | 3 s | Fausses détections |
| Paume ouverte, immobile puis en tournant | 4 + 6 s | Reconnaissance et robustesse à la rotation |
| Poing, immobile puis en tournant | 4 + 5 s | Idem |
| Index, immobile puis en mouvement | 4 + 5 s | Idem, et la pose du joystick TV |
| V, cornes, pincement majeur, pouce levé, pouce baissé | 4 s chacun | Reconnaissance de chaque pose |
| Pincement tenu, puis en déplaçant la main | 4 + 5 s | Le clic et le glisser-déposer |
| Main détendue, mouvements naturels | 12 s | Faux déclenchements |
| 3 swipes à gauche, puis 3 à droite | 7 + 7 s | Détection des swipes |
| 5 clics par pincement | 8 s | Détection des clics |

## Plan de collecte recommandé

- **10 à 20 participants**, avec des mains variées : tailles, couleurs de peau, âges, droitiers et gauchers.
- **Plusieurs conditions** pour chacun si possible : près d'un laptop (0,5 m) et à distance TV (2 à 3 m), lumière normale puis faible ou à contre-jour, caméra intégrée et webcam USB.
- **Garder 3 ou 4 participants de côté** pour vérifier les réglages trouvés sur les autres.

## Analyser

```bash
.venv/Scripts/horizonx evaluate recordings
```

Le rapport rejoue chaque enregistrement dans le même classifieur que le moteur en direct :

| Colonne | Sens |
|---|---|
| `tracked` | Part des images où MediaPipe a trouvé la main |
| `raw acc` | Part des images reconnues comme la pose demandée |
| `stable acc` | Idem après l'anti-rebond, celle que vit l'utilisateur |
| `confused with` | Les deux erreurs les plus fréquentes, pour savoir quel seuil toucher |
| Free movement | Images de main détendue prises pour un geste d'action, et taps ou swipes déclenchés par erreur |
| Dynamic gestures | Swipes et clics détectés sur le nombre demandé |

Objectifs proposés, à discuter en équipe : au moins 95 % par pose, moins de 1 % de faux gestes en mouvement libre, au moins 90 % des swipes et 95 % des clics détectés.

`--json` produit la même chose en JSON, pour suivre l'évolution d'une version à l'autre.

## Ajuster les seuils

```bash
.venv/Scripts/horizonx evaluate recordings --suggest
```

La recherche teste des valeurs pour chaque seuil des poses et garde celles qui améliorent la précision moyenne, tout en pénalisant les faux gestes en mouvement libre. Elle affiche un bloc `[poses]` à coller dans le fichier de réglages.

Ne jamais régler et valider sur les mêmes personnes : chercher les seuils sur la majorité des participants, puis relancer `horizonx evaluate` sur ceux gardés de côté, avec le nouveau fichier de réglages passé par `--config`.

## Transformer un échec en test

Quand une vraie main est mal reconnue, extraire quelques images de l'enregistrement dans `tests/fixtures/` et écrire un test qui l'exige. C'est ainsi qu'est né `open_palm_folded_thumb.json` : une paume ouverte au pouce replié, prise pour un pincement par la première version du classifieur.
