"""
Rapprochement des émetteurs des publications avec les symboles boursiers.

Problème : les titres des publications sont saisis à la main. Un même émetteur
apparaît sous plusieurs formes ("Label Vie", "Label'Vie", "LabelVie"), avec des
fautes de frappe ("Taqa Moocco") ou sous son nom complet ("Banque Centrale Populaire"
pour BCP). Certains émetteurs ne sont pas des actions cotées (OCP, ONCF...).

Méthode en 3 niveaux :
  1. normalisation (minuscules, sans accents ni ponctuation ni mots génériques)
     puis égalité exacte avec le nom ou le symbole d'une action ;
  2. table d'alias écrite à la main (ALIASES) pour ce qu'aucun algorithme ne devine ;
  3. correspondance approximative (difflib) pour les fautes de frappe, avec un seuil
     élevé pour éviter les faux rapprochements.

Entrée  : tables `publications` et `prices` de data/market.db
Sortie  : colonnes `issuer`, `subject`, `symbol`, `match_method` ajoutées à `publications`
"""

import difflib
import re
import sqlite3
import unicodedata

import pandas as pd

from collect_prices import DB_PATH
from collect_publications import split_title

# Mots qui n'aident pas à identifier un émetteur.
GENERIC_WORDS = {"sa", "s", "a", "sca", "group", "groupe", "holding", "company", "ste", "societe"}

# Alias écrits à la main : nom normalisé -> symbole (None = émetteur non coté en actions).
ALIASES = {
    "cih bank": "CIH",
    "adooha": "ADH",
    "banque centrale populaire": "BCP",
    "banque marocaine pour le commerce et l industrie": "BCI",
    "maroc telecom": "IAM",
    "marsa maroc": "MSA",
    "addoha": "ADH",
    "ennakl automobiles": "NKL",
    "lafarge holcim": "LHM",
    "hightech payment systems": "HPS",
    "credit du maroc": "CDM",
    "compagnie miniere de touissit": "CMT",
    "compagnie de transports au maroc": "CTM",
    "generale des travaux du maroc": "GTM",
    "travaux generaux de construction de casablanca": "TGC",
    "travaux generaux de constructions de casablanca": "TGC",
    "de travaux de realisation d ouvrages et de construction industrielle": "STR",
    "stroc": "STR",
    "metallurgique d imiter": "SMI",
    "maghrebine de monetique": "S2M",
    "maghrebine de monetique maghrebine de monetique": "S2M",
    "sanlamallianz maroc": "SAH",
    "boissons du maroc": "SBM",
    "des boissons du maroc": "SBM",
    "de realisations mecaniques": "SRM",
    "residence dar saada": "RDS",
    "cash plus": "CAP",
    # Émetteurs non cotés en actions (obligations, entreprises publiques) ou instruments de marché
    "ocp": None,
    "oncf": None,
    "credit agricole du maroc": None,
    "saham bank": None,
    "fonds d equipement communal": None,
    "indice masi": None,
    "future sur masi 20": None,
}

FUZZY_THRESHOLD = 0.85


def normalize(name):
    name = name.replace("’", "'")  # apostrophe typographique -> apostrophe droite
    name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    name = re.sub(r"[^a-z0-9]+", " ", name.lower())
    return " ".join(w for w in name.split() if w not in GENERIC_WORDS)


def build_reference(con):
    """Noms normalisés connus -> symbole, à partir de la liste des actions."""
    stocks = pd.read_sql("SELECT DISTINCT symbol, name FROM prices", con)
    ref = {}
    for symbol, name in stocks.values:
        ref[normalize(name)] = symbol
        ref[normalize(symbol)] = symbol
    return ref


def match(issuer, ref):
    """Renvoie (symbole, méthode). symbole = None si non coté ou non trouvé."""
    if pd.isna(issuer):  # pandas stocke les valeurs absentes en NaN, pas en None
        return None, "sans_emetteur"
    key = normalize(issuer)
    if key in ref:
        return ref[key], "exact"
    if key in ALIASES:
        return ALIASES[key], "alias" if ALIASES[key] else "non_cote"
    best = difflib.get_close_matches(key, list(ref), n=1, cutoff=FUZZY_THRESHOLD)
    if best:
        return ref[best[0]], "approximatif"
    return None, "non_trouve"


def main():
    with sqlite3.connect(DB_PATH) as con:
        pubs = pd.read_sql("SELECT * FROM publications", con, parse_dates=["date"])
        ref = build_reference(con)

        pubs[["issuer", "subject"]] = pubs["title"].apply(lambda t: pd.Series(split_title(t)))
        pubs[["symbol", "match_method"]] = pubs["issuer"].apply(lambda i: pd.Series(match(i, ref)))
        pubs.to_sql("publications", con, if_exists="replace", index=False)

    print(pubs["match_method"].value_counts().to_string())
    fuzzy = pubs[pubs["match_method"] == "approximatif"][["issuer", "symbol"]].drop_duplicates()
    print("\nRapprochements approximatifs (à relire) :")
    print(fuzzy.sort_values("symbol").to_string(index=False))
    missing = pubs[pubs["match_method"].isin(["non_trouve", "sans_emetteur"])]
    print(f"\nNon rapprochés : {len(missing)}")
    print(missing["title"].str.slice(0, 90).to_string(index=False))


if __name__ == "__main__":
    main()
