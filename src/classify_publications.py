"""
Classification des publications des émetteurs par type d'événement.

Deux approches, comparées sur un jeu de test étiqueté à la main (labels/test_sample.csv) :

  1. RÈGLES : expressions régulières sur l'objet de la publication, testées dans un
     ordre de priorité (la première qui correspond l'emporte). Transparentes et explicables.

  2. MODÈLE (supervision faible) : TF-IDF + régression logistique, entraîné sur les
     étiquettes produites par les règles (hors jeu de test). Les règles jouent le rôle
     d'étiqueteur imparfait ; le modèle peut généraliser aux formulations qu'elles ratent.

  Classement final : la règle quand elle reconnaît la publication, sinon le modèle.

Entrée  : table `publications` (après map_issuers.py)
Sortie  : colonnes event_type, event_rule, event_model, sensitive, scheduled ajoutées à `publications`
"""

import re
import sqlite3
import unicodedata

import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, f1_score
from sklearn.pipeline import make_pipeline, make_union

from collect_prices import DB_PATH, ROOT

TEST_PATH = ROOT / "labels" / "test_sample.csv"

# (catégorie, motif). Ordre = priorité. Les motifs sont écrits SANS accents :
# le texte est normalisé avant la recherche (voir normalize).
RULES = [
    ("autre", r"^(cp|communique de presse)$"),  # titre vide de sens : contenu dans le PDF seulement
    ("profit_warning", r"profit warning|avertissement sur (les )?resultats"),
    ("juridique_reglementaire", r"jugement|tribunal|cour d.appel|controle fiscal|office des changes"
                                r"|conseil de la concurrence|amende|sanction|litige|redressement"),
    ("opa_fusion", r"\bop[ar]\b|offre publique|fusion|absorption|changement de controle|prise de controle"
                   r"|rapprochement|actionnariat"),
    ("operation_capital", r"augmentation (du |de )?capital|introduction en bourse|emprunt obligataire"
                          r"|emission (d.(actions|obligations)|obligataire)|programme (d.emission|de rachat)"
                          r"|rachat d.actions|\bdps\b|note d.operation|offre de vente|\bopv\b"),
    ("dividende", r"dividende|rendements? trimestriels?"),
    ("documentation", r"document de reference|rapport annuel|erratum (?!.*convocation)(?!.*\bag)"),
    ("resultats_semestriels", r"semestre|semestriel|\brfs\b"),
    ("resultats_annuels", r"resultats (financiers |annuels )?(\d{4}|annuels)|resultats annuels|\brfa\b"
                          r"|rapport financier annuel|resultats? financiers?"),
    ("indicateurs_trimestriels", r"indicateurs|trimestre"),
    ("gouvernance_ag", r"\bag[oem]?\b|assemblee|convocation|conseil d.administration|conseil de surveillance"
                       r"|\bca\b|nomination|gouvernance|directoire|administrateur|directeur general|president"),
    ("acquisition_strategie", r"acqui|cession|ceder|apport|partenariat|accord|convention|investissement"
                              r"|strategi|reorganisation|contrat|financement|projet|vision|memorandum"
                              r"|groupement|bouclage|inauguration|lancement|production|developpement"
                              r"|ouverture du capital|participation|reseau"),
]

# Corrections manuelles : (symbole, extrait du titre, catégorie). Pour les cas où le même
# texte a un sens différent selon l'émetteur. Ex. : "acquisition de la BMCI par Holmarcom"
# est un changement de contrôle pour BMCI (BCI), mais une acquisition de groupe pour AtlantaSanad.
# Appliquées APRÈS l'évaluation, pour ne pas gonfler le score du jeu de test.
OVERRIDES = [
    ("BCI", "cession éventuelle de la participation de BNP", "opa_fusion"),
    ("BCI", "BNP Paribas et Holmarcom", "opa_fusion"),
    ("BCI", "participation par Holmarcom", "opa_fusion"),
]

# En dessous de cette probabilité, le modèle s'abstient : la publication reste "autre".
# (ex. "Communiqué de presse" : le titre ne dit rien du contenu, il faudrait lire le PDF)
MIN_CONFIDENCE = 0.5

# Propriétés de chaque catégorie, utilisées par l'étude d'événements.
SENSITIVE = {"resultats_annuels", "resultats_semestriels", "indicateurs_trimestriels", "profit_warning",
             "opa_fusion", "operation_capital", "acquisition_strategie", "juridique_reglementaire"}
SCHEDULED = {"resultats_annuels", "resultats_semestriels", "indicateurs_trimestriels", "dividende"}


