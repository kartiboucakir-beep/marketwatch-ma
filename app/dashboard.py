"""
Tableau de bord MarketWatch-MA : surveillance des anomalies de marché à la Bourse de Casablanca.

Lancement :
    streamlit run app/dashboard.py

Lit uniquement data/market.db (produite par les scripts de src/). Aucun calcul lourd ici :
le tableau de bord AFFICHE les résultats, il ne les produit pas.
"""

import sqlite3
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

DB_PATH = Path(__file__).resolve().parents[1] / "data" / "market.db"

# Palette de référence (validée daltonisme) : créneaux catégoriels dans l'ordre, rouge "critique" réservé aux alertes.
SERIES_1 = "#2a78d6"   # bleu
SERIES_2 = "#eb6834"   # orange
CRITICAL = "#d03b3b"   # statut critique : alertes uniquement, toujours avec un libellé
SURFACE = "#fcfcfb"
GRID = "#e1e0d9"
AXIS = "#c3c2b7"
INK = "#0b0b0b"
INK_2 = "#52514e"
MUTED = "#898781"
FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'

EVENT_LABELS = {
    "resultats_annuels": "Résultats annuels", "resultats_semestriels": "Résultats semestriels",
    "indicateurs_trimestriels": "Indicateurs trimestriels", "profit_warning": "Profit warning",
    "opa_fusion": "OPA / fusion / contrôle", "operation_capital": "Opération sur capital",
    "acquisition_strategie": "Acquisition / stratégie", "juridique_reglementaire": "Juridique / réglementaire",
    "dividende": "Dividende", "gouvernance_ag": "Gouvernance / AG", "documentation": "Documentation", "autre": "Autre",
}
REASON_LABELS = {
    "f_ret": "mouvement brutal", "f_cum5": "flambée 5 séances", "f_cum20": "flambée 20 séances",
    "f_streak": "série dans le même sens", "f_limit5": "plafonds enchaînés", "f_vol": "volume inhabituel",
    "f_impact": "gros mouvement / petit volume", "f_ntrades": "très peu de transactions",
    "f_stale": "reprise après absence",
}

st.set_page_config(page_title="MarketWatch-MA", layout="wide")


# --------------------------------------------------------------------------- données
@st.cache_data
def query(sql, params=(), parse_dates=None):
    """Requête paramétrée (les valeurs passent par `params`, jamais par le texte SQL)."""
    with sqlite3.connect(DB_PATH) as con:
        return pd.read_sql(sql, con, params=params, parse_dates=parse_dates)


def stock_names():
    df = query("SELECT symbol, name, liquidity_tier FROM stock_liquidity")
    return df.set_index("symbol")


def translate_reasons(text):
    if not isinstance(text, str) or not text:
        return ""
    return ", ".join(REASON_LABELS.get(r.strip(), r.strip()) for r in text.split(","))


# --------------------------------------------------------------------------- graphiques
def base_layout(fig, title, y_title, height=340):
    fig.update_layout(
        title=dict(text=title, font=dict(size=15, color=INK), x=0, xanchor="left"),
        height=height, margin=dict(l=10, r=10, t=50, b=10),
        paper_bgcolor=SURFACE, plot_bgcolor=SURFACE, font=dict(family=FONT, color=INK_2, size=12),
        hovermode="x unified" if fig.data and fig.data[0].type == "scatter" else "closest",
        legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="right", x=1, font=dict(color=INK_2)),
    )
    fig.update_xaxes(showgrid=False, linecolor=AXIS, tickfont=dict(color=MUTED))
    fig.update_yaxes(title=y_title, gridcolor=GRID, gridwidth=1, zeroline=False, linecolor=AXIS,
                     tickfont=dict(color=MUTED), title_font=dict(color=INK_2))
    return fig


def price_chart(prices, alerts, pubs, symbol):
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=prices["date"], y=prices["adj_close"], mode="lines", name="Cours ajusté",
                             line=dict(color=SERIES_1, width=2),
                             hovertemplate="%{y:,.2f} MAD<extra></extra>"))
    if len(pubs):
        fig.add_trace(go.Scatter(
            x=pubs["date"], y=pubs["adj_close"], mode="markers", name="Publication sensible",
            marker=dict(symbol="triangle-up", size=10, color=SERIES_2, line=dict(color=SURFACE, width=2)),
            customdata=pubs[["type_label", "subject"]],
            hovertemplate="<b>%{customdata[0]}</b><br>%{customdata[1]}<extra></extra>"))
    if len(alerts):
        fig.add_trace(go.Scatter(
            x=alerts["date"], y=alerts["adj_close"], mode="markers", name="⚠ Alerte",
            marker=dict(symbol="circle", size=10, color=CRITICAL, line=dict(color=SURFACE, width=2)),
            customdata=alerts[["ret_pct", "reasons_fr"]],
            hovertemplate="<b>⚠ Alerte</b> (%{customdata[0]:+.1f} %)<br>%{customdata[1]}<extra></extra>"))
    return base_layout(fig, f"{symbol} : cours ajusté, alertes et publications", "MAD")


