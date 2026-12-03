"""
Étude d'événements : rendements et volumes anormaux autour des publications sensibles.

Question : le cours bouge-t-il AVANT que l'information soit publique ?

Fenêtres (en séances, jour 0 = première séance à partir de la date de publication) :
    estimation [-130, -11]   comportement "normal" du titre face au marché
    avant      [-10,  -1]    fenêtre de fuite d'information
    annonce    [  0,  +1]    réaction (2 jours : l'heure de publication est inconnue)
    après      [ +2, +10]

Modèle de marché "trade-to-trade" (Maynes & Rumsey, 1993), adapté aux titres peu liquides :
    pour chaque séance où le titre échange, R_i = rendement depuis le dernier échange (k séances),
    R_m = rendement du MASI sur les MÊMES k séances, et
        R_i = alpha * k + beta * R_m + e,   Var(e) = k * sigma²
    estimé par moindres carrés pondérés.

Signe de la nouvelle : chaque événement est "signé" par sa réaction à l'annonce (CAR[0,+1]).
Une fuite se manifeste par un mouvement AVANT l'annonce DANS LE SENS de la réaction.

Tests : Patell (1976), BMP (Boehmer, Musumeci & Poulsen, 1991), rangs de Corrado
(version multi-jours de Campbell & Wasley, 1993), et volume anormal.

Entrées : tables `returns`, `publications`, `stock_liquidity`
Sorties : tables `es_events` (un événement par ligne) et `es_daily` (moyennes par jour d'événement)
"""

import sqlite3

import numpy as np
import pandas as pd
from scipy import stats

from collect_prices import DB_PATH

EST_WINDOW = (-130, -11)
WINDOWS = {"pre": (-10, -1), "pre5": (-5, -1), "ann": (0, 1), "post": (2, 10)}
MIN_EST_TRADES = 60  # séances actives minimales dans la fenêtre d'estimation

# Quand un titre a plusieurs publications le même jour, on garde la plus sensible.
PRIORITY = ["opa_fusion", "profit_warning", "juridique_reglementaire", "operation_capital",
            "acquisition_strategie", "resultats_annuels", "resultats_semestriels",
            "indicateurs_trimestriels"]


# --------------------------------------------------------------------------- données
def load(con):
    r = pd.read_sql("SELECT date, symbol, adj_close, traded, value_traded_mad, mkt_log_ret FROM returns",
                    con, parse_dates=["date"])
    pubs = pd.read_sql("SELECT date, symbol, event_type, scheduled, subject FROM publications "
                       "WHERE sensitive = 1 AND symbol IS NOT NULL", con, parse_dates=["date"])
    liq = pd.read_sql("SELECT symbol, liquidity_tier, short_history FROM stock_liquidity", con)
    return r, pubs, liq


def build_panels(r):
    """
    Un tableau par titre, indexé par la position de la séance dans le calendrier,
    avec les rendements trade-to-trade du titre et du marché.
    """
    calendar = np.sort(r["date"].unique())
    pos_of = {d: i for i, d in enumerate(calendar)}
    mkt = r.groupby("date")["mkt_log_ret"].first().reindex(calendar).fillna(0)
    cum_mkt = mkt.cumsum().to_numpy()  # rendement cumulé du MASI : différence = rendement sur un intervalle

    panels = {}
    for sym, g in r.groupby("symbol"):
        g = g.sort_values("date").copy()
        g["pos"] = g["date"].map(pos_of)
        traded = g["traded"] == 1
        log_p = np.log(g["adj_close"])
        # Dernier échange STRICTEMENT avant la séance (cours et position)
        prev_p = log_p.where(traded).ffill().shift(1)
        prev_pos = g["pos"].where(traded).ffill().shift(1)
        g["k"] = (g["pos"] - prev_pos).where(traded)                 # séances couvertes par le rendement
        g["R"] = (log_p - prev_p).where(traded)                       # rendement trade-to-trade du titre
        idx = prev_pos.fillna(0).astype(int).to_numpy()
        g["Rm"] = (cum_mkt[g["pos"].to_numpy()] - cum_mkt[idx])
        g["Rm"] = g["Rm"].where(g["k"].notna())                       # rendement du MASI sur le même intervalle
        g["logv"] = np.log1p(g["value_traded_mad"].fillna(0))          # volume en log (0 si aucun échange)
        panels[sym] = g.set_index("pos")
    return calendar, panels


def select_events(pubs, calendar, panels, liq):
    """Jour 0, dédoublonnage par (titre, jour 0), repérage des événements rapprochés."""
    ev = pubs[pubs["symbol"].isin(panels)].copy()
    ev["pos0"] = np.searchsorted(calendar, ev["date"].to_numpy(), side="left")
    ev = ev[ev["pos0"] < len(calendar)]
    ev["rank"] = ev["event_type"].map({t: i for i, t in enumerate(PRIORITY)})
    ev = ev.sort_values(["symbol", "pos0", "rank"]).drop_duplicates(["symbol", "pos0"])

    # Événement "contaminé" : une autre publication sensible du même titre dans les 10 séances avant.
    ev["prev_pos0"] = ev.groupby("symbol")["pos0"].shift(1)
    ev["confounded"] = ((ev["pos0"] - ev["prev_pos0"]) <= 10).astype(int)

    ev = ev.merge(liq, on="symbol", how="left")
    ev["day0"] = calendar[ev["pos0"].to_numpy()]
    return ev.drop(columns=["rank", "prev_pos0"]).reset_index(drop=True)


