"""
Nettoyage des cours et calcul des rendements quotidiens.

Entrée  : tables `prices` et `indices` de data/market.db (scripts collect_*.py)
Sorties : - table `returns`         : un rendement propre par titre et par séance
          - table `stock_liquidity` : un profil de liquidité par titre

Règles de nettoyage (et pourquoi) :
  1. On travaille sur le cours AJUSTÉ (adj_close) : les cours bruts contiennent des
     divisions d'actions qui ressemblent à des krachs.
  2. Quand le cours ajusté manque (souvent les jours sans échange), on le reconstruit
     avec le cours brut et le dernier facteur d'ajustement connu, sinon on reprend
     le dernier cours connu.
  3. Une séance sans échange n'apporte aucune information de prix : on la garde
     (rendement 0) mais on la marque (traded = 0). Le rendement de la séance
     d'échange suivante accumule alors plusieurs jours : `days_since_trade` le dit.
  4. Les titres sans aucun échange sur la période sont exclus.
"""

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "market.db"

# Seuils des classes de liquidité (part des séances avec au moins un échange,
# et montant médian échangé les jours actifs, en dirhams).
LIQUID = {"active_share": 0.95, "median_value": 1_000_000}
ILLIQUID_ACTIVE_SHARE = 0.60
MIN_SESSIONS = 120


def load(con):
    prices = pd.read_sql("SELECT * FROM prices", con, parse_dates=["date"])
    masi = pd.read_sql("SELECT date, value FROM indices WHERE code = 'MASI'", con, parse_dates=["date"])
    return prices.sort_values(["symbol", "date"]), masi.sort_values("date")


def clean_prices(prices):
    df = prices.copy()

    # Volumes absents = aucun échange ce jour-là.
    for col in ["shares_traded", "value_traded_mad", "n_trades"]:
        df[col] = df[col].fillna(0)
    df["traded"] = (df["shares_traded"] > 0).astype(int)

    # Séances où AUCUN titre n'a échangé (ex. 17/09/2026) : le marché n'a pas
    # vraiment fonctionné. On les retire du calendrier.
    active_per_day = df.groupby("date")["traded"].transform("sum")
    df = df[active_per_day > 0]

    # Règle 4 : exclure les titres qui n'ont jamais échangé.
    never = df.groupby("symbol")["traded"].transform("sum") == 0
    excluded = sorted(df.loc[never, "symbol"].unique())
    df = df[~never]

    # Règle 2 : reconstruire le cours ajusté manquant.
    g = df.groupby("symbol")
    df["close"] = g["close"].ffill()
    df["adj_factor"] = (df["adj_close"] / df["close"]).groupby(df["symbol"]).ffill()
    df["adj_close"] = df["adj_close"].fillna(df["close"] * df["adj_factor"])
    df["adj_close"] = df.groupby("symbol")["adj_close"].ffill()
    df = df.dropna(subset=["adj_close"])  # tout début de série sans aucun cours

    return df.drop(columns="adj_factor"), excluded


def add_returns(df, masi):
    g = df.groupby("symbol")
    df["ret"] = g["adj_close"].pct_change()
    df["log_ret"] = np.log(df["adj_close"]).groupby(df["symbol"]).diff()

    # Règle 3 : nombre de séances écoulées depuis le dernier échange AVANT la séance.
    # (1 = le titre a échangé la veille ; 4 = trois séances sans échange entre les deux)
    df["days_since_trade"] = g["traded"].transform(_sessions_since_previous_trade)

    # Rendement du marché, recalculé à partir de la valeur du MASI.
    masi = masi[masi["date"].isin(df["date"])]  # même calendrier que les actions
    masi = masi.assign(mkt_ret=masi["value"].pct_change(),
                       mkt_log_ret=np.log(masi["value"]).diff())
    return df.merge(masi[["date", "mkt_ret", "mkt_log_ret"]], on="date", how="left")


def _sessions_since_previous_trade(traded):
    """Séances écoulées depuis la dernière séance active précédente (0 si aucune avant)."""
    pos = pd.Series(np.arange(len(traded)), index=traded.index)
    last = pos.where(traded == 1).shift().ffill()
    return (pos - last).fillna(0).astype(int)


def liquidity_profile(df):
    active = df[df["traded"] == 1]
    prof = df.groupby("symbol").agg(
        name=("name", "last"),
        first_date=("date", "min"),
        n_sessions=("date", "size"),
        active_share=("traded", "mean"),
    )
    prof["median_value_mad"] = active.groupby("symbol")["value_traded_mad"].median()
    prof["median_n_trades"] = active.groupby("symbol")["n_trades"].median()
    # Illiquidité d'Amihud : variation de prix provoquée par 1 million de MAD échangés.
    # Plus elle est élevée, plus un petit ordre suffit à faire bouger le cours.
    amihud = (active["ret"].abs() / (active["value_traded_mad"] / 1e6)).groupby(active["symbol"]).mean()
    prof["amihud"] = amihud

    prof["liquidity_tier"] = np.select(
        [(prof["active_share"] >= LIQUID["active_share"]) & (prof["median_value_mad"] >= LIQUID["median_value"]),
         prof["active_share"] < ILLIQUID_ACTIVE_SHARE],
        ["liquide", "illiquide"],
        default="intermediaire",
    )
    # Introductions en bourse récentes : trop peu d'historique pour estimer un modèle
    # (l'étude d'événements a besoin d'environ 120 séances avant l'événement).
    prof["short_history"] = (prof["n_sessions"] < MIN_SESSIONS).astype(int)
    return prof.reset_index().sort_values("amihud")


def main():
    with sqlite3.connect(DB_PATH) as con:
        prices, masi = load(con)
        clean, excluded = clean_prices(prices)
        returns = add_returns(clean, masi)
        liq = liquidity_profile(returns)

        cols = ["date", "symbol", "adj_close", "ret", "log_ret", "mkt_ret", "mkt_log_ret",
                "traded", "days_since_trade", "shares_traded", "value_traded_mad", "n_trades",
                "high", "low", "market_cap_mad"]
        returns[cols].to_sql("returns", con, if_exists="replace", index=False)
        liq.to_sql("stock_liquidity", con, if_exists="replace", index=False)

    print(f"Titres exclus (aucun échange) : {', '.join(excluded)}")
    print(f"Table 'returns' : {len(returns)} lignes, {returns['symbol'].nunique()} titres")
    print(f"Table 'stock_liquidity' :\n{liq['liquidity_tier'].value_counts().to_string()}")
    print(f"Historique court (< {MIN_SESSIONS} séances) : {', '.join(liq.loc[liq.short_history == 1, 'symbol'])}")


if __name__ == "__main__":
    main()