def volume_chart(prices):
    fig = go.Figure(go.Bar(x=prices["date"], y=prices["value_traded_mad"] / 1e6, name="Montant échangé",
                           marker=dict(color=SERIES_1, line=dict(width=0)),
                           hovertemplate="%{x|%d/%m/%Y} : %{y:,.2f} M MAD<extra></extra>"))
    fig.update_layout(bargap=0.15)
    return base_layout(fig, "Montant échangé par séance", "millions de MAD", height=240)


def caar_chart(daily):
    fig = go.Figure()
    for sched, name, color in [(1, "Publications prévisibles", SERIES_1), (0, "Publications imprévisibles", SERIES_2)]:
        d = daily[daily["scheduled"] == sched].sort_values("tau")
        fig.add_trace(go.Scatter(x=d["tau"], y=100 * d["CAAR"], mode="lines+markers", name=name,
                                 line=dict(color=color, width=2), marker=dict(size=8, line=dict(color=SURFACE, width=2)),
                                 customdata=d[["N"]],
                                 hovertemplate=f"{name}<br>jour %{{x}} : %{{y:+.2f}} %<br>%{{customdata[0]}} événements<extra></extra>"))
    fig.add_vline(x=-0.5, line=dict(color=AXIS, width=1))
    fig.add_annotation(x=-0.5, y=1, yref="paper", text="publication", showarrow=False, xanchor="left",
                       font=dict(color=MUTED, size=11))
    fig = base_layout(fig, "Rendement anormal cumulé moyen, signé par le sens de la nouvelle", "%", height=380)
    fig.update_layout(hovermode="closest")
    fig.update_xaxes(title="séances par rapport à la publication (0 = jour de publication)", dtick=1)
    return fig


# --------------------------------------------------------------------------- pages
def page_overview():
    st.title("MarketWatch-MA")
    st.caption("Surveillance des anomalies de marché à la Bourse de Casablanca, déc. 2023 – nov. 2026. "
               "Projet académique, données publiques de la Bourse de Casablanca.")

    days = query("SELECT COUNT(*) AS n, SUM(alert) AS alerts, COUNT(DISTINCT symbol) AS symbols FROM anomaly_days").iloc[0]
    ep = query("SELECT * FROM anomaly_episodes", parse_dates=["start", "end"])
    ev = query("SELECT COUNT(*) AS n FROM es_events").iloc[0]
    c = st.columns(4)
    c[0].metric("Titres surveillés", int(days["symbols"]))
    c[1].metric("Séances notées", f"{int(days['n']):,}".replace(",", " "))
    c[2].metric("Séances en alerte", int(days["alerts"]), help="Le 1 % des séances les plus anormales")
    c[3].metric("Événements étudiés", int(ev["n"]), help="Publications sensibles analysées par l'étude d'événements")

    st.subheader("Épisodes prioritaires")
    st.caption("Classés par durée puis par intensité. Une alerte est un signal statistique à examiner, "
               "pas le constat d'une infraction.")
    top = ep.sort_values(["alert_days", "max_score"], ascending=False).head(10)
    st.dataframe(format_episodes(top), hide_index=True, width="stretch")

    with st.expander("Comment lire ce tableau de bord"):
        st.markdown(
            "- **Détection d'anomalies** : chaque séance de chaque titre est comparée à l'historique récent du titre "
            "(rendement en excès du MASI, flambées, plafonds de ±10 % enchaînés, volume, impact de prix, nombre de "
            "transactions). Trois méthodes (z-score, Isolation Forest, LOF) sont combinées ; le 1 % le plus anormal "
            "est en alerte, et les alertes proches forment des **épisodes**.\n"
            "- **Étude d'événements** : pour chaque publication sensible, rendements et volumes anormaux avant et "
            "après la publication (modèle de marché trade-to-trade, tests de Patell, BMP et Corrado).\n"
            "- Détails, limites et sources : voir le README du projet.")


