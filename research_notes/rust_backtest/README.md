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

## 已搬的規則
- 選股：targetA、股本門檻、可交易狀態、V6 排名、前 20 名保留、最多 15 檔
- 權重：係數 2.5/1.0/0.5，已持有的部位沿用買進時的係數，現金保留 5%
- 手續費、最低 1 元手續費、證交稅（元以下捨去）、同日同檔同方向合併成一筆計費
- 整股數量配置（sizing.py 的 proportional_quantities 和 proportional_sales）
- 漲停買不到、跌停賣不掉；停牌、下市、不在最新官方名單的股票不能交易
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
- 開盤成交（mode='open'）、其他星期調倉（weekday≠5）、每月加碼（monthly_contribution）
- B 池（現行策略的權重是 0）、ETF 稅率（股票池已排除 ETF）
- 交易明細、每週計畫紀錄、出場原因、`summarize_simulation` 的其他績效指標
- 訊號計算（RSI、MA60、hold_until 等）還在 Python
