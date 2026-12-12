# MarketWatch-MA — Surveillance des abus de marché à la Bourse de Casablanca

Détection d'anomalies de cours et de volumes autour des publications des émetteurs
(délit d'initié, manipulation de cours), dans l'esprit de la mission de surveillance de l'AMMC.

> Le système **priorise des alertes** pour une analyse humaine ; il ne prouve aucune infraction.

**Avertissement** : projet académique et personnel, sans lien avec l'AMMC ni avec la Bourse de Casablanca. Il repose uniquement sur des données publiques, qui ne sont pas redistribuées dans ce dépôt : les scripts de `src/` les téléchargent. Les « alertes » et « cas » mentionnés sont des anomalies statistiques, pas des constats d'infraction.

![Tableau de bord MarketWatch-MA : vue d'ensemble et épisodes d'alerte prioritaires](reports/dashboard.png)

## Modules
1. **Données** : cours et volumes journaliers, indice MASI, communiqués des émetteurs.
2. **NLP** : classification des communiqués (résultats, augmentation de capital, OPA, dividende…).
3. **Étude d'événements** : rendements et volumes anormaux avant publication (tests de Patell et de Corrado).
4. **Détection d'anomalies et tableau de bord** : Isolation Forest, LOF, Streamlit.

## Structure
```
data/raw/         données brutes collectées (non versionnées)
data/processed/   données nettoyées (non versionnées)
src/              scripts Python (collecte, traitement, modèles)
app/              tableau de bord Streamlit
tests/            tests du tableau de bord
labels/           jeu de test étiqueté à la main et guide d'étiquetage
notebooks/        analyses exploratoires
reports/          figures et rapport final
```

## Données

| Donnée | Source | Script |
|---|---|---|
| Cours journaliers des 83 actions (OHLC, cours ajusté, titres et montants échangés, nb de transactions, capitalisation) | API interne du site de la Bourse de Casablanca (`/api/boursenova/stock-historical`) | `src/collect_prices.py` |
| Historique des 34 indices (MASI, MASI Rentabilité, MASI 20, sectoriels…) | API interne (`/api/boursenova/indices/historical`) | `src/collect_indices.py` |
| 1 870 publications des émetteurs depuis le 01/12/2023 (communiqués, états financiers, documents d'information…) avec le lien du PDF | Page « Publications émetteurs » (HTML, paginée) | `src/collect_publications.py` puis `src/map_issuers.py` |

Les données sont stockées brutes en JSON dans `data/raw/`, puis dans les tables `prices` et `indices` de la base SQLite `data/market.db`.

**Limites et points d'attention**
- L'API ne fournit que **les 3 dernières années** d'historique.
- **Toujours calculer les rendements sur `adj_close`**, pas sur `close`. Les cours bruts contiennent des divisions d'actions qui ressemblent à des krachs (MNG -89 % le 27/07/2026, SOT -78 % le 05/05/2026). L'ajustement du site couvre les opérations sur le capital (5 titres concernés), **pas les dividendes**.
- En cohérence, utiliser **le MASI (indice de prix)** comme référence de marché, et non le MASI Rentabilité qui réinvestit les dividendes.
- Calculer les rendements des indices à partir de `value`, et non de la variation publiée (`change_pct`), qui est incohérente au moins une fois (01/07/2026 : -0,53 % publié contre +0,14 % recalculé).
- `adj_close` manque les jours sans échange (à compléter par le dernier cours connu). DIS, DLM et SAM n'ont aucun échange sur 3 ans : à exclure.
- Le site semble **refuser les connexions venant de l'étranger** : désactiver tout VPN pendant la collecte.
- Le site n'envoie pas son certificat TLS intermédiaire : on utilise `truststore` (vérification par Windows) plutôt que de désactiver la vérification.
- La collecte marque une pause d'une seconde entre les requêtes pour ne pas surcharger le serveur.

## Nettoyage et rendements (`src/build_returns.py`)

Produit deux tables dans `data/market.db` :

- **`returns`** : un rendement par titre et par séance (`ret`, `log_ret` sur le cours ajusté), le rendement du MASI (`mkt_ret`), et des indicateurs d'activité : `traded` (au moins un échange), `days_since_trade` (séances depuis le dernier échange), volumes et nombre de transactions.
- **`stock_liquidity`** : un profil par titre : part des séances actives, montant médian échangé, nombre médian de transactions, **illiquidité d'Amihud** (variation de prix par million de MAD échangé), classe de liquidité (`liquide` / `intermediaire` / `illiquide`) et indicateur `short_history` (moins de 120 séances).

Règles appliquées :
- Rendements calculés sur `adj_close`, reconstruit si besoin à partir du cours brut et du dernier facteur d'ajustement.
- Séances sans échange : conservées (rendement 0) mais marquées, car le prix n'y est pas « découvert ». Le rendement de la séance active suivante cumule plusieurs jours : voir `days_since_trade`.
- Séances où aucun titre n'a échangé retirées du calendrier (17/09/2026).
- Titres sans aucun échange exclus (DIS, DLM, SAM). Historique court : LPH, NRJ, T2S.
- Le rendement du MASI est recalculé à partir de sa valeur, sur le même calendrier que les actions.

Résultat : 80 titres, 733 séances, 54 878 lignes. Liquidité : 28 titres liquides, 40 intermédiaires et 12 illiquides.

## Rapprochement publications ↔ symboles (`src/map_issuers.py`)

Le nom de l'émetteur est extrait du titre de la publication (avant le séparateur `-`, `–` ou `:`), puis rapproché du symbole boursier en 3 niveaux :
1. **égalité après normalisation** (minuscules, sans accents ni ponctuation ni mots génériques comme « SA » ou « Group ») ;
2. **table d'alias manuelle** (`ALIASES`) : noms complets (« Banque Centrale Populaire » → BCP, « Maroc Telecom » → IAM) et émetteurs non cotés en actions (OCP, ONCF, Crédit Agricole du Maroc…) ;
3. **correspondance approximative** (`difflib`, seuil 0,85) pour les fautes de frappe (« Taqa Moocco » → TQM).

Résultat : 1 857 publications rattachées à un symbole (79 titres), 11 émetteurs non cotés, 2 titres sans émetteur identifiable. La colonne `match_method` indique la méthode utilisée.

**Limite** : la date de publication n'a pas d'heure. Un communiqué publié après la clôture ne peut affecter le cours que le lendemain : l'étude d'événements doit en tenir compte.

## Classification des publications (`src/classify_publications.py`)

Chaque publication reçoit un type d'événement (12 catégories, définies dans [labels/GUIDE_ETIQUETAGE.md](labels/GUIDE_ETIQUETAGE.md)), et deux indicateurs pour l'étude d'événements :
- `sensitive` : l'information peut faire bouger le cours ;
- `scheduled` : la date de l'information est prévisible (publications périodiques). Une réaction anormale **avant** une information **non prévisible** est le signal le plus fort de fuite d'information.

**Méthode**
1. **Jeu de test** : 150 publications tirées au hasard (100) ou parmi les formulations rares (50), étiquetées à la main **avant** l'écriture des règles (`labels/test_sample.csv`, tiré par `src/make_label_sample.py`).
2. **Règles** : expressions régulières testées dans un ordre de priorité.
3. **Modèle par supervision faible** : TF-IDF (mots et n-grammes de caractères) + régression logistique, entraîné sur les étiquettes des règles hors jeu de test. Il s'abstient (`autre`) quand sa confiance est inférieure à 0,5.
4. **Hybride** : la règle si elle reconnaît la publication, sinon le modèle.
5. **Corrections manuelles** (`OVERRIDES`) pour 3 publications où le même texte change de sens selon l'émetteur (changement de contrôle de BMCI). Elles sont appliquées après l'évaluation.

**Résultats sur le jeu de test**

| Méthode | Exactitude | F1 macro |
|---|---|---|
| Règles | 99,3 % | 0,982 |
| Modèle seul | 98,0 % | 0,866 |
| Hybride | 99,3 % | 0,982 |

**Interprétation honnête**
- Les objets des publications sont très standardisés : des règles bien écrites suffisent. Le modèle ne décide que pour 9 publications sur 1 870, et il se trompe sur les formulations jamais vues.
- Le score des règles est **un peu optimiste** : l'auteur a vu les titres du jeu de test en les étiquetant.
- L'examen des publications non reconnues a révélé une catégorie absente de la taxonomie initiale (`juridique_reglementaire`) : un modèle ne peut pas prédire une catégorie qu'il n'a jamais vue.
- La seule erreur du test (cession éventuelle de la participation de BNP Paribas dans BMCI) montre la limite d'une classification par le titre seul : le même mot (« cession », « acquisition ») n'a pas le même sens pour la société achetée et pour l'acheteur.

## Étude d'événements (`src/event_study.py`)

**Question** : le cours bouge-t-il avant que l'information soit publique ?

**Méthode**
- Événements : publications sensibles rattachées à un titre, dédoublonnées par (titre, jour 0) en gardant la plus sensible. Jour 0 = première séance à partir de la date de publication. Un événement est « contaminé » si une autre publication sensible du titre tombe dans les 10 séances qui précèdent.
- Fenêtres : estimation [-130, -11], avant [-10, -1] et [-5, -1], annonce [0, +1] (l'heure de publication est inconnue), après [+2, +10].
- **Modèle de marché trade-to-trade** (Maynes & Rumsey, 1993) : rendement du titre entre deux échanges, rendement du MASI sur le même intervalle, moindres carrés pondérés par la durée de l'intervalle. C'est indispensable pour les titres peu liquides.
- Événements **signés** par la réaction à l'annonce : une fuite se voit comme un mouvement avant l'annonce dans le même sens.
- Tests : Patell, BMP (Boehmer, Musumeci & Poulsen, 1991), rangs de Corrado (Campbell & Wasley, 1993), **dispersion** (SCAR² moyen, ≈ 1 sans information, indépendant du signe) et volume anormal.

**Échantillon** : 1 393 événements sensibles ; 302 écartés (moins de 60 séances actives pour l'estimation, surtout au premier semestre 2024 et sur les titres illiquides), 19 sans fenêtre d'annonce complète. Restent 1 053 événements, dont 911 non contaminés. Bêta médian 0,80 ; volatilité résiduelle médiane 1,9 % par séance.

**Résultats**
1. **Le marché réagit aux publications** : volume anormal de +0,28 écart-type à l'annonce (p < 0,001), et dispersion de 1,60 à l'annonce contre environ 0,9 en dehors.
2. **Pas de preuve de fuite généralisée.** Le mouvement signé avant l'annonce est légèrement **négatif** (-0,30 % sur [-5,-1]), et seulement pour les titres peu liquides : c'est l'artefact du **rebond bid-ask** (le dernier cours avant l'annonce est partagé par les deux fenêtres), pas une fuite.
3. Avant les publications **imprévisibles**, la dispersion atteint 1,39 (p = 0,01) contre 0,75 pour les prévisibles, mais **ce résultat n'est pas robuste** : il disparaît dès qu'on retire 2 événements sur 86 (Mann-Whitney p = 0,25).
4. Conclusion : les anomalies sont **concentrées sur quelques cas**. D'où un **score de suspicion par événement** (mouvement avant dans le sens de la nouvelle + volume anormal avant), qui sert à prioriser des alertes pour une analyse humaine.

**Cas à examiner (exemples)**
- SRM, août 2024 : +95 % en 10 séances avant les indicateurs du T2. Les données sont exactes : le titre passe de 110 à 653 MAD en un mois, à coups de +10 % par séance sur des volumes minuscules au départ. Ce profil relève plutôt de la détection d'anomalies que d'une fuite liée à cette publication.
- CMT, novembre 2025 : -18 % avant un communiqué sur un jugement du tribunal correctionnel, puis -15 % à l'annonce (mouvement avant dans le sens de la nouvelle).
- DHO, avril 2024 : +20 % en 5 séances avant l'annonce d'une cession de participation, avec un volume anormal.

**Limites**
- Une anomalie statistique n'est pas une infraction : rumeurs, informations publiques diffusées par d'autres canaux ou anticipations d'analystes peuvent l'expliquer.
- Les dividendes ne sont pas ajustés : le jour de détachement crée un rendement anormal négatif.
- Pour une opération en plusieurs étapes (annonce, visa, résultats), seule la première publication est un vrai « événement d'information » ; elles ne sont pas encore regroupées.
- La dispersion hors annonce est inférieure à 1 (0,75 à 0,95) : la volatilité estimée est un peu trop forte, et les tests sont donc légèrement conservateurs.

Tables produites : `es_events` (un événement par ligne, avec CAR, SCAR, volumes anormaux et score de suspicion), `es_daily` (rendement anormal moyen signé par jour d'événement), `es_tests` (résultats des tests).

## Détection d'anomalies (`src/anomaly_detection.py`)

**Objectif** : repérer chaque jour, pour chaque titre, les comportements anormaux, **sans dépendre des publications** (l'étude d'événements ne voit que ce qui se passe autour d'elles).

**Variables** : chaque schéma de manipulation connu devient une variable. Chaque titre est comparé à **son propre historique** des 60 séances actives précédentes, calculé « au point dans le temps » (aucune information future).

| Variable | Schéma visé |
|---|---|
| `f_ret` | mouvement brutal sans raison de marché (excès trade-to-trade du MASI, standardisé) |
| `f_cum5`, `f_cum20` | flambée sur plusieurs séances (*pump*) |
| `f_streak` | série de séances dans le même sens |
| `f_limit5` | plafonds de variation (±10 %) enchaînés |
| `f_vol` | volume inhabituel |
| `f_impact` | gros mouvement sur un volume minuscule (illiquidité d'Amihud du jour) |
| `f_ntrades` | cours fixé par très peu de transactions |
| `f_stale` | reprise de cotation après une longue absence |

**Méthodes** : règle par z-score (référence), Isolation Forest, LOF ; score final = moyenne des rangs ; **alerte = 1 % des séances les plus anormales**. Les alertes à moins de 5 séances d'écart forment un **épisode**. Chaque alerte est expliquée par ses variables les plus extrêmes (`reasons`).

**Validation** (sans étiquettes, donc indirecte)
- **Cas connus détectés** : reprise de cotation de CMT (8/8 séances en alerte), flambée de SRM (14 alertes), CMT nov. 2025, DHO avr. 2024. Cette validation est en partie circulaire, car ces cas viennent de nos propres analyses.
- **Biais de liquidité contrôlé** : les titres illiquides représentent 6,5 % des séances et 7,8 % des alertes.
- **Lien avec l'information** : les alertes tombent 1,9 fois plus souvent près d'une publication (14,6 % contre 7,7 %). 81 % des épisodes n'ont aucune publication sensible autour.
- **LOF et variables discrètes** : appliqué à toutes les variables, LOF signalait des combinaisons simplement rares de valeurs entières (99,8 % des séances ont un doublon exact sur les variables discrètes). Il travaille donc uniquement sur les variables continues. Son accord avec les autres méthodes reste faible (Jaccard 0,10 contre 0,57 entre z-score et Isolation Forest), car il cherche des anomalies **locales**.

**Résultats** : 44 526 séances notées, 446 alertes, 270 épisodes. Exemples :
- **SRM, juillet-août 2024** : 21 séances en alerte, 14 au plafond, excès de rendement de +146 %.
- **Juin-juillet 2025, plusieurs petites valeurs** : INV enchaîne 10 séances à +10 % puis 5 à -10 % ; STR suit le même profil. Le **03/07/2025**, CRS, INV, MDP et STR tombent tous au plafond bas, alors que le MASI monte (+0,39 %). C'est un profil de *pump and dump* **synchronisé** sur plusieurs titres.
- **ZDJ, septembre 2024** : 20 séances de hausse consécutives, sur des volumes très faibles.

**Limites**
- Aucune étiquette fiable : la validation sur des cas sanctionnés par l'AMMC reste à faire. Les décisions publiées portent souvent sur des périodes antérieures aux 3 ans de données disponibles.
- Le seuil de 1 % est un choix de capacité de traitement (environ 3 alertes par semaine), pas une vérité statistique.
- Les modèles sont ajustés sur toute la période. En production, il faudrait les ré-entraîner régulièrement sur le passé seul.
- Les mouvements coordonnés entre titres ne sont visibles qu'a posteriori : une extension naturelle est la détection de **groupes de titres** qui bougent ensemble.

Tables produites : `anomaly_days` (scores par titre et séance active), `anomaly_episodes` (épisodes classés).

## Tableau de bord (`app/dashboard.py`)

```
streamlit run app/dashboard.py
```
Puis ouvrir http://localhost:8501 (le serveur n'écoute que sur ce PC, voir `.streamlit/config.toml`).

| Page | Contenu |
|---|---|
| Vue d'ensemble | Chiffres clés et 10 épisodes prioritaires |
| Épisodes d'alerte | Liste filtrable (période, liquidité, avec ou sans publication, durée minimale). Cliquer une ligne prépare la fiche du titre |
| Fiche titre | Cours ajusté avec alertes (⚠, rouge) et publications sensibles (▲, orange), montant échangé dans un graphique séparé, tableaux des alertes et des publications |
| Étude d'événements | Rendement anormal cumulé moyen, prévisibles contre imprévisibles, tests statistiques, 20 événements les plus atypiques |

Choix de présentation : une seule échelle par graphique (cours et volume séparés, jamais de double axe) ; palette validée pour le daltonisme ; la couleur des alertes est toujours doublée d'un symbole et d'un libellé ; chaque graphique a sa table de données. Le tableau de bord n'effectue aucun calcul : il lit `data/market.db`.

**Tests** : `python tests/test_dashboard.py` exécute les 4 pages sans navigateur (`streamlit.testing.AppTest`), vérifie le filtre « sans publication » et la fiche d'un titre.

## Ordre d'exécution

```
python src/collect_prices.py
python src/collect_indices.py
python src/build_returns.py
python src/collect_publications.py
python src/map_issuers.py
python src/classify_publications.py
python src/event_study.py
python src/anomaly_detection.py
streamlit run app/dashboard.py
```

## Installation
```
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```
