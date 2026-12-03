"""
Détection d'anomalies de marché, titre par titre et séance par séance, sans dépendre des publications.

Idée : traduire les schémas de manipulation connus en variables, comparer chaque titre
à SON PROPRE historique récent, puis repérer les séances qui sortent de l'ordinaire.

Variables (calculées "au point dans le temps" : les références n'utilisent que les 60
séances actives PASSÉES, jamais le futur) :
    f_ret      rendement en excès du MASI (trade-to-trade), en écarts-types du titre
    f_cum5     excès cumulé sur 5 séances actives, standardisé        (flambée courte)
    f_cum20    excès cumulé sur 20 séances actives, standardisé       (flambée longue)
    f_streak   séances consécutives dans le même sens (signé)         (série)
    f_limit5   séances à ±10 % parmi les 5 dernières                  (plafonds enchaînés)
    f_vol      montant échangé (log) comparé à l'habitude             (volume inhabituel)
    f_impact   |rendement| / montant échangé comparé à l'habitude     (gros mouvement, petit volume)
    f_ntrades  nombre de transactions (log) comparé à l'habitude      (cours fixé par peu d'ordres)
    f_stale    log du nombre de séances depuis le dernier échange     (reprise de cotation)

Trois méthodes, puis un score d'ensemble (moyenne des rangs) :
    - règle z-score : moyenne quadratique des variables (référence transparente)
    - Isolation Forest : isole les points rares par découpages aléatoires
    - LOF : repère les points dans une zone peu dense par rapport à leurs voisins

Sorties : tables `anomaly_days` (score par titre et séance active) et `anomaly_episodes`
(séances en alerte regroupées en épisodes).
"""

import sqlite3

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.neighbors import LocalOutlierFactor
from sklearn.preprocessing import RobustScaler

from collect_prices import DB_PATH
from event_study import build_panels

HIST = 60          # séances actives de référence
MIN_HIST = 20      # minimum pour calculer une référence
LIMIT = 0.095      # seuil de variation journalière (~ ±10 % à Casablanca)
ALERT_SHARE = 0.01 # 1 % des séances les plus anormales = alertes
EPISODE_GAP = 5    # deux alertes à moins de 5 séances d'écart = même épisode
CLIP = 10          # on borne les variables standardisées pour stabiliser LOF
SEED = 42

FEATURES = ["f_ret", "f_cum5", "f_cum20", "f_streak", "f_limit5", "f_vol", "f_impact", "f_ntrades", "f_stale"]
# LOF mesure des densités à partir des distances entre voisins. Les variables discrètes
# (f_streak, f_limit5, f_stale : quelques valeurs entières) créent des milliers de points
# identiques et faussent ces distances. LOF ne voit donc que les variables continues.
LOF_FEATURES = ["f_ret", "f_cum5", "f_cum20", "f_vol", "f_impact", "f_ntrades"]


# --------------------------------------------------------------------------- variables
def past_stats(s, group, func):
    """Statistique glissante sur les HIST séances actives PRÉCÉDENTES (exclut la séance courante)."""
    return s.groupby(group).transform(lambda x: getattr(x.shift(1).rolling(HIST, min_periods=MIN_HIST), func)())


def build_features(con):
    r = pd.read_sql("SELECT date, symbol, adj_close, ret, traded, value_traded_mad, n_trades, mkt_log_ret "
                    "FROM returns", con, parse_dates=["date"])
    calendar, panels = build_panels(r)
    df = pd.concat([p.reset_index() for p in panels.values()], ignore_index=True)

    # On ne score que les séances avec au moins un échange
    df = df[(df["traded"] == 1) & (df["k"] >= 1) & df["Rm"].notna()].sort_values(["symbol", "pos"]).copy()
    g = df["symbol"]

    df["ex"] = df["R"] - df["Rm"]                      # rendement en excès du marché
    df["ex_unit"] = df["ex"] / np.sqrt(df["k"])        # ramené à une séance
    vol_ref = past_stats(df["ex_unit"], g, "std")

    df["f_ret"] = df["ex"] / (vol_ref * np.sqrt(df["k"]))
    for n in (5, 20):
        cum_ex = df.groupby("symbol")["ex"].transform(lambda x: x.rolling(n, min_periods=n).sum())
        cum_k = df.groupby("symbol")["k"].transform(lambda x: x.rolling(n, min_periods=n).sum())
        df[f"f_cum{n}"] = cum_ex / (vol_ref * np.sqrt(cum_k))

    sign = np.sign(df["ex"])
    run_id = (sign != sign.groupby(g).shift(1)).groupby(g).cumsum()
    df["f_streak"] = (df.groupby([g, run_id]).cumcount() + 1) * sign

    hit = (df["ret"].abs() >= LIMIT).astype(float)
    df["f_limit5"] = hit.groupby(g).transform(lambda x: x.rolling(5, min_periods=1).sum())

    logv = np.log1p(df["value_traded_mad"])
    df["f_vol"] = (logv - past_stats(logv, g, "mean")) / past_stats(logv, g, "std")

    impact = np.log(df["ex"].abs() + 1e-4) - logv      # log de l'illiquidité d'Amihud du jour
    df["f_impact"] = (impact - past_stats(impact, g, "mean")) / past_stats(impact, g, "std")

    logn = np.log1p(df["n_trades"])
    df["f_ntrades"] = (logn - past_stats(logn, g, "mean")) / past_stats(logn, g, "std")

    df["f_stale"] = np.log(df["k"])
    df = df.replace([np.inf, -np.inf], np.nan).dropna(subset=FEATURES)
    return calendar, df


