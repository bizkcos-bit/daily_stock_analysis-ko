# -*- coding: utf-8 -*-
"""
아침 한 장 브리핑 (디스코드용)

긴 분석은 reports/ 보고서 파일에만 남기고, 디스코드에는 휴대폰 한 화면에 들어오는
짧은 메시지를 보낸다. 숫자는 모두 이 모듈이 Yahoo Finance에서 실제로 받아 온 값만 쓰고,
받지 못한 값은 "확인 못 함"으로 적는다.

메시지 순서
1. 오늘 자세: 코스피·코스닥·나스닥 종가가 35일 평균 위면 단기 ✓, 120일 평균 위면 스윙 ✓
2. 지난밤 미국: S&P500·나스닥·필라델피아 반도체 지수의 마지막 거래일 등락률
3. 종목마다 세 줄(결론 / 20일 평균·최근 20일 최고가 / 미국 짝꿍 등락률) + 근거 뉴스 한 건
4. 맨 아래 규칙 한 줄
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import requests

logger = logging.getLogger(__name__)

NA = "확인 못 함"

POSTURE_INDICES: List[Tuple[str, str]] = [
    ("코스피", "^KS11"),
    ("코스닥", "^KQ11"),
    ("나스닥", "^IXIC"),
]

US_INDICES: List[Tuple[str, str]] = [
    ("S&P500", "^GSPC"),
    ("나스닥", "^IXIC"),
    ("필라델피아 반도체", "^SOX"),
]

# 종목코드 → (미국 짝꿍 티커, 짝꿍 이름, 고른 이유)
# .env 의 MORNING_CARD_PEERS 에 JSON 으로 덮어쓸 수 있다.
# 예: {"005930.KS": ["MU", "마이크론", "메모리 반도체 경쟁사"]}
DEFAULT_PEERS: Dict[str, Tuple[str, str, str]] = {
    "005930.KS": ("MU", "마이크론", "미국 대표 메모리 반도체 회사, 삼성 이익의 중심이 메모리"),
    "000660.KS": ("MU", "마이크론", "메모리만 만드는 회사끼리, HBM 경쟁사"),
    "005380.KS": ("GM", "GM", "미국 대표 대중차 완성차 회사"),
}

KOREAN_NAMES: Dict[str, str] = {
    "005930.KS": "삼성전자",
    "000660.KS": "SK하이닉스",
    "005380.KS": "현대차",
}


# ---------------------------------------------------------------- 데이터 받기

def _history(ticker: str, period: str = "1y"):
    """일봉 받기. 실패하면 None."""
    try:
        import yfinance as yf

        df = yf.Ticker(ticker).history(period=period, interval="1d", auto_adjust=False)
        if df is None or df.empty:
            logger.warning("[아침 한 장] %s 시세를 받지 못함 (빈 데이터)", ticker)
            return None
        return df.dropna(subset=["Close"])
    except Exception as e:  # noqa: BLE001 - 네트워크/파싱 오류는 '확인 못 함'으로 처리
        logger.warning("[아침 한 장] %s 시세 받기 실패: %s", ticker, e)
        return None


def _last_change_pct(df) -> Tuple[Optional[float], Optional[str]]:
    """마지막 거래일 종가의 전일 대비 등락률(%)과 그 날짜."""
    if df is None or len(df) < 2:
        return None, None
    last, prev = float(df["Close"].iloc[-1]), float(df["Close"].iloc[-2])
    if prev == 0:
        return None, None
    return (last / prev - 1) * 100, df.index[-1].strftime("%m/%d")


def _above_ma(df, window: int) -> Optional[bool]:
    if df is None or len(df) < window:
        return None
    ma = float(df["Close"].tail(window).mean())
    return float(df["Close"].iloc[-1]) > ma


def _google_news_top(name: str) -> Optional[Tuple[str, str]]:
    """구글 뉴스 RSS(키 필요 없음)에서 최근 3일 기사 한 건의 (제목, 링크)."""
    url = (
        "https://news.google.com/rss/search?q="
        + quote(f'"{name}" when:3d')
        + "&hl=ko&gl=KR&ceid=KR:ko"
    )
    try:
        import feedparser

        resp = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)
        for entry in feed.entries:
            title = (entry.get("title") or "").strip()
            link = (entry.get("link") or "").strip()
            if title and link:
                return title, link
    except Exception as e:  # noqa: BLE001
        logger.warning("[아침 한 장] %s 뉴스 받기 실패: %s", name, e)
    return None


# ---------------------------------------------------------------- 형식

def _pct(v: Optional[float]) -> str:
    return NA if v is None else f"{v:+.1f}%"


def _won(v: Optional[float]) -> str:
    return NA if v is None else f"{v:,.0f}원"


def _mark(v: Optional[bool]) -> str:
    return "?" if v is None else ("✓" if v else "✗")


def _md_escape(text: str) -> str:
    return re.sub(r"([\[\]\*_`~|])", r"\\\1", text)


def _load_peers() -> Dict[str, Tuple[str, str, str]]:
    peers = dict(DEFAULT_PEERS)
    raw = os.getenv("MORNING_CARD_PEERS", "").strip()
    if raw:
        try:
            for code, val in json.loads(raw).items():
                if isinstance(val, (list, tuple)) and len(val) == 3:
                    peers[code.upper()] = tuple(str(x) for x in val)  # type: ignore[assignment]
        except (ValueError, AttributeError) as e:
            logger.warning("[아침 한 장] MORNING_CARD_PEERS 형식 오류, 기본 짝꿍 사용: %s", e)
    return peers


def _conclusion(result: Any) -> str:
    """AI 분석의 결론 한 줄. 숫자가 섞인 문장은 쓰지 않는다(실제 받은 값인지 보장할 수 없으므로)."""
    advice = (getattr(result, "operation_advice", "") or "").strip()
    dashboard = getattr(result, "dashboard", None) or {}
    core = dashboard.get("core_conclusion", {}) if isinstance(dashboard, dict) else {}
    sentence = (core.get("one_sentence") or getattr(result, "analysis_summary", "") or "").strip()
    sentence = sentence.splitlines()[0] if sentence else ""
    if sentence and not re.search(r"\d", sentence):
        if len(sentence) > 45:
            sentence = sentence[:44].rstrip() + "…"
        return f"{advice} · {sentence}" if advice else sentence
    trend = (getattr(result, "trend_prediction", "") or "").strip()
    parts = [p for p in (advice, f"{trend} 전망" if trend else "") if p]
    return " · ".join(parts) if parts else NA


# ---------------------------------------------------------------- 조립

def build_morning_card(results: List[Any]) -> str:
    lines: List[str] = []

    # 1. 오늘 자세
    posture = []
    for label, ticker in POSTURE_INDICES:
        df = _history(ticker)
        if df is None:
            posture.append(f"{label} {NA}")
            continue
        posture.append(f"{label} 단기{_mark(_above_ma(df, 35))} 스윙{_mark(_above_ma(df, 120))}")
    lines.append("**🧭 오늘 자세** " + " · ".join(posture))

    # 2. 지난밤 미국
    us_parts, us_dates = [], set()
    for label, ticker in US_INDICES:
        chg, day = _last_change_pct(_history(ticker, "1mo"))
        if day:
            us_dates.add(day)
        us_parts.append(f"{label} {_pct(chg)}")
    date_note = f" ({', '.join(sorted(us_dates))})" if us_dates else ""
    lines.append(f"**🌙 지난밤 미국{date_note}** " + " · ".join(us_parts))

    # 3. 내 종목
    peers = _load_peers()
    kr_days = set()
    for r in results:
        if not getattr(r, "success", True):
            continue
        code = (getattr(r, "code", "") or "").upper()
        name = KOREAN_NAMES.get(code) or getattr(r, "name", "") or code
        df = _history(code, "3mo")
        ma20 = hi20 = None
        if df is not None and len(df) >= 20:
            ma20 = float(df["Close"].tail(20).mean())
            hi20 = float(df["High"].tail(20).max())
            kr_days.add(df.index[-1].strftime("%m/%d"))

        lines.append("")
        lines.append(f"**{name}** — {_conclusion(r)}")
        lines.append(f"볼 가격: 20일 평균 {_won(ma20)} · 20일 최고 {_won(hi20)}")

        peer = peers.get(code)
        if peer:
            p_ticker, p_name, p_reason = peer
            p_chg, p_day = _last_change_pct(_history(p_ticker, "1mo"))
            day_txt = f" {p_day}" if p_day else ""
            lines.append(f"짝꿍: {p_name}{day_txt} {_pct(p_chg)} ({p_reason})")
        else:
            lines.append(f"짝꿍: {NA} (정해 둔 짝꿍 없음)")

        news = _google_news_top(name)
        if news:
            title, link = news
            if len(title) > 50:
                title = title[:49].rstrip() + "…"
            # <링크> 로 감싸 미리보기 카드를 막아 한 화면에 들어오게 한다
            lines.append(f"📰 [{_md_escape(title)}](<{link}>)")
        else:
            lines.append(f"📰 뉴스 {NA}")

    # 4. 규칙
    base = f"한국 {', '.join(sorted(kr_days))} 종가 기준 · " if kr_days else ""
    lines.append("")
    lines.append(
        f"-# 규칙: 지수 종가가 35일 평균 위면 단기✓, 120일 평균 위면 스윙✓, 아래면 ✗ · "
        f"{base}공부용 참고, 투자 판단은 본인 몫"
    )
    return "\n".join(lines)


def save_card(card: str, reports_dir: str = "reports") -> str:
    os.makedirs(reports_dir, exist_ok=True)
    path = os.path.join(reports_dir, f"discord_card_{datetime.now():%Y%m%d}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(card + "\n")
    return os.path.abspath(path)


def order_results(results: List[Any], order: Optional[List[str]]) -> List[Any]:
    """분석이 끝난 순서가 아니라 요청한 종목 순서(--stocks 또는 STOCK_LIST)대로 정렬한다.
    목록에 없는 종목은 원래 순서를 지켜 맨 뒤에 둔다."""
    rank = {str(c).strip().upper(): i for i, c in enumerate(order or [])}
    indexed = list(enumerate(results))
    indexed.sort(key=lambda p: (rank.get((getattr(p[1], "code", "") or "").upper(), len(rank)), p[0]))
    return [r for _, r in indexed]


def send_morning_card(results: List[Any], config: Any, order: Optional[List[str]] = None) -> bool:
    """아침 한 장을 만들어 저장하고 디스코드로 보낸 뒤 도착까지 확인한다."""
    from src.notification_sender.discord_sender import DiscordSender

    if not order:
        order = list(getattr(config, "stock_list", None) or [])
    card = build_morning_card(order_results(results, order))
    path = save_card(card)
    logger.info("[아침 한 장] 디스코드 메시지 저장: %s (%d자)", path, len(card))
    return DiscordSender(config).send_single_and_verify(card)
