# NVDA × 川投顧 申報追蹤器

自動抓取 OGE（美國政府倫理辦公室）公開的 OGE Form 278-T，解析其中 NVIDIA 的交易，輸出
`site/filings.json` 與 `site/filings.js`，供單檔儀表板以 `<script src="filings.js">` 讀取。

## 為什麼是 278-T

- 法源：STOCK Act。部會首長級官員單筆交易超過 1,000 美元，須在收到通知後 30 日內、
  最遲交易後 45 日內申報（OGE Form 278-T）。
- 公開時滯：實務上 OGE 收到後才上網，從成交到可查常有 6–8 週落差。
  2026 年 8 月交易 10/8 才公開、9 月交易 11/19 才公開。
- 金額是**級距**不是精確值（$1,001–$15,000、$500,001–$1,000,000…），
  所以任何「單日獲利 1,500 萬」都只能算上限。

## 檔案結構

```
.github/workflows/update.yml   排程：每月 10、25 日 UTC 06:00（台北 14:00）
data/sources.txt               要抓的 278-T PDF 網址清單（人工維護）
scripts/parse_278t.py          純標準庫解析器（文字 → JSON）
scripts/fetch_oge.py           下載 PDF → pdftotext → 解析 → 寫檔
tests/sample_278t.txt          回歸測試用的樣本文字
index.html                     儀表板（Pages 根目錄即網站根目錄）
filings.js                     自動產生的申報資料（由 workflow 提交）
```

## 本機執行

需要 `pdftotext`（poppler-utils）。Windows 可裝 poppler for Windows 或改用 WSL；
本機若被應用程式控制原則封鎖 pip，本方案完全不依賴 pip。

```
python scripts/fetch_oge.py --sources data/sources.txt --out filings.json --js filings.js
```

## 三道防呆

1. **解析 0 筆** → 直接失敗，不覆蓋既有資料。
2. **筆數比上一版少** → 直接失敗，除非加 `--allow-shrink`（避免改版後靜默清空）。
3. **失敗自動開 Issue** → 不會悄悄壞掉，網站維持上一版。

## 排程不會被自動停用的原因

GitHub 對 60 天無 commit 的 repo 會停用排程。這裡每次執行都會更新 `generated_at`
時間戳，因此每兩週固定產生一個 commit，同時也是「最後檢查時間」的可視化心跳。

## 已知限制

- OGE 站台是 Lotus Domino，沒有 API，也沒有穩定的檔案命名規則；`sources.txt`
  必須人工從官方索引補新 PDF。
- 37 頁表單用 `pdftotext -layout` 可能錯行，所以保留「筆數異常即中止」的閘門，
  必要時人工核對。
- 目前 `sources.txt` 只涵蓋 2026 年 7 月那筆（已驗證可解析），8、9 月的 PDF 網址待補。