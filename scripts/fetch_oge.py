#!/usr/bin/env python3
"""
fetch_oge.py — 抓 OGE 278-T PDF → pdftotext → 解析 NVDA → 輸出 filings.json / filings.js

只用 Python 標準庫；唯一外部依賴是 poppler-utils 的 pdftotext 命令。
GitHub Actions 上：sudo apt-get install -y poppler-utils

用法：
  python scripts/fetch_oge.py --sources data/sources.txt --out site/filings.json --js site/filings.js
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from parse_278t import dedupe, monthly, parse_text  # noqa: E402

UA = "Mozilla/5.0 (compatible; nvda-filings-bot/1.0)"

# 失敗即中止，不要讓壞資料流到網站
EXIT_EMPTY = 2
EXIT_SHRINK = 3
EXIT_NO_PDFTOTEXT = 4


def read_sources(path):
    urls = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            urls.append(line)
    return urls


def download(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as resp:
        dest.write_bytes(resp.read())


def pdf_to_text(pdf_path):
    txt_path = pdf_path.with_suffix(".txt")
    subprocess.run(
        ["pdftotext", "-layout", "-enc", "UTF-8", str(pdf_path), str(txt_path)],
        check=True,
        capture_output=True,
    )
    return txt_path.read_text(encoding="utf-8", errors="ignore")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", default="data/sources.txt")
    ap.add_argument("--out", default="filings.json")
    ap.add_argument("--js", default="filings.js")
    ap.add_argument("--allow-shrink", action="store_true", help="允許筆數比上次少（僅在確認下架時使用）")
    ap.add_argument("--no-merge", action="store_true", help="不與既有 filings.json 合併（預設會保留人工核對過的舊筆）")
    ap.add_argument("--dump-nvidia", action="store_true", help="把含 nvidia 的原始行印到 log，方便修正 regex")
    args = ap.parse_args()

    if not shutil.which("pdftotext"):
        print("[fatal] 找不到 pdftotext，請先安裝 poppler-utils", file=sys.stderr)
        sys.exit(EXIT_NO_PDFTOTEXT)

    urls = read_sources(args.sources)
    if not urls:
        print(f"[fatal] {args.sources} 沒有任何 URL", file=sys.stderr)
        sys.exit(EXIT_EMPTY)

    rows = []
    fetched = []
    hints = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, url in enumerate(urls, 1):
            pdf = Path(tmp) / f"f{i}.pdf"
            try:
                download(url, pdf)
                text = pdf_to_text(pdf)
            except Exception as exc:  # noqa: BLE001
                print(f"[warn] 跳過 {url}：{exc}", file=sys.stderr)
                continue
            diag = []
            print(f"[info] {url.rsplit('/', 1)[-1]} 文字量 {len(text):,} 字元", file=sys.stderr)
            if len(text) < 500:
                print("[warn] 文字量過低，可能是掃描影像 PDF（無文字層），需人工或 OCR", file=sys.stderr)
            got = parse_text(text, source=url.rsplit("/", 1)[-1], diag=diag)
            print(f"[ok] {url.rsplit('/', 1)[-1]} → {len(got)} 筆 NVDA", file=sys.stderr)
            for d in diag[:20]:
                print(f"[hint] {d['reason']}: {d['line']}", file=sys.stderr)
            hints.extend(diag)
            if args.dump_nvidia:
                hits = [ln.strip()[:200] for ln in text.splitlines() if "nvidia" in ln.lower()]
                print(f"[dump] {len(hits)} 行含 nvidia", file=sys.stderr)
                for ln in hits[:40]:
                    print(f"  | {ln}", file=sys.stderr)
            fetched.append(url)
            rows.extend(got)

    rows = dedupe(rows)

    # 與既有資料合併：掃描檔月份無法自動解析時，先前人工核對過的筆不應消失
    prev_rows = []
    _pre = Path(args.out)
    if _pre.exists() and not args.no_merge:
        try:
            prev_rows = json.loads(_pre.read_text(encoding="utf-8")).get("transactions", [])
        except Exception:  # noqa: BLE001
            prev_rows = []

    if prev_rows:
        def _key(r):
            return (r.get("date"), r.get("type"), r.get("amount_low"), r.get("amount_high"))

        have = {_key(r) for r in rows}
        carried = []
        for r in prev_rows:
            if _key(r) not in have:
                r.setdefault("origin", "manual")
                carried.append(r)
        if carried:
            print(f"[merge] 保留 {len(carried)} 筆既有（非本次抓取）資料", file=sys.stderr)
            rows = dedupe(rows + carried)

    if not rows:
        print("[fatal] 解析結果為 0 筆，中止（不覆蓋既有資料）", file=sys.stderr)
        sys.exit(EXIT_EMPTY)

    out_path = Path(args.out)
    if out_path.exists() and not args.allow_shrink:
        try:
            prev = json.loads(out_path.read_text(encoding="utf-8"))
            prev_n = prev.get("transaction_count", 0)
            if len(rows) < prev_n:
                print(
                    f"[fatal] 筆數由 {prev_n} 降到 {len(rows)}，疑似解析失敗，中止。確認要下架請加 --allow-shrink",
                    file=sys.stderr,
                )
                sys.exit(EXIT_SHRINK)
        except json.JSONDecodeError:
            print("[warn] 既有 JSON 無法解析，直接覆蓋", file=sys.stderr)

    payload = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "transaction_count": len(rows),
        "sources": fetched,
        "transactions": rows,
        "monthly": monthly(rows),
    }
    if hints:
        payload["unparsed_hints"] = hints[:40]
    blob = json.dumps(payload, ensure_ascii=False, indent=2)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(blob, encoding="utf-8")

    js_path = Path(args.js)
    js_path.parent.mkdir(parents=True, exist_ok=True)
    js_path.write_text(
        "/* 自動產生，請勿手改。來源：OGE 278-T */\nwindow.FILINGS = " + blob + ";\n",
        encoding="utf-8",
    )

    print(f"[done] {len(rows)} 筆 → {out_path} / {js_path}", file=sys.stderr)


if __name__ == "__main__":
    main()