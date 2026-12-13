# -*- coding: utf-8 -*-
"""
Vercel에 올릴 정적 화면(site/)의 데이터 파일을 만든다.

- reports/discord_card_*.md 중 가장 최근 것 → site/data/card.json
- rs_backtest/results/summary_*.json 중 가장 최근 것 → site/data/backtest.json
- rs_backtest/results/book_compare_*.json 중 가장 최근 것 → site/data/book_compare.json

Vercel 에서는 Python 이 돌지 않으므로, 브리핑이나 백테스트를 다시 돌린 뒤
이 스크립트를 실행하고 site/ 폴더를 commit·push 하면 화면이 갱신된다.
비밀값(.env)은 읽지 않는다.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "site" / "data"

SECRET_PATTERNS = [
    re.compile(r"discord(app)?\.com/api/webhooks/", re.I),
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"tvly-[0-9A-Za-z]{10,}"),
    re.compile(r"sk-[0-9A-Za-z]{20,}"),
]


def latest(folder: Path, pattern: str) -> Path:
    files = sorted(folder.glob(pattern))
    if not files:
        sys.exit(f"{folder} 에서 {pattern} 파일을 찾지 못했어요. 먼저 실행해 주세요.")
    return files[-1]


def check_no_secret(text: str, label: str) -> None:
    for pat in SECRET_PATTERNS:
        if pat.search(text):
            sys.exit(f"{label} 에 비밀값처럼 보이는 내용이 있어 내보내기를 멈췄어요.")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)

    card_path = latest(ROOT / "reports", "discord_card_*.md")
    card_md = card_path.read_text(encoding="utf-8").strip()
    check_no_secret(card_md, card_path.name)
    date = re.search(r"(\d{8})", card_path.name).group(1)
    card = {"date": f"{date[:4]}-{date[4:6]}-{date[6:]}", "markdown": card_md}
    (OUT / "card.json").write_text(json.dumps(card, ensure_ascii=False, indent=1), encoding="utf-8")

    bt_path = latest(ROOT / "rs_backtest" / "results", "summary_*.json")
    bt_text = bt_path.read_text(encoding="utf-8")
    check_no_secret(bt_text, bt_path.name)
    (OUT / "backtest.json").write_text(bt_text, encoding="utf-8")

    bc_path = latest(ROOT / "rs_backtest" / "results", "book_compare_*.json")
    bc_text = bc_path.read_text(encoding="utf-8")
    check_no_secret(bc_text, bc_path.name)
    (OUT / "book_compare.json").write_text(bc_text, encoding="utf-8")

    print(f"종목 카드: {card_path.name} → site/data/card.json")
    print(f"백테스트: {bt_path.name} → site/data/backtest.json")
    print(f"책 전략 비교: {bc_path.name} → site/data/book_compare.json")


if __name__ == "__main__":
    main()
