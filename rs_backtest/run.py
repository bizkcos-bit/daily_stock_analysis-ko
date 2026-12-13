# -*- coding: utf-8 -*-
"""
RS(상대강도) 점수 백테스트

규칙 (조건 값은 모두 rs_backtest/config.yaml 에 있음)
1. 매 리밸런싱 날(기본: 매달 마지막 거래일)에 비교 대상 종목마다 가중 수익률을 구한다.
2. 그 값의 순위를 1~99점으로 바꾼 것이 RS 점수 (가장 강한 종목 99점).
3. RS 점수가 기준 이상인 종목을 같은 금액씩 사서 다음 리밸런싱 날까지 들고 간다.
   맞는 종목이 없으면 그 기간은 현금(0%).
4. 비중이 바뀐 만큼 사고판 비용을 뺀다.

가격은 Yahoo Finance 수정주가(배당·액면분할 반영)를 쓴다.
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent


# ------------------------------------------------------------------ 준비

def load_config(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def load_universe(csv_path: Path) -> dict[str, str]:
    """{코드: 표시 이름}. 별칭 중 한글 이름이 있으면 그걸 쓴다."""
    df = pd.read_csv(csv_path, dtype=str)
    names = {}
    for _, row in df.iterrows():
        aliases = str(row.get("aliases") or "").split("|")
        korean = next((a for a in aliases if re.search(r"[가-힣]", a)), None)
        names[row["ts_code"].strip().upper()] = korean or (aliases[0].strip() if aliases[0].strip() else None) \
            or row.get("enname") or row["ts_code"]
    return names


def download_closes(tickers: list[str], start: str, end: str | None) -> pd.DataFrame:
    import yfinance as yf

    data = yf.download(
        tickers, start=start, end=end or None, auto_adjust=True,
        progress=False, group_by="column", threads=True,
    )
    closes = data["Close"] if isinstance(data.columns, pd.MultiIndex) else data[["Close"]]
    if not isinstance(data.columns, pd.MultiIndex):
        closes.columns = tickers
    closes.index = pd.to_datetime(closes.index).tz_localize(None)
    return closes.sort_index()


# ------------------------------------------------------------------ 계산

def rs_scores(closes: pd.DataFrame, day: pd.Timestamp, weights: dict[int, float]) -> pd.Series:
    """그날 기준 RS 점수(1~99). 가장 긴 기간만큼 데이터가 없는 종목은 빠진다."""
    hist = closes.loc[:day]
    longest = max(weights)
    raw = {}
    for code in closes.columns:
        s = hist[code].dropna()
        if len(s) <= longest or s.index[-1] != day:
            continue
        last = s.iloc[-1]
        raw[code] = sum(w * (last / s.iloc[-1 - lb] - 1) for lb, w in weights.items())
    if not raw:
        return pd.Series(dtype=float)
    raw = pd.Series(raw)
    n = len(raw)
    if n == 1:
        return pd.Series(99.0, index=raw.index)
    rank = raw.rank(method="average")  # 1 = 가장 약함
    return (1 + 98 * (rank - 1) / (n - 1)).round(0)


def run_one(closes, bench, rebal_days, weights, threshold, cost_pct):
    equity = pd.Series(dtype=float)
    value = 1.0
    prev_w: dict[str, float] = {}
    periods = []

    for i, day in enumerate(rebal_days[:-1]):
        nxt = rebal_days[i + 1]
        scores = rs_scores(closes, day, weights)
        picks = sorted(scores[scores >= threshold].index.tolist())
        new_w = {c: 1 / len(picks) for c in picks} if picks else {}

        turnover = sum(abs(new_w.get(c, 0) - prev_w.get(c, 0)) for c in set(new_w) | set(prev_w))
        cost = turnover * cost_pct / 100
        value *= (1 - cost)

        window = closes.loc[day:nxt]
        if picks:
            rel = window[picks].ffill() / window[picks].ffill().iloc[0]
            curve = rel.mean(axis=1)
            # 기간 끝의 실제 비중(값이 변한 만큼 흘러감)을 다음 비용 계산에 씀
            end_vals = rel.iloc[-1]
            prev_w = (end_vals / end_vals.sum()).to_dict()
        else:
            curve = pd.Series(1.0, index=window.index)
            prev_w = {}

        seg = value * curve
        equity = pd.concat([equity, seg.iloc[1:] if len(equity) else seg])
        period_ret = curve.iloc[-1] * (1 - cost) - 1
        value = seg.iloc[-1]

        b = bench.loc[day:nxt].dropna()
        bench_ret = b.iloc[-1] / b.iloc[0] - 1 if len(b) > 1 else np.nan
        periods.append({
            "date": day, "picks": picks, "n_universe": len(scores),
            "ret": period_ret, "bench_ret": bench_ret, "cost": cost,
        })
    return equity, pd.DataFrame(periods)


def stats(equity: pd.Series, periods: pd.DataFrame, bench: pd.Series) -> dict:
    years = (equity.index[-1] - equity.index[0]).days / 365.25
    total = equity.iloc[-1] / equity.iloc[0] - 1
    mdd = (equity / equity.cummax() - 1).min()
    b = bench.loc[equity.index[0]:equity.index[-1]].dropna()
    b_total = b.iloc[-1] / b.iloc[0] - 1
    b_mdd = (b / b.cummax() - 1).min()
    invested = periods[periods["picks"].map(len) > 0]
    return {
        "기간": f"{equity.index[0]:%Y-%m-%d} ~ {equity.index[-1]:%Y-%m-%d} ({years:.1f}년)",
        "총수익률": total,
        "연평균 수익률": (1 + total) ** (1 / years) - 1,
        "최대 낙폭": mdd,
        "코스피 총수익률": b_total,
        "코스피 연평균": (1 + b_total) ** (1 / years) - 1,
        "코스피 최대 낙폭": b_mdd,
        "월 승률": (periods["ret"] > 0).mean(),
        "코스피를 이긴 달": (periods["ret"] > periods["bench_ret"]).mean(),
        "평균 보유 종목 수": periods["picks"].map(len).mean(),
        "현금으로 쉰 달": int((periods["picks"].map(len) == 0).sum()),
        "전체 달 수": len(periods),
        "매매 비용 합계": periods["cost"].sum(),
        "투자한 달 평균 수익률": invested["ret"].mean() if len(invested) else np.nan,
    }


# ------------------------------------------------------------------ 출력

PCT_KEYS = {"총수익률", "연평균 수익률", "최대 낙폭", "코스피 총수익률", "코스피 연평균",
            "코스피 최대 낙폭", "월 승률", "코스피를 이긴 달", "매매 비용 합계", "투자한 달 평균 수익률"}


def fmt(key, v):
    if isinstance(v, str):
        return v
    if v is None or (isinstance(v, float) and np.isnan(v)):
        return "확인 못 함"
    if key in PCT_KEYS:
        return f"{v * 100:+.1f}%" if key not in {"월 승률", "코스피를 이긴 달", "매매 비용 합계"} else f"{v * 100:.1f}%"
    if key == "평균 보유 종목 수":
        return f"{v:.1f}개"
    if key in {"현금으로 쉰 달", "전체 달 수"}:
        return f"{v}달"
    return str(v)


def top_holdings(periods, names, k=5):
    counts = pd.Series([c for p in periods["picks"] for c in p]).value_counts().head(k)
    total = len(periods)
    return ", ".join(f"{names.get(c, c)} {n}/{total}달" for c, n in counts.items()) or "없음"


def scorecard_md(th, st, periods, names, cfg, dropped, universe_n):
    lines = [f"# RS {th}점 이상 성적표", ""]
    lines += ["| 항목 | 값 |", "|---|---|"]
    lines += [f"| {k} | {fmt(k, v)} |" for k, v in st.items()]
    lines += ["", f"- 가장 자주 산 종목: {top_holdings(periods, names)}"]
    last = periods.iloc[-1]
    lines += [f"- 마지막 리밸런싱({last['date']:%Y-%m-%d})에 고른 종목: "
              + (", ".join(names.get(c, c) for c in last["picks"]) or "없음(현금)")]
    lines += ["", "## 조건", f"- 비교 대상: {universe_n}개 종목 (`{cfg['universe_file']}`)",
              f"- RS 가중치(거래일:가중치): {cfg['rs_lookback_weights']}",
              f"- 리밸런싱: 매달 마지막 거래일 · 같은 금액씩 · 한쪽 비용 {cfg['cost_per_side_pct']}%"]
    if dropped:
        lines += [f"- 가격을 받지 못해 뺀 종목: {', '.join(dropped)}"]
    lines += ["", "## 달별 기록", "| 리밸런싱 날 | 고른 종목 수 | 그달 수익률 | 코스피 |", "|---|---|---|---|"]
    for _, p in periods.iterrows():
        lines.append(f"| {p['date']:%Y-%m-%d} | {len(p['picks'])} | {p['ret'] * 100:+.1f}% | "
                     + (f"{p['bench_ret'] * 100:+.1f}% |" if pd.notna(p['bench_ret']) else "확인 못 함 |"))
    return "\n".join(lines) + "\n"


def compare_md(all_stats: dict[int, dict]) -> str:
    ths = list(all_stats)
    head = "| 항목 | " + " | ".join(f"RS {t}점 이상" for t in ths) + " |"
    sep = "|---|" + "---|" * len(ths)
    keys = list(next(iter(all_stats.values())).keys())
    rows = [f"| {k} | " + " | ".join(fmt(k, all_stats[t][k]) for t in ths) + " |" for k in keys]
    return "\n".join([head, sep, *rows]) + "\n"


# ------------------------------------------------------------------ 실행

def main():
    ap = argparse.ArgumentParser(description="RS 점수 백테스트")
    ap.add_argument("--config", default=str(HERE / "config.yaml"))
    args = ap.parse_args()

    cfg = load_config(Path(args.config))
    weights = {int(k): float(v) for k, v in cfg["rs_lookback_weights"].items()}
    names = load_universe(ROOT / cfg["universe_file"])
    tickers = list(names)

    start = pd.Timestamp(cfg["start"])
    fetch_start = (start - pd.Timedelta(days=int(max(weights) * 1.6) + 30)).strftime("%Y-%m-%d")
    end = cfg.get("end") or None

    closes = download_closes(tickers, fetch_start, end)
    dropped = [names.get(c, c) for c in tickers if c not in closes.columns or closes[c].dropna().empty]
    closes = closes.dropna(axis=1, how="all")
    bench = download_closes([cfg["benchmark"]], fetch_start, end).iloc[:, 0].dropna()

    days = closes.loc[start:].dropna(how="all").index
    rebal = pd.Series(days, index=days).groupby(days.to_period(cfg.get("rebalance", "M"))).last().tolist()
    if days[-1] not in rebal:
        rebal.append(days[-1])

    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")

    all_stats = {}
    summary = {
        "created": stamp,
        "config": {k: cfg[k] for k in ("thresholds", "universe_file", "start", "end", "rebalance",
                                        "cost_per_side_pct", "benchmark", "benchmark_name")},
        "rs_lookback_weights": {str(k): v for k, v in weights.items()},
        "universe_size": int(closes.shape[1]),
        "dropped": dropped,
        "runs": [],
    }
    for th in cfg["thresholds"]:
        equity, periods = run_one(closes, bench, rebal, weights, float(th), float(cfg["cost_per_side_pct"]))
        st = stats(equity, periods, bench)
        all_stats[th] = st
        summary["runs"].append({
            "threshold": th,
            "stats": {k: (None if isinstance(v, float) and np.isnan(v) else
                          (float(v) if isinstance(v, (float, np.floating)) else
                           (int(v) if isinstance(v, (int, np.integer)) else v)))
                      for k, v in st.items()},
            "stats_text": {k: fmt(k, v) for k, v in st.items()},
            "top_holdings": top_holdings(periods, names),
            "last_picks": [names.get(c, c) for c in periods.iloc[-1]["picks"]],
            "last_rebalance": f"{periods.iloc[-1]['date']:%Y-%m-%d}",
            "periods": [{
                "date": f"{p['date']:%Y-%m-%d}",
                "picks": [names.get(c, c) for c in p["picks"]],
                "ret": round(float(p["ret"]), 6),
                "bench_ret": None if pd.isna(p["bench_ret"]) else round(float(p["bench_ret"]), 6),
            } for _, p in periods.iterrows()],
        })
        md = scorecard_md(th, st, periods, names, cfg, dropped, closes.shape[1])
        (out_dir / f"rs{th}_{stamp}.md").write_text(md, encoding="utf-8")
        equity.rename("value").to_csv(out_dir / f"rs{th}_{stamp}_equity.csv", encoding="utf-8")

    cmp = compare_md(all_stats)
    header = (f"# RS 기준 점수 비교 ({stamp})\n\n"
              f"비교 대상 {closes.shape[1]}개 종목 · 매달 마지막 거래일에 다시 고름 · 조건 파일: rs_backtest/config.yaml\n\n")
    (out_dir / f"compare_{stamp}.md").write_text(header + cmp, encoding="utf-8")
    import json
    (out_dir / f"summary_{stamp}.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    sys.stdout.reconfigure(encoding="utf-8")
    print(header + cmp)
    for th in cfg["thresholds"]:
        print(f"[RS {th}] 가장 자주 산 종목은 성적표 파일 참고: results/rs{th}_{stamp}.md")
    if dropped:
        print("가격을 받지 못해 뺀 종목:", ", ".join(dropped))


if __name__ == "__main__":
    main()