# --------------------------------------------------------------------------- un événement
def analyse_event(panel, pos0):
    lo, hi = pos0 + EST_WINDOW[0], pos0 + EST_WINDOW[1]
    est = panel.loc[(panel.index >= lo) & (panel.index <= hi)].dropna(subset=["R", "Rm", "k"])
    est = est[est["k"] >= 1]
    if len(est) < MIN_EST_TRADES:
        return None, f"moins de {MIN_EST_TRADES} séances actives en estimation"
    if panel.index.max() < pos0 + WINDOWS["ann"][1]:
        return None, "fenêtre d'annonce incomplète"

    # Moindres carrés pondérés : on divise tout par sqrt(k) pour que les erreurs aient la même variance.
    sk = np.sqrt(est["k"].to_numpy())
    X = np.column_stack([sk, est["Rm"].to_numpy() / sk])
    y = est["R"].to_numpy() / sk
    (alpha, beta), *_ = np.linalg.lstsq(X, y, rcond=None)
    n = len(est)
    sigma = np.sqrt(((y - X @ np.array([alpha, beta])) ** 2).sum() / (n - 2))

    # Rendements anormaux sur [-130, +10]
    rows = panel.loc[(panel.index >= lo) & (panel.index <= pos0 + WINDOWS["post"][1])].copy()
    rows["tau"] = rows.index - pos0
    ok = rows["R"].notna() & rows["Rm"].notna() & (rows["k"] >= 1)
    rows["AR"] = np.where(ok, rows["R"] - alpha * rows["k"] - beta * rows["Rm"], 0.0)
    rows["SAR"] = np.where(ok, rows["AR"] / (sigma * np.sqrt(rows["k"])), np.nan)

    # Volume anormal standardisé (toutes les séances, y compris sans échange)
    v_est = rows.loc[rows["tau"] <= EST_WINDOW[1], "logv"]
    rows["AV"] = (rows["logv"] - v_est.mean()) / (v_est.std() if v_est.std() > 0 else np.nan)

    out = {"alpha": alpha, "beta": beta, "sigma": sigma, "n_est": n}
    for name, (a, b) in WINDOWS.items():
        w = rows[(rows["tau"] >= a) & (rows["tau"] <= b)]
        k_sum = w.loc[w["SAR"].notna(), "k"].sum()
        out[f"car_{name}"] = w["AR"].sum()
        # CAR standardisé : variance = sigma² × nombre de séances couvertes par les échanges
        out[f"scar_{name}"] = w["AR"].sum() / (sigma * np.sqrt(k_sum)) if k_sum > 0 else np.nan
        out[f"av_{name}"] = w["AV"].mean()
        out[f"trades_{name}"] = int(w["SAR"].notna().sum())
    return (out, rows[["tau", "AR", "SAR", "AV"]]), None


# --------------------------------------------------------------------------- tests
def patell(scar, n_est):
    """Z de Patell : somme des CAR standardisés, chacun de variance (n-2)/(n-4)."""
    m = scar.notna()
    var = ((n_est[m] - 2) / (n_est[m] - 4)).sum()
    z = scar[m].sum() / np.sqrt(var)
    return z, 2 * stats.norm.sf(abs(z))


def bmp(scar):
    """BMP : t de Student sur les CAR standardisés (robuste à la hausse de volatilité)."""
    s = scar.dropna()
    t = s.mean() / (s.std(ddof=1) / np.sqrt(len(s)))
    return t, 2 * stats.t.sf(abs(t), len(s) - 1)


def corrado(daily, events, window, signed):
    """
    Test des rangs de Corrado, multi-jours (Campbell & Wasley, 1993).
    Pour chaque événement, les SAR de toute la période sont classés ; U = rang/(n+1) - 0,5.
    On moyenne U par jour d'événement, puis on compare la somme sur la fenêtre à la
    dispersion de cette moyenne sur toute la période.
    """
    d = daily.merge(events[["event_id", "sign"]], on="event_id").dropna(subset=["SAR"])
    d["U"] = d.groupby("event_id")["SAR"].rank() / (d.groupby("event_id")["SAR"].transform("count") + 1) - 0.5
    if signed:
        d["U"] *= d["sign"]
    k_bar = d.groupby("tau")["U"].mean()
    a, b = window
    in_w = k_bar.loc[a:b]
    stat = in_w.sum() / (np.sqrt(len(in_w)) * k_bar.std())
    return stat, 2 * stats.norm.sf(abs(stat))


