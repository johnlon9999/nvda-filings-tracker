#!/usr/bin/env python3
"""
parse_278t.py — 把 OGE Form 278-T 的純文字（pdftotext -layout 輸出）解析成結構化交易列。

只用 Python 標準庫，不需要 pip install。
輸入：一個或多個 .txt
輸出：JSON（stdout 或 --out）

實測注意：OGE 的 PDF 經 pdftotext 後，金額常出現「$1 001 - $15 000」、
「$500,001 • $1 000 000」這種千分位被拆開、分隔符變成項目符號的狀況，
所以金額一律用「抓所有 $ 開頭的數字串、去掉非數字」的方式處理。
"""

import argparse
import json
import re
import sys
from datetime import datetime, timezone

TYPE_RE = re.compile(r"\b(purchase|sale|exchange)\b", re.I)
# OGE 的 PDF 有字型嵌入問題，部分頁的 "purchase" 會被抽成 "IPUrchaSO" 這類亂碼，
# 所以先用精確匹配，失敗再靠字根猜。
TYPE_FUZZY = (
    (re.compile(r"purch|urchas|purc", re.I), "purchase"),
    (re.compile(r"\bsal|\bsel[ae]|sal[eo]\b", re.I), "sale"),
    (re.compile(r"exchan|xchang", re.I), "exchange"),
)
DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
SEQ_RE = re.compile(r"^[\s|]*(\d{1,6})\b")
AMOUNT_TOKEN_RE = re.compile(r"\$\s*([0-9][0-9, \u00a0]{0,14})")

# OGE 278-T 最高級距是 Over $50,000,000
MAX_TIER = 50_000_000

# 只保留我們關心的標的；要擴充直接加 key
TARGETS = {
    "nvidia": "NVDA",
    "nvidia corp": "NVDA",
    "nvidia corporation": "NVDA",
}

SKIP_MARKERS = (
    "description",
    "notification received",
    "public form",
)


def match_target(line: str):
    low = line.lower()
    for key, ticker in TARGETS.items():
        if key in low:
            return ticker
    return None


def parse_amount(text: str):
    """回傳 (low, high)。單一金額（Over $X）回傳 (X, None)；抓不到回 (None, None)。"""
    vals = []
    for m in AMOUNT_TOKEN_RE.finditer(text):
        digits = re.sub(r"\D", "", m.group(1))
        if not digits:
            continue
        v = int(digits)
        # 表格欄位擠在一起時（例如 "1,000,000" 後面接著序號 474）會串成 10 位數，
        # OGE 級距上限只到 50,000,000，超過就逐段砍掉尾端三位數。
        while v > MAX_TIER and len(str(v)) > 8:
            v //= 1000
        if v > 0:
            vals.append(v)
    if not vals:
        return None, None
    if len(vals) == 1:
        return vals[0], None
    low, high = vals[0], vals[1]
    if high < low:
        low, high = high, low
    return low, high


def detect_type(line: str, dm=None):
    tm = TYPE_RE.search(line)
    if tm:
        return tm.group(1).lower()
    # 只在日期前的 40 字元內找字根，避免描述文字（如 SALESFORCE）誤判
    window = line[max(0, dm.start() - 40) : dm.start()] if dm else line
    for pattern, name in TYPE_FUZZY:
        if pattern.search(window):
            return name
    return None


def _try_row(line: str, source: str):
    ticker = match_target(line)
    if not ticker:
        return None, "非目標標的"
    dm = DATE_RE.search(line)
    ttype = detect_type(line, dm)
    if not ttype or not dm:
        return None, "缺 type 或 date"
    month, day, year = (int(dm.group(i)) for i in (1, 2, 3))
    low_amt, high_amt = parse_amount(line)
    seq = SEQ_RE.match(line)
    return (
        {
            "ticker": ticker,
            "date": f"{year:04d}-{month:02d}-{day:02d}",
            "type": ttype,
            "seq": int(seq.group(1)) if seq else None,
            "amount_low": low_amt,
            "amount_high": high_amt,
            "source": source,
            "raw": line.strip()[:220],
        },
        "ok",
    )


def parse_text(text: str, source: str, diag=None):
    """diag：可選 list，會收集「像 NVDA 但沒解析成功」的行，方便修正 regex。"""
    rows = []
    lines = text.splitlines()

    def log(reason, line):
        if diag is not None and len(diag) < 40:
            diag.append({"source": source, "reason": reason, "line": line.strip()[:300]})

    for i, raw in enumerate(lines):
        line = raw.strip()
        if not line or len(line) < 10:
            continue
        low = line.lower()
        if any(marker in low for marker in SKIP_MARKERS):
            continue
        if "nvidia" not in low:
            continue

        row, why = _try_row(line, source)
        if row:
            rows.append(row)
            continue

        # 欄位被折行：把下一行接起來再試一次
        if i + 1 < len(lines):
            joined = line + " " + lines[i + 1].strip()
            row2, _ = _try_row(joined, source)
            if row2:
                rows.append(row2)
                continue

        log(why, line)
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
    ap.add_argument("--diag", action="store_true", help="把未解析成功的 NVDA 行印到 stderr")
    args = ap.parse_args()

    all_rows = []
    diag = []
    for path in args.files:
        try:
            with open(path, encoding="utf-8", errors="ignore") as fh:
                text = fh.read()
        except OSError as exc:
            print(f"[warn] 讀不到 {path}: {exc}", file=sys.stderr)
            continue
        all_rows.extend(parse_text(text, source=path, diag=diag))

    rows = dedupe(all_rows)
    payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "transaction_count": len(rows),
        "transactions": rows,
        "monthly": monthly(rows),
    }
    if diag:
        payload["unparsed_hints"] = diag
        if args.diag:
            for d in diag:
                print(f"[hint] {d['reason']}: {d['line']}", file=sys.stderr)

    blob = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(blob)
        print(f"[ok] {len(rows)} 筆 → {args.out}", file=sys.stderr)
    else:
        print(blob)


if __name__ == "__main__":
    main()