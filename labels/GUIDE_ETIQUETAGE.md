# Guide d'étiquetage des publications

Chaque publication reçoit **une seule** catégorie : celle de l'information la plus importante qu'elle contient.

| Catégorie | Contenu | Sensible | Prévisible |
|---|---|---|---|
| `resultats_annuels` | Résultats annuels, CP financier annuel, rapport financier annuel publié avec les résultats | oui | oui |
| `resultats_semestriels` | Résultats du 1er semestre | oui | oui |
| `indicateurs_trimestriels` | Indicateurs trimestriels (chiffre d'affaires, endettement…) | oui | oui |
| `profit_warning` | Avertissement sur résultats | oui | non |
| `opa_fusion` | OPA, OPR, fusion, rapprochement, changement de contrôle, cession du bloc de contrôle, restructuration de l'actionnariat | oui | non |
| `operation_capital` | Offre de titres : augmentation de capital, introduction en bourse, offre de vente au public (OPV), emprunt obligataire, rachat d'actions (annonce, visa AMMC, note d'opération, résultats) | oui | non |
| `acquisition_strategie` | Acquisition, cession, apport d'actifs, partenariat ou accord stratégique, plan d'investissement, réorganisation, plan stratégique, financement de projet, annonce d'activité majeure (mise en production, inauguration d'usine) | oui | non |
| `juridique_reglementaire` | Décision de justice, contrôle fiscal ou de l'Office des Changes, décision du Conseil de la concurrence, sanction | oui | non |
| `dividende` | Paiement de dividende ou de rendement trimestriel | moyen | oui |
| `gouvernance_ag` | Convocation ou CP post-AG (y compris rectificatifs, erratums, AG des obligataires), conseil d'administration, nominations | non | — |
| `documentation` | Rapport annuel ou document de référence publié seul, erratum sur un document financier | non | — |
| `autre` | Ce qui n'entre nulle part | ? | — |

## Conventions pour les cas ambigus

- **Titre combiné** : on prend l'élément le plus sensible. « Résultats financiers 2025 et avis de convocation à l'AGO » → `resultats_annuels`.
- **Fusion réalisée par augmentation de capital** (« augmentation de capital … par fusion-absorption ») → `opa_fusion` : la fusion est l'information de fond.
- **Cession d'une participation de contrôle** dans la société cotée elle-même (ex. BNP Paribas et BMCI) → `opa_fusion`. Cession d'une filiale par la société cotée → `acquisition_strategie`.
- **Étapes d'une même opération** (annonce, visa AMMC, note d'opération, résultats) : même catégorie. L'étude d'événements retiendra la **première** publication de l'opération.
- **CP post conseil d'administration** sans autre précision → `gouvernance_ag`.

Étiquettes du jeu de test : `test_sample.csv`, établies avant l'écriture des règles de classification. La catégorie `juridique_reglementaire` a été ajoutée après coup, en examinant les publications non reconnues du corpus d'entraînement ; aucune publication du jeu de test n'en relève.
