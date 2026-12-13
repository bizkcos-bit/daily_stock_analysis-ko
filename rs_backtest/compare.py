# -*- coding: utf-8 -*-
"""
내 조건(RS 점수)과 책에 자주 나오는 전략 다섯 가지를 같은 규칙으로 비교한다.
조건 값은 모두 rs_backtest/config.yaml 에 있다.

모든 전략에 똑같이 적용하는 규칙
- 종목: config 의 universe_file (내 조건과 같은 종목), 기간: start ~ end
- 미래 정보 금지: 그날 종가까지 본 정보로 결정하고, 다음 거래일 시가에 사고판다.
  (② 변동성 돌파만 예외: 그날 시가와 전날 고가·저가로 정한 목표가에 장중에 산다.)
- 비용: 살 때 cost_per_side_pct, 팔 때 cost_per_side_pct
- 가격: Yahoo Finance 수정주가(배당·액면분할 반영). 거래량 0인 날은 거래가 없던 날로 본다.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import load_config, load_universe  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent

INTERPRETATIONS = {
    "common": [
        "미래 정보 금지: 모든 결정은 그날 종가까지의 정보로 하고, 실제 매매는 다음 거래일 시가에 해요(②만 예외).",
        "가격: 평균선·신고가·목표가 판단은 차트에 보이는 실제 가격(액면분할만 반영)으로 하고, RS·모멘텀 순위와 모든 수익률은 배당까지 넣은 가격으로 계산했어요.",
        "수수료와 세금 0.25%는 한 번 사고팔 때 합친 값으로 보고, 살 때 0.125%·팔 때 0.125%씩 뺐어요.",
        "①②④⑤처럼 종목마다 신호가 나는 전략은 돈을 종목 수만큼의 칸에 똑같이 나눠 두고, 종목마다 자기 칸의 돈으로만 사고팔아요(신호가 없으면 그 칸은 현금).",
        "승률·손익비·거래 횟수는 '사서 팔 때까지'를 한 번의 거래로 셌어요. 시험이 끝날 때 들고 있던 종목은 마지막 종가에 판 것으로 쳤어요.",
        "손익비 = 이긴 거래의 평균 수익률 ÷ 진 거래의 평균 손실률(절댓값).",
    ],
    "rs": "내 조건(RS): 매달 마지막 거래일 종가로 RS 점수를 매기고 다음 날(그달 첫 거래일) 시가에 바꿔 들어요. 예전 결과는 같은 날 종가에 바꿨는데, 미래 정보 규칙을 다른 전략과 맞추려고 바꿨어요. 계속 남는 종목은 한 번의 거래로 이어서 셌어요.",
    "trend": "① 20일 평균이 60일 평균을 아래에서 위로 '넘어서는 날'만 사요. 시작할 때 이미 위에 있으면 다음 교차까지 기다려요. 아래로 내려간 다음 날 시가에 팔아요.",
    "breakout": "② 목표가 = 그날 시가 + 전날 (고가−저가)×0.5. 그날 고가가 목표가보다 높으면(같기만 하면 안 삼) 목표가에 샀다고 봐요(시가부터 목표가보다 높으면 시가). 실제로는 그 가격에 못 살 수도 있어 성적이 좋게 나올 수 있어요.",
    "momentum": "③ 매달 마지막 거래일 종가 기준 최근 252거래일 수익률 상위 10종목을 골라, 그달 첫 거래일 시가에 같은 금액씩 바꿔 들어요. 12개월 기록이 없는 종목은 후보에서 빠져요.",
    "new_high": "④ 종가가 직전 252거래일(52주) 종가 최고치를 넘으면 신고가로 봐요(장중 고가 아님). 종가가 20일 평균 아래로 내려가면 다음 날 시가에 팔아요.",
    "dip": "⑤ 종가가 20일 평균보다 10% 넘게 낮으면 사고, 종가가 20일 평균 이상으로 올라오면 '닿았다'고 보고 다음 날 시가에 팔아요(장중에 닿은 것은 보지 않아요).",
    "bench": "코스피 그냥 들고 있기: 시작일 종가부터 끝까지 지수를 들고 있는 것. 지수라 비용은 없고, 거래는 1번으로 셌어요.",
}


# ------------------------------------------------------------------ 데이터

def download(tickers, start, end):
    import yfinance as yf

    # Yahoo 가 계산해 주는 배당 보정 가격은 내려받을 때마다 1천만분의 1 정도씩 달라져서,
    # '고가 = 목표가'처럼 딱 같은 날의 판정이 실행마다 바뀌는 문제가 있었다.
    # 그래서 신호는 실제 가격으로 판단하고, 배당 보정은 수익률 계산에만 쓴다.
    import time

    d = yf.download(tickers, start=start, end=end or None, auto_adjust=False,
                    progress=False, group_by="column", threads=True)
    # Yahoo 가 가끔 한두 종목을 빈손으로 돌려준다. 말없이 빠지면 결과가 바뀌므로 다시 받고, 끝내 못 받으면 멈춘다.
    for attempt in range(3):
        missing = [t for t in tickers if t not in d["Close"].columns or d["Close"][t].dropna().empty]
        if not missing:
            break
        print(f"가격을 못 받은 종목 다시 받는 중 ({attempt + 1}/3): {', '.join(missing)}", file=sys.stderr)
        time.sleep(3)
        for t in missing:
            one = yf.download(t, start=start, end=end or None, auto_adjust=False,
                              progress=False, group_by="column", threads=False)
            if one is not None and not one.empty:
                if isinstance(one.columns, pd.MultiIndex):
                    one.columns = one.columns.get_level_values(0)
                for f in ("Open", "High", "Low", "Close", "Adj Close", "Volume"):
                    d[(f, t)] = one[f].reindex(d.index)
    missing = [t for t in tickers if d["Close"][t].dropna().empty]
    if missing:
        sys.exit(f"가격을 끝내 못 받아 멈췄어요(빼고 돌리면 비교가 달라져요): {', '.join(missing)}. 잠시 뒤 다시 돌려 주세요.")
    # Open/High/Low/Close: 실제 가격(액면분할만 반영, 내려받을 때마다 똑같음) → 사고팔 신호 판단용
    # A* : 배당까지 반영한 가격 → 수익률 계산용 (Yahoo 보정값이라 아주 미세하게 흔들림)
    factor = d["Adj Close"] / d["Close"]
    out = {}
    for f in ("Open", "High", "Low", "Close", "Volume"):
        x = d[f].copy()
        x.index = pd.to_datetime(x.index).tz_localize(None)
        out[f] = x.sort_index()
        if f != "Volume":
            y = d[f] * factor
            y.index = x.index
            out["A" + f] = y.sort_index()
    return out


# ------------------------------------------------------------------ 엔진: 종목별 칸

def slot_signal(o, c, entry, exit_, cost, start_i):
    """신호를 종가에 보고 다음 날 시가에 매매. 반환: 칸의 일별 가치, 거래 수익률 목록."""
    n = len(c)
    val = np.ones(n)
    v, ref, entry_px, in_pos = 1.0, None, None, False
    pend_in = pend_out = False
    trades = []
    last_valid = None
    for i in range(start_i, n):
        if not np.isnan(o[i]):
            if pend_out and in_pos:
                v *= o[i] / ref * (1 - cost)
                trades.append(o[i] / entry_px * (1 - cost) ** 2 - 1)
                in_pos, pend_out = False, False
            elif pend_in and not in_pos:
                v *= (1 - cost)
                ref = entry_px = o[i]
                in_pos, pend_in = True, False
        if in_pos and not np.isnan(c[i]):
            v *= c[i] / ref
            ref = c[i]
            last_valid = c[i]
        val[i] = v
        if np.isnan(c[i]):
            continue
        if in_pos:
            pend_out = bool(exit_[i])
        else:
            pend_in = bool(entry[i])
    if in_pos and last_valid is not None:  # 끝에 들고 있던 것은 마지막 종가에 판 것으로
        trades.append(last_valid / entry_px * (1 - cost) ** 2 - 1)
        val[-1] *= (1 - cost)
    val[:start_i] = 1.0
    return val, trades


def slot_breakout(o, c, ro, rh, rl, k, cost, start_i):
    """o, c: 배당 보정 가격(수익률용) / ro, rh, rl: 실제 가격(목표가 판단용)"""
    n = len(c)
    val = np.ones(n)
    v, in_pos, ref, entry_px = 1.0, False, None, None
    trades = []
    for i in range(start_i, n):
        if in_pos and not np.isnan(o[i]):  # 다음 날 시가에 팔기
            v *= o[i] / ref * (1 - cost)
            trades.append(o[i] / entry_px * (1 - cost) ** 2 - 1)
            in_pos = False
        if (not in_pos and i > 0 and not np.isnan(ro[i]) and not np.isnan(rh[i])
                and not np.isnan(rh[i - 1]) and not np.isnan(rl[i - 1])):
            rng = rh[i - 1] - rl[i - 1]
            target = ro[i] + k * rng
            if rng > 0 and rh[i] > target:  # '넘으면' = 목표가보다 높아야 함(같으면 안 삼)
                entry_px = max(ro[i], target) * (o[i] / ro[i])  # 실제 가격 → 보정 가격
                v *= (1 - cost)
                v *= c[i] / entry_px
                ref = c[i]
                in_pos = True
        val[i] = v
    if in_pos:
        trades.append(ref / entry_px * (1 - cost) ** 2 - 1)
        val[-1] *= (1 - cost)
    val[:start_i] = 1.0
    return val, trades


SLOT_FINALS: dict[str, dict[str, float]] = {}


def run_slots(data, codes, start_i, fn, key=None):
    vals, trades = [], []
    for code in codes:
        v, t = fn(code)
        vals.append(v)
        trades += t
    if key:
        SLOT_FINALS[key] = {code: float(v[-1]) for code, v in zip(codes, vals)}
    return np.mean(vals, axis=0), trades


# ------------------------------------------------------------------ 엔진: 매달 바꿔 들기

def run_monthly(data, codes, start_i, select, cost):
    """select(i) 는 i일 종가까지 보고 고른 종목 목록. 다음 날 시가에 같은 금액씩 바꿔 든다.
    수익률은 배당 보정 가격(AOpen/AClose)으로 계산한다."""
    O, C = data["AOpen"][codes].values, data["AClose"][codes].ffill().values
    idx = data["Close"].index
    n = len(idx)
    month = idx.to_period("M")
    exec_days = {i for i in range(start_i + 1, n) if month[i] != month[i - 1]}

    shares = np.zeros(len(codes))
    cash = 1.0
    val = np.ones(n)
    spells: dict[int, float] = {}
    trades = []
    for i in range(start_i, n):
        if i in exec_days:
            px = np.where(np.isnan(O[i]), C[i - 1], O[i])
            value = cash + np.nansum(shares * px)
            picks = [j for j in select(i - 1) if not np.isnan(O[i, j])]
            new_w = np.zeros(len(codes))
            if picks:
                new_w[picks] = 1 / len(picks)
            old_w = np.where(value > 0, shares * px / value, 0)
            turnover = np.nansum(np.abs(new_w - old_w))
            value *= (1 - turnover * cost)
            shares = np.where(new_w > 0, new_w * value / np.where(px > 0, px, np.nan), 0)
            shares = np.nan_to_num(shares)
            cash = value * (1 - new_w.sum())
            for j in list(spells):
                if j not in picks:
                    trades.append(px[j] / spells.pop(j) * (1 - cost) ** 2 - 1)
            for j in picks:
                spells.setdefault(j, px[j])
        val[i] = cash + np.nansum(shares * C[i])
    for j, ep in spells.items():
        trades.append(C[-1, j] / ep * (1 - cost) ** 2 - 1)
    val[:start_i] = 1.0
    if spells:
        val[-1] *= (1 - cost * sum(shares[j] * C[-1, j] for j in spells) / val[-1])
    return val, trades


def rs_select_factory(C_df, weights, threshold):
    C = C_df.values
    longest = max(weights)

    def select(i):
        raw = {}
        for j in range(C.shape[1]):
            col = C[: i + 1, j]
            valid = col[~np.isnan(col)]
            if len(valid) <= longest or np.isnan(C[i, j]):
                continue
            last = valid[-1]
            raw[j] = sum(w * (last / valid[-1 - lb] - 1) for lb, w in weights.items())
        if not raw:
            return []
        s = pd.Series(raw)
        if len(s) == 1:
            return list(s.index)
        score = (1 + 98 * (s.rank(method="average") - 1) / (len(s) - 1)).round(0)
        return list(score[score >= threshold].index)
    return select


def momentum_select_factory(C_df, lookback, top_n):
    raw = C_df.values

    def select(i):
        r = np.full(raw.shape[1], np.nan)
        for j in range(raw.shape[1]):
            valid = raw[: i + 1, j][~np.isnan(raw[: i + 1, j])]
            if len(valid) > lookback and not np.isnan(raw[i, j]):
                r[j] = valid[-1] / valid[-1 - lookback] - 1  # 실제 거래일 252개 전과 비교
        ok = [j for j in range(raw.shape[1]) if not np.isnan(r[j])]
        return sorted(ok, key=lambda j: r[j], reverse=True)[:top_n]
    return select


# ------------------------------------------------------------------ 성적

def scorecard(val, trades, idx, start_i):
    eq = pd.Series(val[start_i:], index=idx[start_i:])
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    total = eq.iloc[-1] / eq.iloc[0] - 1
    t = np.array(trades)
    wins, losses = t[t > 0], t[t <= 0]
    return {
        "총수익률": total,
        "연평균 수익률": (1 + total) ** (1 / years) - 1 if total > -1 else -1.0,
        "최대 낙폭": float((eq / eq.cummax() - 1).min()),
        "승률": float(len(wins) / len(t)) if len(t) else None,
        "손익비": float(wins.mean() / abs(losses.mean())) if len(wins) and len(losses) and losses.mean() != 0 else None,
        "거래 횟수": int(len(t)),
        "_years": years,
        "_from": f"{eq.index[0]:%Y-%m-%d}",
        "_to": f"{eq.index[-1]:%Y-%m-%d}",
    }


def fmt_row(name, s):
    def pct(v, signed=True):
        if v is None:
            return "—"
        return f"{v * 100:+.1f}%" if signed else f"{v * 100:.1f}%"
    pl = "—" if s["손익비"] is None else f"{s['손익비']:.2f}"
    return (f"| {name} | {pct(s['총수익률'])} | {pct(s['연평균 수익률'])} | {pct(s['최대 낙폭'])} | "
            f"{pct(s['승률'], False)} | {pl} | {s['거래 횟수']:,}회 |")


# ------------------------------------------------------------------ 실행

def main():
    cfg = load_config(HERE / "config.yaml")
    bs = cfg["book_strategies"]
    cost = float(cfg["cost_per_side_pct"]) / 100
    names = load_universe(ROOT / cfg["universe_file"])
    codes_all = list(names)

    start = pd.Timestamp(cfg["start"])
    fetch_start = (start - pd.Timedelta(days=420)).strftime("%Y-%m-%d")
    data = download(codes_all + [cfg["benchmark"]], fetch_start, cfg.get("end"))

    # 거래량 0인 날 = 거래 없음
    vol = data["Volume"]
    for f in ("Open", "High", "Low", "Close", "AOpen", "AHigh", "ALow", "AClose"):
        m = data[f][codes_all].where(vol[codes_all] > 0)
        data[f] = pd.concat([m, data[f][[cfg["benchmark"]]]], axis=1)
    data["Close"] = data["Close"].dropna(how="all")
    idx = data["Close"].index
    for f in ("Open", "High", "Low", "Volume", "AOpen", "AHigh", "ALow", "AClose"):
        data[f] = data[f].reindex(idx)

    codes = [c for c in codes_all if data["Close"][c].notna().any()]
    dropped = [names[c] for c in codes_all if c not in codes]
    # 시작일 바로 전 거래일 종가를 출발점(=1)으로 둔다
    start_i = int(np.searchsorted(idx, start)) - 1

    O = {c: data["Open"][c].values for c in codes}
    H = {c: data["High"][c].values for c in codes}
    L = {c: data["Low"][c].values for c in codes}
    Cl = {c: data["Close"][c].values for c in codes}
    # 수익률 계산용 (배당 보정)
    AO = {c: data["AOpen"][c].values for c in codes}
    AC = {c: data["AClose"][c].values for c in codes}

    # 거래가 없던 날(빈칸)은 건너뛰고 실제 거래일만으로 평균을 낸 뒤 원래 날짜에 다시 맞춘다
    def ma(c, w):
        s = data["Close"][c].dropna()
        return s.rolling(w, min_periods=w).mean().reindex(idx).values

    results = []

    # 내 조건: RS
    weights = {int(k): float(v) for k, v in cfg["rs_lookback_weights"].items()}
    # 순위(RS·모멘텀)는 배당까지 넣은 수익률로 매긴다 (예전 내 조건과 같음)
    C_df = data["AClose"][codes]
    for th in cfg["thresholds"]:
        v, t = run_monthly(data, codes, start_i, rs_select_factory(C_df, weights, float(th)), cost)
        results.append((f"내 조건: RS {th}점 이상", "rs", v, t))

    # ① 추세 따라가기
    p = bs["trend"]
    def trend(c):
        # 실제 거래일끼리 비교해야 휴장일 다음 날에 가짜 교차가 생기지 않는다
        s = data["Close"][c].dropna()
        f = s.rolling(p["fast_ma"], min_periods=p["fast_ma"]).mean()
        sl = s.rolling(p["slow_ma"], min_periods=p["slow_ma"]).mean()
        ok = f.notna() & sl.notna()
        above = (f > sl) & ok
        cross_up = above & ~above.shift(1, fill_value=False) & ok.shift(1, fill_value=False)
        below = ~(f > sl) & ok
        return slot_signal(AO[c], AC[c],
                           cross_up.reindex(idx, fill_value=False).values,
                           below.reindex(idx, fill_value=False).values, cost, start_i)
    v, t = run_slots(data, codes, start_i, trend, "trend")
    results.append(("① 추세 따라가기 (20일선이 60일선 위로)", "trend", v, t))

    # ② 변동성 돌파
    k = float(bs["breakout"]["k"])
    v, t = run_slots(data, codes, start_i, lambda c: slot_breakout(AO[c], AC[c], O[c], H[c], L[c], k, cost, start_i), "breakout")
    results.append(("② 변동성 돌파 (k=0.5, 다음 날 시가 매도)", "breakout", v, t))

    # ③ 모멘텀
    p = bs["momentum"]
    v, t = run_monthly(data, codes, start_i, momentum_select_factory(C_df, p["lookback_days"], p["top_n"]), cost)
    results.append(("③ 모멘텀 (12개월 상위 10종목, 매달)", "momentum", v, t))

    # ④ 신고가
    p = bs["new_high"]
    def new_high(c):
        s = data["Close"][c].dropna()
        prior_max = s.shift(1).rolling(p["high_days"], min_periods=p["high_days"]).max().reindex(idx).values
        cl = Cl[c]
        return slot_signal(AO[c], AC[c], cl > prior_max, cl < ma(c, p["exit_ma"]), cost, start_i)
    v, t = run_slots(data, codes, start_i, new_high, "new_high")
    results.append(("④ 신고가 (52주 신고가 매수, 20일선 아래 매도)", "new_high", v, t))

    # ⑤ 많이 빠졌을 때 사기
    p = bs["dip"]
    def dip(c):
        m = ma(c, p["ma"])
        cl = Cl[c]
        return slot_signal(AO[c], AC[c], cl < m * (1 - p["drop_pct"] / 100), cl >= m, cost, start_i)
    v, t = run_slots(data, codes, start_i, dip, "dip")
    results.append(("⑤ 많이 빠졌을 때 사기 (20일선 -10%)", "dip", v, t))

    # 코스피 그냥 들고 있기
    b = data["Close"][cfg["benchmark"]].ffill().values
    bval = b / b[start_i]
    bench_total = bval[-1] - 1
    bench = (f"{cfg['benchmark_name']} 그냥 들고 있기 (기준)", "bench", bval, [bench_total])

    rows, summary = [], []
    for name, key, v, t in results + [bench]:
        s = scorecard(v, t, idx, start_i)
        if key == "bench":
            s["승률"], s["손익비"] = None, None
        rows.append(fmt_row(name, s))
        summary.append({"name": name, "key": key, **{k: v for k, v in s.items()}})

    first = summary[0]
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    header = "| 전략 | 총수익률 | 연평균 | 최대 낙폭 | 승률 | 손익비 | 거래 횟수 |\n|---|---:|---:|---:|---:|---:|---:|"
    table = header + "\n" + "\n".join(rows[:-1]) + "\n" + rows[-1].replace("| 코스피", "| **코스피").replace(") |", ")** |", 1)
    notes = "\n".join(f"- {x}" for x in INTERPRETATIONS["common"])
    per = "\n".join(f"- {INTERPRETATIONS[k]}" for k in ("rs", "trend", "breakout", "momentum", "new_high", "dip", "bench"))
    md = (
        f"# 내 조건 vs 책에 자주 나오는 전략 다섯 가지\n\n"
        f"- 기간: {first['_from']} ~ {first['_to']} ({first['_years']:.1f}년)\n"
        f"- 종목: 한국 대형주 {len(codes)}개 (`{cfg['universe_file']}`)"
        + (f", 데이터가 없어 뺀 종목: {', '.join(dropped)}" if dropped else "") + "\n"
        f"- 수수료와 세금: 사고팔 때 합쳐 {float(cfg['cost_per_side_pct']) * 2:.2f}%\n"
        f"- 조건 파일: `rs_backtest/config.yaml` · 계산 시각 {stamp}\n\n"
        f"{table}\n\n"
        f"**책에 나오는 전략과 비교한 공부용 결과이며, 어느 전략도 추천이 아님.**\n\n"
        f"## 규칙이 애매한 곳을 이렇게 해석했어요\n{per}\n\n"
        f"## 모든 전략에 똑같이 적용한 것\n{notes}\n\n"
        f"## 꼭 알아 둘 점\n"
        f"- 비교 대상 {len(codes)}개는 '지금' 대형주예요. 10년 전에는 작았다가 크게 오른 종목이 미리 들어가 있어서(생존 편향), "
        f"모든 전략의 성적이 실제보다 좋게 나올 수 있어요.\n"
        f"- LG에너지솔루션(2022년 상장)·에코프로비엠(2019년 상장)처럼 늦게 상장한 종목은 상장 뒤부터만 쓰였어요.\n"
    )
    labels = {"trend": "①", "breakout": "②", "new_high": "④", "dip": "⑤"}
    lines = []
    for key, finals in SLOT_FINALS.items():
        s = pd.Series(finals)
        losing = int((s < 1).sum())
        top = s.sort_values(ascending=False).head(2)
        share = (top - 1).clip(lower=0).sum() / max((s - 1).clip(lower=0).sum(), 1e-12)
        lines.append(
            f"- {labels[key]} {len(s)}칸 중 손해 본 칸 {losing}개 · 가장 많이 번 칸: "
            + ", ".join(f"{names[c]} {(v - 1) * 100:+.0f}%" for c, v in top.items())
            + f" (번 돈의 {share * 100:.0f}%가 이 두 칸에서)")
    md += "\n## 칸별 쏠림 (종목마다 신호가 나는 전략)\n" + "\n".join(lines) + "\n"
    out = HERE / "results"
    out.mkdir(exist_ok=True)
    path = out / f"book_compare_{stamp}.md"
    path.write_text(md, encoding="utf-8")
    (out / f"book_compare_{stamp}.json").write_text(
        json.dumps({
            "created": stamp,
            "period": f"{first['_from']} ~ {first['_to']} ({first['_years']:.1f}년)",
            "universe_size": len(codes),
            "round_trip_cost_pct": float(cfg["cost_per_side_pct"]) * 2,
            "rows": summary,
            "dropped": dropped,
            "interpretations": [INTERPRETATIONS[k] for k in
                                ("rs", "trend", "breakout", "momentum", "new_high", "dip", "bench")],
            "common_rules": INTERPRETATIONS["common"],
            "concentration": [x[2:] for x in lines],
        }, ensure_ascii=False, indent=1),
        encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(md)
    print("저장:", path)


if __name__ == "__main__":
    main()