# --------------------------------------------------------------------------- modèles
def score(df):
    X = RobustScaler().fit_transform(df[FEATURES])     # médiane et écart interquartile : résiste aux extrêmes
    X = np.clip(X, -CLIP, CLIP)

    df["s_zscore"] = np.sqrt((X ** 2).mean(axis=1))
    iso = IsolationForest(n_estimators=300, random_state=SEED, n_jobs=-1).fit(X)
    df["s_iforest"] = -iso.score_samples(X)            # plus c'est grand, plus c'est anormal
    lof_cols = [FEATURES.index(f) for f in LOF_FEATURES]
    lof = LocalOutlierFactor(n_neighbors=50, n_jobs=-1).fit(X[:, lof_cols])
    df["s_lof"] = -lof.negative_outlier_factor_

    for m in ["zscore", "iforest", "lof"]:
        df[f"r_{m}"] = df[f"s_{m}"].rank(pct=True)     # rang en centile, pour combiner des échelles différentes
    df["score"] = df[["r_zscore", "r_iforest", "r_lof"]].mean(axis=1)
    df["alert"] = (df["score"] >= df["score"].quantile(1 - ALERT_SHARE)).astype(int)

    # Explication : les variables les plus extrêmes de la séance (|valeur standardisée| > 3)
    Xdf = pd.DataFrame(X, columns=FEATURES, index=df.index)
    df["reasons"] = Xdf.apply(lambda row: ", ".join(row.abs().sort_values(ascending=False)
                                                    .loc[lambda s: s > 3].index[:3]), axis=1)
    return df


# --------------------------------------------------------------------------- publications et épisodes
def link_publications(df, calendar, con):
    """Marque les séances à ±1 séance d'une publication sensible du titre (réaction légitime possible)."""
    pubs = pd.read_sql("SELECT date, symbol, event_type FROM publications WHERE sensitive = 1 AND symbol IS NOT NULL",
                       con, parse_dates=["date"])
    pubs["pos0"] = np.searchsorted(calendar, pubs["date"].to_numpy(), side="left")
    near = set()
    for sym, p0 in zip(pubs["symbol"], pubs["pos0"]):
        near.update((sym, p0 + d) for d in (-1, 0, 1))
    df["pub_near"] = [int((s, p) in near) for s, p in zip(df["symbol"], df["pos"])]
    return df, pubs


def build_episodes(df, pubs):
    a = df[df["alert"] == 1].sort_values(["symbol", "pos"]).copy()
    a["episode"] = (a.groupby("symbol")["pos"].diff().fillna(EPISODE_GAP + 1) > EPISODE_GAP).cumsum()
    ep = a.groupby("episode").agg(
        symbol=("symbol", "first"), start=("date", "min"), end=("date", "max"),
        start_pos=("pos", "min"), end_pos=("pos", "max"),
        alert_days=("date", "size"), max_score=("score", "max"),
        excess_return_pct=("ex", lambda x: 100 * (np.exp(x.sum()) - 1)),
        limit_days=("ret", lambda x: int((x.abs() >= LIMIT).sum())),
        value_traded_mad=("value_traded_mad", "sum"),
        reasons=("reasons", lambda x: ", ".join(pd.Series(", ".join(x).split(", ")).loc[lambda s: s != ""]
                                                .value_counts().index[:3])),
    ).reset_index(drop=True)
    # Publications sensibles pendant l'épisode (± 1 séance)
    ep["publications"] = [
        ", ".join(sorted(set(pubs.loc[(pubs["symbol"] == s) & (pubs["pos0"] >= a0 - 1) & (pubs["pos0"] <= b0 + 1),
                                      "event_type"])))
        for s, a0, b0 in zip(ep["symbol"], ep["start_pos"], ep["end_pos"])]
    return ep.sort_values("max_score", ascending=False)


# --------------------------------------------------------------------------- programme
def main():
    with sqlite3.connect(DB_PATH) as con:
        calendar, df = build_features(con)
        print(f"{len(df)} séances actives notées ({df['symbol'].nunique()} titres)")
        df = score(df)
        df, pubs = link_publications(df, calendar, con)
        ep = build_episodes(df, pubs)
        liq = pd.read_sql("SELECT symbol, liquidity_tier FROM stock_liquidity", con)
        df = df.merge(liq, on="symbol", how="left")

        cols = ["date", "symbol", "liquidity_tier", "ex", "ret", "value_traded_mad", "n_trades", "k", *FEATURES,
                "s_zscore", "s_iforest", "s_lof", "score", "alert", "reasons", "pub_near"]
        df[cols].to_sql("anomaly_days", con, if_exists="replace", index=False)
        ep.to_sql("anomaly_episodes", con, if_exists="replace", index=False)

    print(f"{df['alert'].sum()} séances en alerte (top {ALERT_SHARE:.0%}), regroupées en {len(ep)} épisodes")


if __name__ == "__main__":
    main()
