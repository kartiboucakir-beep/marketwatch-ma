"""
Collecte de la liste des publications des émetteurs (communiqués, résultats, annonces...).

Pourquoi : l'étude d'événements a besoin de savoir QUAND une information a été
rendue publique. Si le cours ou le volume bouge anormalement AVANT cette date,
c'est un signal possible de fuite d'information (délit d'initié).

Source : page "Publications émetteurs" du site de la Bourse de Casablanca
(HTML généré côté serveur, 16 publications par page, de la plus récente à la plus ancienne).

Usage :
    python src/collect_publications.py               # depuis le 1er décembre 2023
    python src/collect_publications.py 2022-01-01    # depuis une autre date
"""

import re
import sqlite3
import sys
import time
from datetime import date

import pandas as pd
from bs4 import BeautifulSoup

from collect_prices import BASE_URL, DB_PATH, PAUSE_SECONDS, ROOT, get

PUB_PAGE = BASE_URL + "/apropos/publications/emetteurs"
RAW_DIR = ROOT / "data" / "raw" / "publications"
DEFAULT_START = date(2023, 12, 1)  # début de nos séries de cours


def parse_page(html):
    """Extrait les publications d'une page : date, type, titre, lien du PDF."""
    soup = BeautifulSoup(html, "lxml")
    rows = []
    for card in soup.select("article.pub-card"):
        link = card.select_one("a.btn-download")
        rows.append({
            "date": card.select_one(".pub-date").get_text(strip=True),
            "doc_type": card.select_one(".pub-type-badge").get_text(strip=True),
            "title": card.select_one(".pub-title").get_text(" ", strip=True),
            "pdf_url": BASE_URL + link["href"] if link else None,
        })
    return rows


def split_title(title):
    """
    "Cosumar - CP relatif aux indicateurs du 3ème trimestre 2026"
      -> émetteur "Cosumar", objet "CP relatif aux indicateurs du 3ème trimestre 2026"
    On coupe au premier séparateur. Les titres en utilisent plusieurs : " - ", " – "
    (tiret long), "- " (tiret collé au nom), " : " ou ": ". Un tiret entouré de lettres
    (nom composé) n'est pas un séparateur.
    """
    parts = re.split(r"\s*[–:]\s+|\s+-\s*|\s*-\s+", title, maxsplit=1)
    if len(parts) == 2 and parts[0].strip():
        return parts[0].strip(), parts[1].strip()
    return None, title.strip()


def main():
    start = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_START
    RAW_DIR.mkdir(parents=True, exist_ok=True)

    rows, page = [], 0
    while True:
        html = get(PUB_PAGE, {"type": "All", "page": page}).text
        # On garde le HTML brut de chaque page, pour pouvoir le ré-analyser sans recollecter.
        (RAW_DIR / f"page_{page:04d}.html").write_text(html, encoding="utf-8")
        found = parse_page(html)
        if not found:
            break
        rows += found
        oldest = found[-1]["date"]
        print(f"page {page}: {len(found)} publications, jusqu'au {oldest}")
        if date.fromisoformat(oldest) < start:  # pages triées du plus récent au plus ancien
            break
        page += 1
        time.sleep(PAUSE_SECONDS)

    pubs = pd.DataFrame(rows)
    pubs["date"] = pd.to_datetime(pubs["date"])
    pubs = pubs[pubs["date"] >= pd.Timestamp(start)]
    pubs[["issuer", "subject"]] = pubs["title"].apply(lambda t: pd.Series(split_title(t)))
    # Une même publication peut apparaître deux fois si le site ajoute un document pendant
    # la collecte (tout décale d'une position) : on dédoublonne.
    pubs = pubs.drop_duplicates(subset=["date", "title", "pdf_url"]).reset_index(drop=True)

    with sqlite3.connect(DB_PATH) as con:
        pubs.to_sql("publications", con, if_exists="replace", index=False)
    print(f"\n{len(pubs)} publications depuis le {start} enregistrées (table 'publications')")
    print(pubs["doc_type"].value_counts().to_string())


if __name__ == "__main__":
    main()