def test_group(ev, daily, label):
    """Tous les tests sur un groupe d'événements, pour la fenêtre avant (signée) et l'annonce."""
    res = []
    for window, signed in [("pre", True), ("pre5", True), ("ann", False), ("post", True)]:
        scar = ev[f"scar_{window}"] * (ev["sign"] if signed else 1)
        car = ev[f"car_{window}"] * (ev["sign"] if signed else 1)
        zp, pp = patell(scar, ev["n_est"])
        tb, pb = bmp(scar)
        zc, pc = corrado(daily[daily["event_id"].isin(ev["event_id"])], ev, WINDOWS[window], signed)
        av = ev[f"av_{window}"].dropna()
        t_av, p_av = stats.ttest_1samp(av, 0) if len(av) > 2 else (np.nan, np.nan)
        # Dispersion : sans information, SCAR² vaut 1 en moyenne (loi du khi-deux). Si le cours bouge
        # PLUS que d'habitude, dans un sens ou dans l'autre, la moyenne dépasse 1. Ce test ne dépend
        # pas du signe de la nouvelle, donc pas de l'artefact du rebond bid-ask.
        s2 = ev[f"scar_{window}"].dropna() ** 2
        disp, p_disp = s2.mean(), stats.chi2.sf(s2.sum(), len(s2))
        res.append({"groupe": label, "fenetre": window + (" (signée)" if signed else ""), "N": int(scar.notna().sum()),
                    "CAR_moyen_%": 100 * car.mean(), "Patell_z": zp, "p_Patell": pp, "BMP_t": tb, "p_BMP": pb,
                    "Corrado_z": zc, "p_Corrado": pc, "dispersion": disp, "p_disp": p_disp,
                    "vol_anormal": av.mean(), "p_vol": p_av})
    return res


# --------------------------------------------------------------------------- programme
def main():
    with sqlite3.connect(DB_PATH) as con:
        r, pubs, liq = load(con)
    calendar, panels = build_panels(r)
    events = select_events(pubs, calendar, panels, liq)
    print(f"{len(events)} événements sensibles (titre × jour 0) après dédoublonnage")

    rows, dailies, dropped = [], [], {}
    for i, e in events.iterrows():
        result, reason = analyse_event(panels[e["symbol"]], e["pos0"])
        if result is None:
            dropped[reason] = dropped.get(reason, 0) + 1
            continue
        stats_e, daily = result
        rows.append({**e.to_dict(), "event_id": i, **stats_e})
        dailies.append(daily.assign(event_id=i))
    for reason, n in dropped.items():
        print(f"  écartés : {n} ({reason})")

    ev = pd.DataFrame(rows)
    daily = pd.concat(dailies, ignore_index=True)
    # Signe de la nouvelle = sens de la réaction à l'annonce
    ev["sign"] = np.sign(ev["car_ann"]).replace(0, np.nan)
    ev = ev.dropna(subset=["sign"])  # réaction nulle (aucun échange à l'annonce) : sens inconnu
    # Part du mouvement total déjà faite avant l'annonce (si même sens)
    total = ev["car_pre"] + ev["car_ann"]
    ev["runup_share"] = np.where(np.sign(ev["car_pre"]) == ev["sign"], ev["car_pre"] / total, 0.0)
    # Score de suspicion : mouvement avant dans le sens de la nouvelle + volume inhabituel avant
    ev["signed_scar_pre"] = ev["scar_pre"] * ev["sign"]
    ev["suspicion"] = ev["signed_scar_pre"].clip(lower=0) + ev["av_pre"].clip(lower=0)

    clean = ev[ev["confounded"] == 0]
    print(f"{len(ev)} événements analysés, dont {len(clean)} non contaminés\n")

    results = []
    results += test_group(clean, daily, "tous")
    results += test_group(clean[clean["scheduled"] == 1], daily, "prévisibles")
    results += test_group(clean[clean["scheduled"] == 0], daily, "imprévisibles")
    results += test_group(clean[clean["liquidity_tier"] == "liquide"], daily, "titres liquides")
    results += test_group(clean[clean["liquidity_tier"] != "liquide"], daily, "titres peu liquides")
    tests = pd.DataFrame(results)

    # Moyennes par jour d'événement (pour les graphiques) : AR signé moyen et volume anormal moyen
    d = daily.merge(ev[["event_id", "sign", "scheduled", "confounded"]], on="event_id")
    d = d[(d["confounded"] == 0) & (d["tau"] >= -10)]
    d["AR_signed"] = d["AR"] * d["sign"]
    es_daily = (d.groupby(["scheduled", "tau"]).agg(AAR=("AR_signed", "mean"), AV=("AV", "mean"), N=("event_id", "nunique"))
                .reset_index())
    es_daily["CAAR"] = es_daily.groupby("scheduled")["AAR"].cumsum()

    with sqlite3.connect(DB_PATH) as con:
        ev.to_sql("es_events", con, if_exists="replace", index=False)
        es_daily.to_sql("es_daily", con, if_exists="replace", index=False)
        tests.to_sql("es_tests", con, if_exists="replace", index=False)

    pd.set_option("display.width", 250)
    print(tests.round(3).to_string(index=False))


if __name__ == "__main__":
    main()