def format_episodes(ep):
    names = stock_names()
    out = pd.DataFrame({
        "Titre": ep["symbol"],
        "Société": ep["symbol"].map(names["name"]),
        "Début": ep["start"].dt.strftime("%d/%m/%Y"),
        "Fin": ep["end"].dt.strftime("%d/%m/%Y"),
        "Séances en alerte": ep["alert_days"],
        "Séances à ±10 %": ep["limit_days"],
        "Excès vs MASI (%)": ep["excess_return_pct"].round(1),
        "Montant échangé (M MAD)": (ep["value_traded_mad"] / 1e6).round(1),
        "Motifs principaux": ep["reasons"].map(translate_reasons),
        "Publication pendant l'épisode": ep["publications"].fillna("").map(
            lambda s: ", ".join(EVENT_LABELS.get(x.strip(), x.strip()) for x in s.split(",") if x.strip()) or "aucune"),
    })
    return out


def page_episodes():
    st.title("Épisodes d'alerte")
    ep = query("SELECT * FROM anomaly_episodes", parse_dates=["start", "end"])
    names = stock_names()
    ep["liquidity_tier"] = ep["symbol"].map(names["liquidity_tier"])

    # Une seule rangée de filtres, au-dessus de tout ce qu'elle filtre
    c = st.columns([2, 2, 2, 1])
    dmin, dmax = ep["start"].min().date(), ep["end"].max().date()
    period = c[0].date_input("Période", (dmin, dmax), min_value=dmin, max_value=dmax)
    tiers = c[1].multiselect("Liquidité", ["liquide", "intermediaire", "illiquide"],
                             default=["liquide", "intermediaire", "illiquide"])
    pub = c[2].selectbox("Publication pendant l'épisode", ["Tous", "Sans publication", "Avec publication"])
    min_days = c[3].number_input("Séances min.", 1, 30, 2)

    f = ep[ep["liquidity_tier"].isin(tiers) & (ep["alert_days"] >= min_days)]
    if isinstance(period, tuple) and len(period) == 2:
        f = f[(f["start"].dt.date >= period[0]) & (f["start"].dt.date <= period[1])]
    if pub == "Sans publication":
        f = f[f["publications"].fillna("") == ""]
    elif pub == "Avec publication":
        f = f[f["publications"].fillna("") != ""]

    st.caption(f"{len(f)} épisodes sur {len(ep)}. Cliquez sur une ligne pour ouvrir la fiche du titre.")
    f = f.sort_values(["alert_days", "max_score"], ascending=False)
    sel = st.dataframe(format_episodes(f), hide_index=True, width="stretch",
                       on_select="rerun", selection_mode="single-row")
    if sel.selection.rows:
        row = f.iloc[sel.selection.rows[0]]
        st.session_state["symbol"] = row["symbol"]
        st.session_state["window"] = (row["start"], row["end"])
        st.info(f"Fiche de {row['symbol']} prête : ouvrez la page « Fiche titre ».")


def page_stock():
    st.title("Fiche titre")
    names = stock_names()
    symbols = sorted(names.index)
    default = st.session_state.get("symbol", "SRM")
    c = st.columns([2, 3])
    symbol = c[0].selectbox("Titre", symbols, index=symbols.index(default) if default in symbols else 0,
                            format_func=lambda s: f"{s} – {names.loc[s, 'name']}")
    st.session_state["symbol"] = symbol
    c[1].markdown(f"<br>Liquidité : **{names.loc[symbol, 'liquidity_tier']}**", unsafe_allow_html=True)

    prices = query("SELECT date, adj_close, value_traded_mad, traded FROM returns WHERE symbol = ?",
                   (symbol,), parse_dates=["date"]).sort_values("date")
    alerts = query("SELECT date, ret, score, reasons, pub_near FROM anomaly_days WHERE symbol = ? AND alert = 1",
                   (symbol,), parse_dates=["date"])
    alerts = alerts.merge(prices[["date", "adj_close"]], on="date")
    alerts["ret_pct"] = 100 * alerts["ret"]
    alerts["reasons_fr"] = alerts["reasons"].map(translate_reasons)
    pubs = query("SELECT date, event_type, subject FROM publications WHERE symbol = ? AND sensitive = 1",
                 (symbol,), parse_dates=["date"]).sort_values("date")
    pubs = pd.merge_asof(pubs, prices[["date", "adj_close"]], on="date", direction="forward")
    pubs["type_label"] = pubs["event_type"].map(EVENT_LABELS)

    st.plotly_chart(price_chart(prices, alerts, pubs, symbol), width="stretch")
    st.plotly_chart(volume_chart(prices), width="stretch")

    c = st.columns(2)
    with c[0]:
        st.subheader(f"Alertes ({len(alerts)})")
        st.dataframe(pd.DataFrame({
            "Date": alerts["date"].dt.strftime("%d/%m/%Y"), "Rendement (%)": alerts["ret_pct"].round(1),
            "Motifs": alerts["reasons_fr"], "Publication à ±1 séance": alerts["pub_near"].map({1: "oui", 0: "non"}),
        }).iloc[::-1], hide_index=True, width="stretch")
    with c[1]:
        st.subheader(f"Publications sensibles ({len(pubs)})")
        st.dataframe(pd.DataFrame({
            "Date": pubs["date"].dt.strftime("%d/%m/%Y"), "Type": pubs["type_label"], "Objet": pubs["subject"],
        }).iloc[::-1], hide_index=True, width="stretch")


