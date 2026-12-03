"""
Tire l'échantillon de publications à étiqueter à la main (jeu de test du classifieur).

Pourquoi un jeu de test fait main : les règles et le modèle doivent être évalués sur
des étiquettes indépendantes d'eux. L'échantillon est créé AVANT d'écrire les règles.

Composition : 100 publications au hasard (reflète la réalité, dominée par les
publications périodiques) + 50 parmi les formulations rares (sinon les catégories
rares comme les OPA ou les profit warnings seraient absentes du test).

Sortie : labels/test_sample.csv, colonne `label` à remplir à la main.
"""

import sqlite3

import pandas as pd

from collect_prices import DB_PATH, ROOT

OUT = ROOT / "labels" / "test_sample.csv"
SEED = 42


def main():
    with sqlite3.connect(DB_PATH) as con:
        pubs = pd.read_sql("SELECT rowid AS pub_id, date, symbol, doc_type, subject "
                           "FROM publications WHERE symbol IS NOT NULL", con)

    # Formulation "générique" : chiffres remplacés, pour repérer les objets rares.
    pattern = pubs["subject"].str.lower().str.replace(r"\d+", "<n>", regex=True)
    is_rare = pattern.map(pattern.value_counts()) <= 2

    random_part = pubs.sample(100, random_state=SEED)
    rare_part = pubs[is_rare & ~pubs.index.isin(random_part.index)].sample(50, random_state=SEED)
    sample = pd.concat([random_part.assign(source="aleatoire"), rare_part.assign(source="rare")])
    sample["label"] = ""

    OUT.parent.mkdir(exist_ok=True)
    sample.to_csv(OUT, index=False, encoding="utf-8-sig")  # utf-8-sig : lisible dans Excel
    print(f"{len(sample)} publications écrites dans {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
