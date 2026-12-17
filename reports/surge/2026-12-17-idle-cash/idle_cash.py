"""買えない間の現金を S&P500 の投資信託で持つ案の検証。比べ方と基準は同じフォルダの PROTOCOL.md (結果を見る前にコミット)。

実行: python reports/surge/2026-12-17-idle-cash/idle_cash.py [--no-fetch]
結果は同じフォルダの result.json に書く。投信の値段は SPY の調整後終値 (配当込み) を円換算したもの。
"""
import argparse
import dataclasses
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from surge import backtest as bt, data, strategy  # noqa: E402
from surge.cli import load_config  # noqa: E402

START = "2005-06-01"
PERIODS = [("2005-06-01", "2012-12-31"), ("2013-01-01", "2019-12-31"), ("2020-01-01", None)]
VARIANTS = {"A": None, "B": 0.5, "C": 1.0}
GAP_LO, GAP_HI = -0.07, -0.02
STRESS = {"2007-10〜2009-03": ("2007-10-01", "2009-03-31"), "2022": ("2022-01-01", "2022-12-31"),
          "2020-02〜04": ("2020-02-01", "2020-04-30"), "2018-10〜12": ("2018-10-01", "2018-12-31")}


def park_series(panel: data.Panel, refresh: bool) -> tuple[np.ndarray, np.ndarray]:
    if refresh:
        data.fetch(["SPY"])
    spy = data.read_cache(["SPY"])["SPY"]["Adj Close"].dropna()
    usd = next(j for j, t in enumerate(panel.tickers) if data.currency(t) == "USD")
    px = spy.reindex(panel.dates.union(spy.index)).sort_index().ffill().reindex(panel.dates).to_numpy(float)
    traded = panel.dates.isin(spy.index)
    return px * panel.fx[:, usd], np.asarray(traded)


def run(panel, p, frac, px, traded, settle=5, **kw):
    park = None if frac is None else bt.Park(px=px, traded=traded, frac=frac, settle=settle)
    return bt.run(panel, p, park=park, **kw)


def short(s: dict) -> dict:
    h = s["h4m"]
    return {"cagr": s["cagr"], "max_dd": s["max_drawdown"], "sharpe": s["sharpe"], "4m_median": h["median"],
            "4m_p_ge_20": h["p_ge_20"], "4m_p_lt_0": h["p_lt_0"], "4m_p05": h["p05"], "4m_worst": h["worst"]}


def window_dd(eq: pd.Series, a, b) -> float:
    x = eq.loc[a:b]
    return float(-(x / x.cummax() - 1).min())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true")
    args = ap.parse_args()
    cfg = load_config()
    base, ex = cfg["params"], cfg["execution"]
    panel = data.load_panel(refresh=not args.no_fetch)
    px, traded = park_series(panel, not args.no_fetch)
    kw = dict(cost=ex["cost"], max_weight_mult=ex["max_weight_mult"])
    out = {"period": None, "main": {}, "reference_settle0": {}, "periods": {}, "robust": {}, "similar_start_4m": {},
           "stress_max_dd": {}, "criteria": {}}

    # 1. 本番と同じ条件で通し
    feat = strategy.compute_features(panel, base)
    eqs = {}
    for name, f in VARIANTS.items():
        r = run(panel, base, f, px, traded, start=START, feat=feat, **kw)
        eqs[name] = r.equity
        years = len(r.equity) / bt.YEAR
        out["main"][name] = {**short(r.stats()), "trades": int(len(r.trades)),
                             "park_orders_per_year": round(r.park_orders / years, 1),
                             "avg_park": float(r.park.mean()) if r.park is not None else 0.0,
                             "avg_stock": float(r.exposure.mean()),
                             "yearly": {int(y): round(float(v), 4) for y, v in bt.yearly_returns(r.equity).items()}}
        if f is not None:
            r0 = run(panel, base, f, px, traded, settle=0, start=START, feat=feat, **kw)
            out["reference_settle0"][name] = short(r0.stats())
    out["period"] = [str(eqs["A"].index[0].date()), str(eqs["A"].index[-1].date())]

    # 2. 時期ごと (それぞれ40万円から)
    for a, b in PERIODS:
        key = f"{a[:7]}〜{(b or out['period'][1])[:7]}"
        out["periods"][key] = {n: short(run(panel, base, f, px, traded, start=a, end=b, feat=feat, **kw).stats())
                               for n, f in VARIANTS.items()}

    # 3. 16通り (株数は丸めない)
    rows = []
    for n_top in (4, 5, 6, 8):
        for lb in ((63, 126, 252), (126, 252), (63, 126), (21, 63, 126)):
            p = dataclasses.replace(base, top_n=n_top, hold_rank=4 * n_top, lookbacks=lb)
            ft = strategy.compute_features(panel, p)
            for name, f in VARIANTS.items():
                s = run(panel, p, f, px, traded, start=START, end=None, integer=False, feat=ft, cost=ex["cost"]).stats()
                rows.append({"variant": name, "top_n": n_top, "lookbacks": "/".join(map(str, lb)), **short(s)})
    rb = pd.DataFrame(rows)
    rb.round(4).to_csv(Path(__file__).with_name("robust.csv"), index=False)
    mean = rb.drop(columns=["top_n", "lookbacks"]).groupby("variant").mean()
    out["robust"] = {v: {k: round(float(x), 4) for k, x in mean.loc[v].items()} for v in mean.index}

    # 4. 参考: 似た時期から始めた4か月後、下げ相場の最大下落
    idx = pd.Series(panel.index_close["USD"], index=panel.dates)
    gap = (idx / idx.rolling(base.regime_sma, min_periods=base.regime_sma).mean() - 1)
    for name, eq in eqs.items():
        r4 = bt.rolling_returns(eq)
        sim = r4[((gap >= GAP_LO) & (gap <= GAP_HI)).reindex(r4.index).fillna(False).astype(bool)]
        out["similar_start_4m"][name] = {"n": int(len(sim)), "median": float(sim.median()), "p_ge_20": float((sim >= .2).mean()),
                                         "p_lt_0": float((sim < 0).mean()), "p05": float(sim.quantile(.05))}
        out["stress_max_dd"][name] = {k: round(window_dd(eq, a, b), 4) for k, (a, b) in STRESS.items()}

    # 5. 採用の基準 (PROTOCOL.md)
    A = out["robust"]["A"]
    for v in ("B", "C"):
        X = out["robust"][v]
        wins = sum(out["periods"][k][v]["cagr"] > out["periods"][k]["A"]["cagr"] for k in out["periods"])
        out["criteria"][v] = {
            "1_cagr_higher": X["cagr"] > A["cagr"],
            "2_max_dd_within_2pt": X["max_dd"] <= A["max_dd"] + 0.02,
            "3_p_ge_20_not_lower": X["4m_p_ge_20"] >= A["4m_p_ge_20"],
            "4_p05_within_2pt": X["4m_p05"] >= A["4m_p05"] - 0.02,
            "5_periods_2_of_3": wins >= 2,
            "periods_won": wins,
        }
    text = json.dumps(out, ensure_ascii=False, indent=2, default=float)
    Path(__file__).with_name("result.json").write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    main()
