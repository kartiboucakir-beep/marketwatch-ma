"""
Collecte des cours journaliers des actions de la Bourse de Casablanca.

Source : l'API interne du site casablanca-bourse.com, celle qu'utilise la page
"Market Data > Cours". Elle renvoie du JSON (une ligne par séance).

Limite connue : l'API ne fournit que les 3 dernières années d'historique.

Usage :
    python src/collect_prices.py              # toutes les actions
    python src/collect_prices.py AKT ATW IAM  # seulement ces symboles
"""

import json
import re
import sqlite3
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import requests
import truststore

# Le site n'envoie pas son certificat intermédiaire : on laisse Windows vérifier
# le certificat (il sait compléter la chaîne), plutôt que de désactiver la vérification.
truststore.inject_into_ssl()

BASE_URL = "https://www.casablanca-bourse.com"
LIST_PAGE = BASE_URL + "/market-data/cours"
HISTORY_API = BASE_URL + "/api/boursenova/stock-historical"

ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw" / "prices"
DB_PATH = ROOT / "data" / "market.db"

# Pause entre deux requêtes : on ne surcharge pas le serveur de la Bourse.
PAUSE_SECONDS = 1.0

session = requests.Session()
session.headers["User-Agent"] = "Mozilla/5.0 (projet academique INSEA)"


def get(url, params=None, retries=3):
    """Requête GET avec quelques nouvelles tentatives en cas d'erreur réseau."""
    for attempt in range(1, retries + 1):
        try:
            r = session.get(url, params=params, timeout=30)
            r.raise_for_status()
            return r
        except requests.RequestException as e:
            if attempt == retries:
                raise
            print(f"  erreur ({e}), nouvel essai dans {2 * attempt} s")
            time.sleep(2 * attempt)


def list_stocks():
    """
    Récupère la liste des actions cotées.
    Elle est incluse dans le HTML de la page Cours sous forme de JSON :
    "actions":[{"symbol":"AKT  ","label":{"fr":"AKDITAL",...}}, ...]
    La page contient aussi les listes "droits", "obligations" et "futures" :
    on ne lit que le bloc "actions".
    """
    html = get(LIST_PAGE).text
    block = re.search(r'"actions":\[(.*?)\]', html, re.S).group(1)
    pattern = r'\{"symbol":"([^"]+)","label":\{"fr":"([^"]+)"'
    stocks = {}
    for symbol, name in re.findall(pattern, block):
        stocks[symbol.strip()] = json.loads(f'"{name}"')  # décode les \uXXXX
    return stocks


def fetch_history(symbol, start, end, adjusted=False):
    """
    Télécharge toutes les séances d'un symbole entre start et end (pagination).

    adjusted=True : cours ajustés des opérations sur le capital (divisions d'actions,
    attributions gratuites, augmentations de capital). Sans eux, une division 1 pour 10
    ressemble à un krach de -90 %. Attention : les dividendes ne sont PAS ajustés.
    """
    items, page = [], 1
    while True:
        params = {
            "instrument": symbol,
            "market": "comptant",
            "type": "actions",
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "pageNumber": page,
            "pageSize": 1000,
        }
        if adjusted:
            params["isCoursAjuste"] = "true"
        data = get(HISTORY_API, params).json()
        items += data["items"]
        if len(items) >= data["totalCount"] or not data["items"]:
            return items
        page += 1
        time.sleep(PAUSE_SECONDS)


def to_dataframe(items):
    """Transforme le JSON brut en tableau propre, avec des noms de colonnes clairs."""
    rows = [
        {
            "date": pd.to_datetime(it["seance"], format="%d/%m/%Y"),
            "symbol": it["symbol"].strip(),
            "name": it["libelle"]["fr"],
            "open": it["ouverture"],
            "high": it["plusHaut"],
            "low": it["plusBas"],
            "close": it["dernierCours"],
            "shares_traded": it["titresEchanges"],
            "value_traded_mad": it["volumeEchanges"],
            "n_trades": it["nbTransactions"],
            "market_cap_mad": it["capitalisation"],
        }
        for it in items
    ]
    return pd.DataFrame(rows).sort_values("date").reset_index(drop=True)


def main():
    RAW_DIR.mkdir(parents=True, exist_ok=True)

    # L'API refuse une date de début de plus de 3 ans : on prend 3 ans moins 1 jour.
    end = date.today()
    start = end - timedelta(days=3 * 365 - 1)

    stocks = list_stocks()
    print(f"{len(stocks)} actions trouvées sur le site")

    symbols = sys.argv[1:] or sorted(stocks)
    frames = []
    for i, sym in enumerate(symbols, 1):
        print(f"[{i}/{len(symbols)}] {sym} ({stocks.get(sym, '?')})", end=" ")
        items = fetch_history(sym, start, end)
        time.sleep(PAUSE_SECONDS)
        adj_items = fetch_history(sym, start, end, adjusted=True)
        # 1) on garde les réponses brutes, pour pouvoir refaire le nettoyage sans recollecter
        (RAW_DIR / f"{sym}.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
        (RAW_DIR / f"{sym}_ajuste.json").write_text(json.dumps(adj_items, ensure_ascii=False), encoding="utf-8")
        print(f"-> {len(items)} séances")
        if items:
            df = to_dataframe(items)
            adj = to_dataframe(adj_items)[["date", "close"]].rename(columns={"close": "adj_close"})
            frames.append(df.merge(adj, on="date", how="left"))
        time.sleep(PAUSE_SECONDS)

    # 2) on stocke le tableau propre dans une base SQLite (un seul fichier, requêtable en SQL)
    prices = pd.concat(frames, ignore_index=True)
    with sqlite3.connect(DB_PATH) as con:
        prices.to_sql("prices", con, if_exists="replace", index=False)
    print(f"\n{len(prices)} lignes enregistrées dans {DB_PATH.relative_to(ROOT)} (table 'prices')")


if __name__ == "__main__":
    main()