def normalize(text):
    """Minuscules, sans accents, apostrophes unifiées : 'Réalisation d’un' -> 'realisation d'un'."""
    text = text.replace("’", "'").lower()
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def classify_rules(subject):
    s = normalize(subject)
    for label, pattern in RULES:
        if re.search(pattern, s):
            return label
    return "autre"


def build_model():
    """
    TF-IDF sur les mots (1 à 2 mots consécutifs) ET sur des morceaux de 3 à 5 caractères.
    Les morceaux de caractères rendent le modèle robuste aux fautes et aux variantes
    ("acquisition" / "acquistion", "trimestre" / "trimestriel").
    """
    features = make_union(
        TfidfVectorizer(preprocessor=normalize, ngram_range=(1, 2), min_df=2),
        TfidfVectorizer(preprocessor=normalize, analyzer="char_wb", ngram_range=(3, 5), min_df=2),
    )
    # class_weight="balanced" : sinon le modèle ignorerait les classes rares (OPA, profit warning).
    return make_pipeline(features, LogisticRegression(max_iter=2000, class_weight="balanced", C=5))


def predict_with_abstention(model, texts):
    """Prédiction du modèle, ou "autre" si sa confiance est sous MIN_CONFIDENCE."""
    proba = model.predict_proba(texts)
    labels = model.classes_[proba.argmax(axis=1)]
    return pd.Series(labels).where(proba.max(axis=1) >= MIN_CONFIDENCE, "autre").values


def evaluate(test, column):
    y_true, y_pred = test["label"], test[column]
    acc = (y_true == y_pred).mean()
    macro_f1 = f1_score(y_true, y_pred, average="macro", zero_division=0)
    return acc, macro_f1


def main():
    with sqlite3.connect(DB_PATH) as con:
        pubs = pd.read_sql("SELECT * FROM publications", con, parse_dates=["date"])
    test = pd.read_csv(TEST_PATH, parse_dates=["date"])

    # 1) Règles, sur toutes les publications
    pubs["event_rule"] = pubs["subject"].apply(classify_rules)

    # 2) Modèle entraîné sur les étiquettes des règles, SANS le jeu de test ni les "autre"
    test_keys = set(zip(test["date"], test["symbol"], test["subject"]))
    in_test = pd.Series([k in test_keys for k in zip(pubs["date"], pubs["symbol"], pubs["subject"])])
    train = pubs[~in_test & (pubs["event_rule"] != "autre")]
    model = build_model().fit(train["subject"], train["event_rule"])
    pubs["event_model"] = predict_with_abstention(model, pubs["subject"])

    # 3) Hybride : la règle si elle a reconnu la publication, sinon le modèle
    pubs["event_type"] = pubs["event_rule"].where(pubs["event_rule"] != "autre", pubs["event_model"])

    # 4) Évaluation sur le jeu de test étiqueté à la main
    test["rules"] = test["subject"].apply(classify_rules)
    test["model"] = predict_with_abstention(model, test["subject"])
    test["hybrid"] = test["rules"].where(test["rules"] != "autre", test["model"])
    print(f"Entraînement du modèle : {len(train)} publications étiquetées par les règles\n")
    print(f"{'méthode':10s} {'exactitude':>10s} {'F1 macro':>9s}")
    for col in ["rules", "model", "hybrid"]:
        acc, f1 = evaluate(test, col)
        print(f"{col:10s} {acc:10.1%} {f1:9.3f}")
    print("\nDétail par catégorie (hybride) :")
    print(classification_report(test["label"], test["hybrid"], zero_division=0))
    errors = test[test["label"] != test["hybrid"]]
    print("Erreurs de l'hybride :")
    for _, r in errors.iterrows():
        print(f"  attendu {r.label:24s} obtenu {r.hybrid:24s} | {r.subject[:80]}")

    # 5) Corrections manuelles, puis propriétés des catégories
    for symbol, extract, label in OVERRIDES:
        hit = (pubs["symbol"] == symbol) & pubs["subject"].str.contains(extract, regex=False)
        print(f"Correction manuelle {symbol} -> {label} : {hit.sum()} publication(s)")
        pubs.loc[hit, "event_type"] = label
    pubs["sensitive"] = pubs["event_type"].isin(SENSITIVE).astype(int)
    pubs["scheduled"] = pubs["event_type"].isin(SCHEDULED).astype(int)

    with sqlite3.connect(DB_PATH) as con:
        pubs.to_sql("publications", con, if_exists="replace", index=False)
    print(f"\nRépartition finale ({len(pubs)} publications) :")
    print(pubs["event_type"].value_counts().to_string())


if __name__ == "__main__":
    main()
