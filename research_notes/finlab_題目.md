# FinLab 題目清單（雲端 00、15 分班找題，本機測；2026-12-27 使用者決定）

- 雲端沒有 FinLab 登入，所以只負責讀公開網頁、想題目、查重複；**不在雲端計算**。本機用免費資料（到 2023-12-29）照大樣本尺測，結果寫進 `auto_research_log.md`，並更新下面的狀態。
- 只寫自己的話，不貼文章原文、不放 FinLab 原始資料、不寫個人資料。
- 每題一段，格式：

```
### F編號 名稱（00 或 15 分班，日期 時間）　狀態：待測
- 道理：誰在付錢給我們，為什麼台股強勢股上會有用（一兩句）
- 資料表：FinLab 表名:欄位（要是免費表）；最早年份；哪天才看得到
- 定義：可以直接照著寫程式的公式；值越大越好還是越差
- 查重複：在 auto_research_log.md 用哪些字查過、最接近的舊題是哪一題、差在哪
- 來源：網址
```

- 大樣本尺（N166）：每週約百檔強勢股，前 30% 減後 30%，2009～2018 要 t ≥3、2019 年後同方向 t ≥2，扣掉營收加速、波動、漲幅、市值後仍在，最後才進正式引擎。資料 2013 年以後才開始的，題目要註明，過了也只進影子紀錄。
- 已經結案、不要再提：價量技術指標、賣在高點、多因子合成／機器學習、財務比率與成長率（N167、N178）、同業傳導、營收加速的變體、大戶級距、分點、董監持股增減、投信外資融資買賣超、當沖比重、庫藏股、可轉債、處置股、新聞、放空與期權。

## 免費資料表（個股層級、還值得想的）

financial_statement（財報科目 160 欄）、quality_factor_z_score、operating／inventory／應收等科目的變化、internal_equity_pledge（董監設質）、insider_shareholding_transfer_declaration、oversea_investment、important_subsidiary、dividend_announcement、board_dividend_announcement、company_main_business、investors_conference、shareholders_meeting、information_violation_cases、lawsuit_info、foreign_investors_shareholding、security_lending、sellable_lending_quota、block_trade、rotc_price、rotc_monthly_revenue、capital_reduction、par_value_change、trading_halt、limit_up_down_count。

## 題目

### F1 董監解除設質 PLGD−（00 分班，2026-12-27 01:15）　狀態：待測
- 道理：董監把持股拿去質押借錢時，怕股價跌觸發追繳，會變得保守、少冒險，股價也多一層斷頭賣壓的天花板（Dou、Masulis、Zein 用台灣資料發現設質傷股東價值、壓低公司冒險）。反過來，董監在股價走強時主動解除設質，等於拿掉這個天花板，也說明大股東自己願意把股票留著、不急著套現。付錢給我們的是還把「高設質強勢股」當一般強勢股買、沒算進斷頭壓力的人。重點在抓「天花板被拿掉、還能漲很多」的股票，不是挑穩定股。
- 資料表：internal_equity_pledge（董監設質股數、董監持股股數；實際欄名以 data.get 回傳為準）；本機盤點記錄 MOPS 董監設質 2005-01 起有月資料，FinLab 表最早年份待本機確認；每月申報，次月 15 日後才看得到，取 15 日後第一個交易日生效再 shift(1)。
- 定義：設質比率 P＝董監設質股數 ÷ 董監持股股數（持股為 0 記空值）；PLGD＝P（最新月）− P（3 個月前）。值越小（解質越多）越好；P 從 0 到 0 記 0。另請本機同時看「近 3 月解質且目前 P≥10%」的子集合，確認效果來自拿掉天花板，而不是本來就沒設質的公司。鄰近值 1、6 個月。
- 查重複：在 auto_research_log.md 查「設質」「質押」「pledge」「董監持股」「大股東」：只有資料盤點（5880、8281、13480 行），都因本機抓不到歷史設質而沒測；最接近的是已結案的「董監持股增減」，那看的是持股數量，這題看的是持股有沒有被押出去，股數不變也會變動。
- 來源：https://www.ecgi.global/sites/default/files/working_papers/documents/finaldoumasuliszein.pdf （Dou、Masulis、Zein，台灣 2003～2013 設質資料）
