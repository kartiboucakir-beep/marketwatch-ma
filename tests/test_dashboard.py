"""
Tests du tableau de bord, sans navigateur (streamlit.testing.AppTest).

Lancement :
    python -m pytest tests/        (ou simplement : python tests/test_dashboard.py)
"""

from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app" / "dashboard.py")
PAGES = ["Vue d'ensemble", "Épisodes d'alerte", "Fiche titre", "Étude d'événements"]


def run_page(page):
    at = AppTest.from_file(APP, default_timeout=60).run()
    at.sidebar.radio[0].set_value(page).run()
    return at


def test_every_page_renders_without_error():
    for page in PAGES:
        at = run_page(page)
        assert not at.exception, f"{page} : {at.exception}"
        assert at.title[0].value in ("MarketWatch-MA", page)


def test_episode_filter_without_publication():
    at = run_page("Épisodes d'alerte")
    at.selectbox[0].set_value("Sans publication").run()
    assert not at.exception
    table = at.dataframe[0].value
    assert len(table) > 0
    assert (table["Publication pendant l'épisode"] == "aucune").all()


def test_stock_page_shows_known_case():
    at = run_page("Fiche titre")
    at.selectbox[0].set_value("CMT").run()
    assert not at.exception
    assert any("Alertes" in h.value for h in at.subheader)


if __name__ == "__main__":
    test_every_page_renders_without_error()
    test_episode_filter_without_publication()
    test_stock_page_shows_known_case()
    print("Tous les tests du tableau de bord passent.")
