"""今と似た地合い (S&P500 が200日線の 2〜7% 下) から始めた surge の成績。similar-periods.md の数字の元。

実行: python reports/surge/2026-12-12/similar_periods.py [--no-fetch]
結果は同じフォルダの similar_periods.json に書く。

- 仮想売買は surge/config.yaml の設定のまま (backtest.run)。2005-06-01 から、手元の最新の日足まで
- 200日線は、売買ルールの地合い判定 (strategy.compute_features の risk_on) と同じ計算 (日米の営業日の和集合、休場日は前の値)
- 「4か月後」は 87営業日後 (backtest.HORIZON)。「3か月後」は 65営業日後 (今回の目標の期限までの残りに合わせた)
- 過去の例は、似た時期の日を月ごとにまとめ、その月の最初の日から始めた成績を出す
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from surge import backtest, data, strategy  # noqa: E402
from surge.cli import load_config  # noqa: E402

GAP_LO, GAP_HI = -0.07, -0.02      # 似た時期: S&P500 が200日線の 2〜7% 下
H4M = backtest.HORIZON              # 87営業日 ≒ 4か月
H3M = 65                            # ≒ 3か月
TARGET = 0.203                      # 12/12 時点で目標までに必要だった値上がり


def dist(x: pd.Series) -> dict:
    return {"n": int(len(x)), "median": round(float(x.median()), 4), "p_ge_20": round(float((x >= .2).mean()), 4),
            "p_ge_10": round(float((x >= .1).mean()), 4), "p_lt_0": round(float((x < 0).mean()), 4),
            "p_le_m10": round(float((x <= -.1).mean()), 4), "p05": round(float(x.quantile(.05)), 4),
            "worst": round(float(x.min()), 4)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true", help="日足を取り直さず、キャッシュだけを使う")
    args = ap.parse_args()

    cfg = load_config()
    p = cfg["params"]
    panel = data.load_panel(refresh=not args.no_fetch)
    feat = strategy.compute_features(panel, p)
    r = backtest.run(panel, p, start="2005-06-01", cost=cfg["execution"]["cost"], feat=feat,
                     max_weight_mult=cfg["execution"]["max_weight_mult"])
    eq = r.equity
    dates = eq.index

    idx = pd.Series(panel.index_close["USD"], index=panel.dates)
    sma = idx.rolling(p.regime_sma, min_periods=p.regime_sma).mean()
    gap = (idx / sma - 1.0).reindex(dates)
    above = gap > 0
    similar = (gap >= GAP_LO) & (gap <= GAP_HI)

    bench = backtest.benchmarks(panel, dates[0], dates[-1])["index_5050"].reindex(dates)
    r4 = backtest.rolling_returns(eq, H4M)
    r3 = backtest.rolling_returns(eq, H3M)
    b4 = backtest.rolling_returns(bench, H4M)

    # 1. 始めた日の地合い別の4か月後
    def sel(mask, s):
        return s[mask.reindex(s.index).fillna(False).astype(bool)]

    table_4m = {"all": dist(r4), "above_sma200": dist(sel(above, r4)), "similar": dist(sel(similar, r4))}

    # 2. 似た時期から、4か月以内に200日線の上に戻ったか
    pos = {d: k for k, d in enumerate(dates)}
    ab = above.to_numpy()
    rec_days, rec_cal = [], []
    starts = [d for d in dates[similar.to_numpy()] if pos[d] + H4M < len(dates)]
    for d in starts:
        k = pos[d]
        nxt = np.flatnonzero(ab[k + 1:k + 1 + H4M])
        if len(nxt):
            rec_days.append(int(nxt[0]) + 1)
            rec_cal.append((dates[k + 1 + nxt[0]] - d).days)
        else:
            rec_days.append(None)
            rec_cal.append(None)
    got = [x for x in rec_days if x is not None]
    recovery = {
        "n_starts": len(starts),
        "p_recovered_within_4m": round(len(got) / len(starts), 4) if starts else None,
        "median_trading_days": float(np.median(got)) if got else None,
        "median_calendar_days": float(np.median([x for x in rec_cal if x is not None])) if got else None,
    }

    # 3. 月ごとの例 (その月で最初に似た時期に入った日から4か月後)
    months = []
    for m, ds in pd.Series(dates[similar.to_numpy()]).groupby(dates[similar.to_numpy()].to_period("M")):
        d0 = ds.iloc[0]
        k = pos[d0]
        done = k + H4M < len(dates)
        months.append({
            "month": str(m), "first_day": str(d0.date()), "days_in_band": int(len(ds)),
            "surge_4m": round(float(r4[d0]), 4) if done else None,
            "index_5050_4m": round(float(b4[d0]), 4) if d0 in b4.index else None,
            "recovered_within_4m": bool(ab[k + 1:k + 1 + H4M].any()) if done else None,
        })

    # 4. 今回の目標 (3か月で +20.3%) に当てはめる
    def target_dist(x):
        return {"n": int(len(x)), "p_ge_target": round(float((x >= TARGET).mean()), 4),
                "p_ge_10": round(float((x >= .1).mean()), 4), "p_lt_0": round(float((x < 0).mean()), 4),
                "median": round(float(x.median()), 4)}

    target_3m = {"target": TARGET, "all": target_dist(r3), "similar": target_dist(sel(similar, r3))}

    out = {
        "period": [str(dates[0].date()), str(dates[-1].date())],
        "band": [GAP_LO, GAP_HI],
        "latest": {"date": str(dates[-1].date()), "sp500": round(float(idx.iloc[-1]), 1),
                   "sma200": round(float(sma.iloc[-1]), 1), "gap": round(float(gap.iloc[-1]), 4)},
        "h4m_by_start": table_4m,
        "recovery_from_similar": recovery,
        "target_3m": target_3m,
        "by_month": months,
    }
    text = json.dumps(out, ensure_ascii=False, indent=2)
    print(text)
    Path(__file__).with_name("similar_periods.json").write_text(text + "\n")


if __name__ == "__main__":
    main()
