# Rust 回測原型（run_reference 週五收盤調倉）

目的：確認 Rust 重寫的模擬迴圈和 Python `v5_engine.simulation.run_reference(weekday=5, mode='close')` 結果一致，而且跑得更快。

## 分工
- Python（`export_data.py`）：`load_market` 載入資料、算好訊號（targetA、cap_ok、V6 排名分數），把每日矩陣和事件表匯出成二進位或文字檔，然後跑一次 Python `run_reference`，把淨值和計時存下來當對照。
- Rust（`src/main.rs`，沒有外部套件）：重寫每日公司行動帳務、每週調倉（`execute_week`）和每日淨值。

## 用法
```bash
python research_notes/rust_backtest/export_data.py <資料夾>            # 約 45 秒；用 output/security_status.json，不連網
export PATH="$HOME/.cargo/bin:$PATH"
export CARGO_TARGET_DIR=<repo 外的路徑>                  # 編譯產物不要放進 repo
cargo build --release --manifest-path research_notes/rust_backtest/Cargo.toml
$CARGO_TARGET_DIR/release/rust_backtest.exe <資料夾> 20  # 20 = 重複計時次數
```
輸出 `<資料夾>/rust_nav.csv`，並和 `python_nav.csv` 逐日比對。

## 參數掃描（研究用）
```bash
$CARGO_TARGET_DIR/release/rust_backtest.exe <資料夾> sweep <參數表.csv> [執行緒數=4] [輸出.csv]
```
參數表第一行固定為下面這行（可再加 `,slip,shuffle_seed` 兩欄：slip＝雙邊額外成本率，shuffle_seed≠0 時用每檔固定隨機分數取代排名，做安慰劑）：
```
name,max_hold,retention,tier1,tier2,c1,c2,c3,buffer,exp_min,exp_max,exp_aim
V6,15,20,5,10,2.5,1.0,0.5,0.05,0.90,0.95,0.925
```
- 欄位依序是：持股上限、保留名次、係數分級名次（前 tier1 名用 c1，前 tier2 名用 c2，其餘用 c3）、三個係數、現金保留、倉位帶下限／上限／目標。
- 另輸出 `<輸出>.nav.f64`（每組每日淨值，小端 f64，列＝參數組）與 `<輸出>.dates.txt`，供 CSCV／DSR／前進式分析（見 validate_v6.py）。
- 輸出每組的期末、CAGR、MDD、兩段年化（2015～2020／2021～）、分年報酬；模擬失敗的組別寫在 error 欄。
- 實測 4 執行緒 51 組約 0.26 秒。V6 那一列和單次模式逐位元相同。
- 只能掃上面這些參數；訊號類參數（RSI、MA、衰減等）要先在 export_data.py 重新匯出。
- 掃描結果只是候選，仍要做打亂代號安慰劑、兩段與分年檢查，並確認參數附近一整片都好（參數高原），不能只挑最好的一點。

## V7（SRc＋衰減 S45）
- 名稱規則：2027-02-02 以前選定的最佳參數固定叫「V7 年化」。目前是 **V7 64**（2015～2026-10-02 週五 run_reference 年化 64.25%；V6.0.24 修正漲跌停前稱 V7 67）。
- export_data.py 另外匯出 v7_streak／v7_rma／v7_age.f64 和 Python 對照 python_v7_nav.csv。`rust_backtest <資料夾> v7check` 會逐日比對，目前 2909/2909 天逐位元相同。
- 參數表可用 22 欄格式（加 v7,sr_top,sr_bot,sr_hi,sr_lo,age_s,age_m,sr_shuffle_seed）；sr_shuffle_seed≠0 時把 STREAK／RMA 打亂代號，做安慰劑。
- 五項驗證腳本：validate_v7.py。
- 調倉星期：環境變數 `RB_WEEKDAY=1～5`（export_data.py 會匯出各星期的調倉日和 Python 對照），V6／V7 五個星期都已逐位元驗證。

## 已搬的規則
- 選股：targetA、股本門檻、可交易狀態、V6 排名、前 20 名保留、最多 15 檔
- 權重：係數 2.5/1.0/0.5，已持有的部位沿用買進時的係數，現金保留 5%
- 手續費、最低 1 元手續費、證交稅（元以下捨去）、同日同檔同方向合併成一筆計費
- 整股數量配置（sizing.py 的 proportional_quantities 和 proportional_sales）
- 漲停買不到、跌停賣不掉（真實漲跌停價，與 v5_engine/price_limits.py 相同）；停牌、下市、不在最新官方名單的股票不能交易
- 掉出名單就出清；超配減碼；整籃買單先保留手續費，不夠時按比例賣超配部位籌資
- 倉位 90～95% 帶狀補足（目標 92.5%）；超過上限時從超配最多的部位開始減碼
- 下市估值：收盤價往前補值，下市區間估值歸零
- 應收款：除息日認列，發放日入帳；2026-10-16 之後沒有發放日的，45 天後推定入帳
- 配股鎖定到登記的交付日才解鎖；減資、分割、畸零股折算現金應收
- 未對帳的公司行動如果碰到持股就報錯停止
- 浮點加總照 CPython 3.12 `sum()` 的 Neumaier 補償加總，整除照 Python `//` 的語意

## 沒有搬的
- `run()` 的 GuardedExecution（網頁和 TG 實際用的護欄成交），只搬了 `run_reference`
- 實盤路徑：`live_day`、`signal_day`、`prepare_live_actions`、seed 續跑、`closure_moves`
- 開盤成交（mode='open'）、每月加碼（monthly_contribution）
- B 池（現行策略的權重是 0）、ETF 稅率（股票池已排除 ETF）
- 交易明細、每週計畫紀錄、出場原因、`summarize_simulation` 的其他績效指標
- 訊號計算（RSI、MA60、hold_until 等）還在 Python
