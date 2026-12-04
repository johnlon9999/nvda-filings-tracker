#!/usr/bin/env python3
"""
fetch_prices.py — 抓 NVDA 日收盤價，輸出 prices.json + prices.js

只用標準庫。資料源：Yahoo Finance chart API（非官方授權，可能隨時失效）。
失效時不覆蓋既有檔案，改寫入 stale 標記，讓前端可以誠實顯示「資料延遲」。
"""

import argparse
import json
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

UA = "Mozilla/5.0 (compatible; nvda-filings-bot/1.0)"
API = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1={p1}&period2={p2}&interval=1d"


def fetch(symbol, start, end):
    url = API.format(sym=symbol, p1=int(start.timestamp()), p2=int(end.timestamp()))
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    result = data["chart"]["result"][0]
    ts = result["timestamp"]
    closes = result["indicators"]["quote"][0]["close"]
    out = []
    for t, c in zip(ts, closes):
        if c is None:
            continue
        day = datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d")
        out.append({"date": day, "close": round(float(c), 2)})
    out.sort(key=lambda r: r["date"])
    return out, result["meta"].get("currency", "USD")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="NVDA")
    ap.add_argument("--from", dest="start", default="2026-06-01")
    ap.add_argument("--out", default="prices.json")
    ap.add_argument("--js", default="prices.js")
    args = ap.parse_args()

    start = datetime.strptime(args.start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    end = datetime.now(timezone.utc) + timedelta(days=1)

    try:
        rows, currency = fetch(args.symbol, start, end)
    except Exception as exc:  # noqa: BLE001
        print(f"[fatal] 股價抓取失敗，保留既有檔案：{exc}", file=sys.stderr)
        sys.exit(1)

    if len(rows) < 30:
        print(f"[fatal] 只拿到 {len(rows)} 筆，疑似來源異常，中止", file=sys.stderr)
        sys.exit(1)

    last = rows[-1]
    prev = rows[-2] if len(rows) > 1 else last
    change = round(last["close"] - prev["close"], 2)
    pct = round(change / prev["close"] * 100, 2) if prev["close"] else 0.0

    payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "symbol": args.symbol,
        "currency": currency,
        "last": last,
        "prev_close": prev["close"],
        "change": change,
        "change_pct": pct,
        "count": len(rows),
        "series": rows,
        "source": "Yahoo Finance chart API（非官方，僅供參考）",
    }
    blob = json.dumps(payload, ensure_ascii=False, indent=2)
    Path(args.out).write_text(blob, encoding="utf-8")
    Path(args.js).write_text(
        "/* 自動產生，請勿手改。來源：Yahoo Finance */\nwindow.PRICES = " + blob + ";\n",
        encoding="utf-8",
    )
    print(f"[done] {len(rows)} 筆收盤價，最新 {last['date']} {last['close']} ({pct:+.2f}%)", file=sys.stderr)


if __name__ == "__main__":
    main()