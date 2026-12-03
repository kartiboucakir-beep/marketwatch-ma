"""
Collecte de l'historique des indices de la Bourse de Casablanca (3 dernières années).

Pourquoi : pour calculer un rendement "anormal", il faut savoir ce qu'aurait fait
le titre si seul le marché avait bougé. Le marché, c'est l'indice :
  - MASI   : indice de prix de toutes les actions (référence principale)
  - MASIR  : MASI "rentabilité brute", dividendes réinvestis
  - MSI20  : les 20 valeurs les plus liquides
  - indices sectoriels (BANK, ASSUR...) : pour comparer un titre à son secteur

Source : API interne du site (celle de la page Market Data > Indices).

Usage :
    python src/collect_indices.py              # tous les indices
    python src/collect_indices.py MASI MASIR   # seulement ceux-ci
"""

import json
import sqlite3
import sys
import time

import pandas as pd

# On réutilise la connexion, le contrôle des certificats et les chemins du script des cours.
from collect_prices import BASE_URL, DB_PATH, PAUSE_SECONDS, ROOT, get

INDEX_API = BASE_URL + "/api/boursenova/indices/historical"
INDEX_PAGE = BASE_URL + "/market-data/indices"
RAW_DIR = ROOT / "data" / "raw" / "indices"


def list_indices():
    """Lit la liste des codes d'indice dans le menu déroulant de la page Indices."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(get(INDEX_PAGE).text, "lxml")
    select = soup.find("select", id="filter-idx-code")
    return {o["value"]: o.get_text(strip=True) for o in select.find_all("option") if o.get("value")}


def fetch_index(code):
    """Une seule requête suffit : l'API renvoie toute la période d'un coup."""
    return get(INDEX_API, {"code": code, "period": "3y"}).json()["items"]


def to_dataframe(code, items):
    rows = []
    for it in items:
        idx = it["indices"][code]
        rows.append({
            "date": pd.to_datetime(it["seance"], format="%d/%m/%Y"),
            "code": code,
            "name": idx["libelle"]["fr"],
            "value": idx["valeur"],
            "high": idx["plusHaut"],
            "low": idx["plusBas"],
            "change_pct": idx["variation"],  # variation du jour, en %
        })
    return pd.DataFrame(rows).sort_values("date").reset_index(drop=True)


def main():
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    indices = list_indices()
    print(f"{len(indices)} indices trouvés sur le site")

    codes = sys.argv[1:] or sorted(indices)
    frames = []
    for i, code in enumerate(codes, 1):
        items = fetch_index(code)
        # Les codes peuvent contenir "&" ou "/" (ex. "B&MC") : on les rend sûrs pour un nom de fichier.
        safe = code.replace("&", "_").replace("/", "_")
        (RAW_DIR / f"{safe}.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        print(f"[{i}/{len(codes)}] {code} ({indices.get(code, '?')}) -> {len(items)} séances")
        if items:
            frames.append(to_dataframe(code, items))
        time.sleep(PAUSE_SECONDS)

    data = pd.concat(frames, ignore_index=True)
    with sqlite3.connect(DB_PATH) as con:
        data.to_sql("indices", con, if_exists="replace", index=False)
    print(f"\n{len(data)} lignes enregistrées dans {DB_PATH.relative_to(ROOT)} (table 'indices')")


if __name__ == "__main__":
    main()