def page_event_study():
    st.title("Étude d'événements")
    st.caption("Le cours bouge-t-il avant que l'information soit publique ? Chaque événement est signé par le sens "
               "de la réaction à l'annonce : une courbe qui monte AVANT le jour 0 traduirait une anticipation.")
    daily = query("SELECT * FROM es_daily")
    st.plotly_chart(caar_chart(daily), width="stretch")
    st.caption("Attention : la hausse aux jours 0 et +1 est **mécanique**, puisque les événements sont signés par "
               "cette réaction. L'information se lit **avant le jour 0** : une courbe plate signifie que le marché "
               "n'anticipe pas la nouvelle en moyenne.")
    with st.expander("Données du graphique"):
        t = daily.assign(type=daily["scheduled"].map({1: "prévisible", 0: "imprévisible"}),
                         CAAR_pct=(100 * daily["CAAR"]).round(3), AAR_pct=(100 * daily["AAR"]).round(3))
        st.dataframe(t[["type", "tau", "AAR_pct", "CAAR_pct", "N"]], hide_index=True, width="stretch")

    st.subheader("Tests statistiques")
    st.markdown(
        "- Le marché **réagit** aux publications (volume anormal et dispersion élevés au jour 0).\n"
        "- **Pas de preuve de fuite généralisée** : le mouvement signé avant l'annonce est légèrement négatif, "
        "uniquement sur les titres peu liquides, ce qui correspond à l'artefact du **rebond bid-ask**.\n"
        "- La dispersion plus forte avant les publications imprévisibles **disparaît** si l'on retire 2 événements "
        "sur 86 : les anomalies sont concentrées sur quelques cas, listés ci-dessous.")
    tests = query("SELECT * FROM es_tests")
    st.dataframe(tests.round(3), hide_index=True, width="stretch")

    st.subheader("Événements les plus atypiques avant publication")
    ev = query("SELECT * FROM es_events", parse_dates=["day0"]).sort_values("suspicion", ascending=False).head(20)
    names = stock_names()
    st.dataframe(pd.DataFrame({
        "Titre": ev["symbol"], "Société": ev["symbol"].map(names["name"]), "Jour 0": ev["day0"].dt.strftime("%d/%m/%Y"),
        "Type": ev["event_type"].map(EVENT_LABELS), "Prévisible": ev["scheduled"].map({1: "oui", 0: "non"}),
        "CAR avant [-10,-1] (%)": (100 * ev["car_pre"]).round(1), "CAR annonce [0,+1] (%)": (100 * ev["car_ann"]).round(1),
        "Volume anormal avant (σ)": ev["av_pre"].round(2), "Score": ev["suspicion"].round(2), "Objet": ev["subject"],
    }), hide_index=True, width="stretch")


# --------------------------------------------------------------------------- navigation
if not DB_PATH.exists():
    st.error("Base data/market.db introuvable : lancez d'abord les scripts de src/ (voir le README).")
    st.stop()

PAGES = {"Vue d'ensemble": page_overview, "Épisodes d'alerte": page_episodes,
         "Fiche titre": page_stock, "Étude d'événements": page_event_study}
st.sidebar.title("MarketWatch-MA")
choice = st.sidebar.radio("Navigation", list(PAGES), label_visibility="collapsed")
st.sidebar.markdown("---")
st.sidebar.caption("⚠ Les alertes sont des signaux statistiques à examiner par un analyste, "
                   "pas des constats d'infraction.")
PAGES[choice]()
