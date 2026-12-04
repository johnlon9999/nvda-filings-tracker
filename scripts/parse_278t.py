#!/usr/bin/env python3
"""
parse_278t.py — 把 OGE Form 278-T 的純文字（pdftotext -layout 輸出）解析成結構化交易列。

只用 Python 標準庫，不需要 pip install。
輸入：一個或多個 .txt
輸出：JSON（stdout 或 --out）
"""

import argparse
import json
import re
import sys
from datetime import datetime, timezone

TYPE_RE = re.compile(r"\b(purchase|sale|exchange)\b", re.I)
DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
SEQ_RE = re.compile(r"^[\s|]*(\d{1,6})\b")
AMOUNT_RE = re.compile(r"\$\s*([\d,]+)\s*-\s*\$\s*([\d,]+)|over\s*\$\s*([\d,]+)", re.I)

# 只保留我們關心的標的；要擴充直接加 key
TARGETS = {
    "nvidia": "NVDA",
    "nvidia corp": "NVDA",
    "nvidia corporation": "NVDA",
}

SKIP_MARKERS = (
    "description",
    "notification received",
    "page ",
    "public form",
)


def match_target(line: str):
    low = line.lower()
    for key, ticker in TARGETS.items():
        if key in low:
            return ticker
    return None


def parse_amount(text: str):
    """回傳 (low, high)；high 為 None 代表無上限（Over $X）。"""
    m = AMOUNT_RE.search(text)
    if not m:
        return None, None
    if m.group(1):
        return int(m.group(1).replace(",", "")), int(m.group(2).replace(",", ""))
    return int(m.group(3).replace(",", "")), None


def parse_text(text: str, source: str):
    rows = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or len(line) < 10:
            continue
        low = line.lower()
        if any(marker in low for marker in SKIP_MARKERS):
            continue

        ticker = match_target(line)
        if not ticker:
            continue

        tm = TYPE_RE.search(line)
        dm = DATE_RE.search(line)
        if not tm or not dm:
            continue

        month, day, year = (int(dm.group(i)) for i in (1, 2, 3))
        low_amt, high_amt = parse_amount(line)
        seq = SEQ_RE.match(line)

        rows.append(
            {
                "ticker": ticker,
                "date": f"{year:04d}-{month:02d}-{day:02d}",
                "type": tm.group(1).lower(),
                "seq": int(seq.group(1)) if seq else None,
                "amount_low": low_amt,
                "amount_high": high_amt,
                "source": source,
                "raw": line[:220],
            }
        )
    return rows


def dedupe(rows):
    seen = set()
    out = []
    for r in rows:
        key = (r["ticker"], r["date"], r["type"], r["seq"], r["amount_low"], r["amount_high"])
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    out.sort(key=lambda r: (r["date"], r["seq"] or 0))
    return out


def monthly(rows):
    buckets = {}
    for r in rows:
        m = r["date"][:7]
        b = buckets.setdefault(
            m,
            {
                "month": m,
                "buys": 0,
                "sells": 0,
                "buy_low": 0,
                "buy_high": 0,
                "sell_low": 0,
                "sell_high": 0,
                "unparsed": 0,
            },
        )
        lo = r["amount_low"] or 0
        hi = r["amount_high"] if r["amount_high"] is not None else lo
        if r["amount_low"] is None:
            b["unparsed"] += 1
        if r["type"] == "sale":
            b["sells"] += 1
            b["sell_low"] += lo
            b["sell_high"] += hi
        else:
            b["buys"] += 1
            b["buy_low"] += lo
            b["buy_high"] += hi
    return [buckets[k] for k in sorted(buckets)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+", help="pdftotext 輸出的 .txt")
    ap.add_argument("--out", help="輸出 JSON 路徑；省略則印到 stdout")
    args = ap.parse_args()

    all_rows = []
    for path in args.files:
        try:
            text = open(path, encoding="utf-8", errors="ignore").read()
        except OSError as exc:
            print(f"[warn] 讀不到 {path}: {exc}", file=sys.stderr)
            continue
        all_rows.extend(parse_text(text, source=path))

    rows = dedupe(all_rows)
    payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "transaction_count": len(rows),
        "transactions": rows,
        "monthly": monthly(rows),
    }

    blob = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(blob)
        print(f"[ok] {len(rows)} 筆 → {args.out}", file=sys.stderr)
    else:
        print(blob)


if __name__ == "__main__":
    main()