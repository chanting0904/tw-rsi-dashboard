//! 台股週調倉 run_reference（週五、收盤成交）Rust 原型。
//! 只重寫每日公司行動、週調倉（execute_week）與每日淨值迴圈；訊號由 Python 匯出。
//! 浮點加總刻意模仿 CPython 3.12 sum() 的 Neumaier 補償加總，以求逐位元一致。
use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::Instant;

// ---------- 設定（對應 v5_engine/config.py StrategyConfig 預設值）----------
const BUY_FEE: f64 = 0.000399;
const SELL_FEE: f64 = 0.003399;
const MIN_COMMISSION: f64 = 1.0;
const THRESH: f64 = 1.0;
/// 可掃描的策略參數；預設值等於正式 V6。
#[derive(Clone, Debug)]
struct Params {
    name: String,
    max_hold: usize, retention: usize, tier1: usize, tier2: usize,
    c1: f64, c2: f64, c3: f64,
    buffer: f64, exp_min: f64, exp_max: f64, exp_aim: f64,
    /// 額外交易成本率（雙邊都加，模擬滑價）；0 = 與正式相同
    slip: f64,
    /// 安慰劑：非 0 時用每檔固定的隨機分數取代 V6 排名分數
    shuffle_seed: u64,
    /// V7：SRc（STREAK×RMA3_6 候選內百分位係數，進場鎖定）＋訊號年齡衰減
    v7: bool,
    sr_top: f64, sr_bot: f64, sr_hi: f64, sr_lo: f64, age_s: f64, age_m: f64,
    /// V7 安慰劑：非 0 時 STREAK／RMA 改讀隨機打亂後另一檔的值
    sr_shuffle_seed: u64,
}
impl Params {
    fn v6() -> Self {
        Params { name: "V6".into(), max_hold: 15, retention: 20, tier1: 5, tier2: 10,
                 c1: 2.5, c2: 1.0, c3: 0.5, buffer: 0.05, exp_min: 0.90, exp_max: 0.95, exp_aim: 0.925,
                 slip: 0.0, shuffle_seed: 0, v7: false, sr_top: 0.7, sr_bot: 0.3, sr_hi: 1.5, sr_lo: 0.5,
                 age_s: 45.0, age_m: 0.1, sr_shuffle_seed: 0 }
    }
}
const UNKNOWN_PAYMENT_DAYS: i64 = 45;
const UNKNOWN_PAYMENT_FROM: u32 = 20261016;

// ---------- Python 數值語意 ----------
/// CPython 3.12 sum()：浮點用 Neumaier 補償加總。
fn py_sum<I: IntoIterator<Item = f64>>(it: I) -> f64 {
    let mut f = 0.0f64;
    let mut c = 0.0f64;
    for x in it {
        let t = f + x;
        if f.abs() >= x.abs() { c += (f - t) + x; } else { c += (x - t) + f; }
        f = t;
    }
    if c != 0.0 && c.is_finite() { f += c; }
    f
}

/// CPython float // float。
fn py_floordiv(vx: f64, wx: f64) -> f64 {
    let mut m = vx % wx;
    let mut div = (vx - m) / wx;
    if m != 0.0 {
        if (wx < 0.0) != (m < 0.0) { m += wx; div -= 1.0; }
    }
    let _ = m;
    if div != 0.0 {
        let mut fd = div.floor();
        if div - fd > 0.5 { fd += 1.0; }
        fd
    } else {
        (0.0f64).copysign(vx / wx)
    }
}

fn py_max(a: f64, b: f64) -> f64 { if b > a { b } else { a } }
fn py_min(a: f64, b: f64) -> f64 { if b < a { b } else { a } }

// ---------- 日期 ----------
fn days_from_civil(ymd: u32) -> i64 {
    let (y, m, d) = ((ymd / 10000) as i64, ((ymd / 100) % 100) as i64, (ymd % 100) as i64);
    let y = if m <= 2 { y - 1 } else { y };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400;
    let mp = (m + 9) % 12;
    let doy = (153 * mp + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146097 + doe - 719468
}
fn civil_from_days(z: i64) -> u32 {
    let z = z + 719468;
    let era = if z >= 0 { z } else { z - 146096 } / 146097;
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    let y = if m <= 2 { y + 1 } else { y };
    (y * 10000 + m * 100 + d) as u32
}

// ---------- 資料 ----------
struct CorpEvent { code: usize, cash: f64, payment: Option<u32>, ratio: f64, kind: String, unresolved: bool }

struct Data {
    nd: usize,
    nc: usize,
    dates: Vec<u32>,
    in_target_index: Vec<bool>,
    codes: Vec<String>,
    close: Vec<f64>,
    marks: Vec<f64>,      // 估值價：收盤 ffill，下市區間歸零
    limit_up: Vec<bool>,
    limit_dn: Vec<bool>,
    rank: Vec<f64>,
    target: Vec<u8>,
    cap_ok: Vec<u8>,
    tradable: Vec<bool>,  // can_trade(code, day)
    rebalance: Vec<bool>,
    corp: HashMap<usize, Vec<CorpEvent>>,
    delivery: HashMap<(usize, u32), (u32, u32)>, // (code, ex) -> (tradable_date, announced_on)
    start_capital: f64,
    start_date: u32,
    // V7 訊號（可選）：STREAK、RMA3_6、targetA 連續天數
    v7_streak: Vec<f64>,
    v7_rma: Vec<f64>,
    v7_age: Vec<f64>,
}

fn read_f64(p: &Path) -> Vec<f64> {
    let b = fs::read(p).expect("read f64");
    b.chunks_exact(8).map(|c| f64::from_le_bytes(c.try_into().unwrap())).collect()
}
fn read_text(p: &Path) -> String { fs::read_to_string(p).expect("read text") }
fn ymd(s: &str) -> u32 { s.parse().expect("date") }

fn tick_size(price: f64, day: u32) -> f64 {
    if price < 10.0 { 0.01 } else if price < 50.0 { 0.05 } else if price < 100.0 { 0.1 }
    else if price < 500.0 { 0.5 } else if price < 1000.0 || day >= 20270705 { 1.0 } else { 5.0 }
}

/// 收盤價是否等於真實漲停／跌停價（2015-06-01 前漲跌幅 7%）；無報價（NaN）為否。
fn at_limit(price: f64, change: f64, day: u32, resumed: bool) -> (bool, bool) {
    let rate = if day >= 20150601 { 0.10 } else { 0.07 };
    let reference = price / (1.0 + change);
    let (upper, lower) = (reference * (1.0 + rate), reference * (1.0 - rate));
    let (ut, lt) = (tick_size(upper, day), tick_size(lower, day));
    let (upper, lower) = ((upper / ut + 1e-6).floor() * ut, (lower / lt - 1e-6).ceil() * lt);
    // resumed：前一日沒有報價、以最後報價當參考價；超出漲跌停價一檔以上代表參考價不同，不判
    (change > 0.0 && price >= upper - 1e-6 && !(resumed && price > upper + tick_size(upper, day) + 1e-6),
     change < 0.0 && price <= lower + 1e-6 && !(resumed && price < lower - tick_size(lower, day) - 1e-6))
}

fn load(dir: &Path) -> Data {
    let meta: HashMap<String, String> = read_text(&dir.join("meta.txt")).lines()
        .filter_map(|l| l.split_once(' ').map(|(a, b)| (a.to_string(), b.to_string()))).collect();
    let nd: usize = meta["days"].parse().unwrap();
    let nc: usize = meta["codes"].parse().unwrap();
    let mut dates = Vec::with_capacity(nd);
    let mut in_target_index = Vec::with_capacity(nd);
    for l in read_text(&dir.join("dates.txt")).lines() {
        let mut it = l.split_whitespace();
        dates.push(ymd(it.next().unwrap()));
        in_target_index.push(it.next().unwrap() == "1");
    }
    let codes: Vec<String> = read_text(&dir.join("codes.txt")).lines().map(|s| s.to_string()).collect();
    assert_eq!(dates.len(), nd);
    assert_eq!(codes.len(), nc);
    let code_idx: HashMap<&str, usize> = codes.iter().enumerate().map(|(i, c)| (c.as_str(), i)).collect();
    let day_idx: HashMap<u32, usize> = dates.iter().enumerate().map(|(i, d)| (*d, i)).collect();
    let close = read_f64(&dir.join("close.f64"));
    let adjusted = read_f64(&dir.join("adjusted.f64"));
    let rank = read_f64(&dir.join("rank.f64"));
    let target = fs::read(dir.join("target_a.u8")).unwrap();
    let cap_ok = fs::read(dir.join("cap_ok.u8")).unwrap();
    assert_eq!(close.len(), nd * nc);

    // 漲跌停：真實漲跌停價，算式與 v5_engine/price_limits.py 相同
    let mut limit_up = vec![false; nd * nc];
    let mut limit_dn = vec![false; nd * nc];
    let mut last: Vec<f64> = adjusted[..nc].to_vec();
    for d in 1..nd {
        for c in 0..nc {
            let (now, before) = (adjusted[d * nc + c], adjusted[(d - 1) * nc + c]);
            let chg = now / last[c] - 1.0;
            if !now.is_nan() { last[c] = now; }
            let (up, dn) = at_limit(close[d * nc + c], chg, dates[d], before.is_nan());
            limit_up[d * nc + c] = up;
            limit_dn[d * nc + c] = dn;
        }
    }

    // 交易狀態（status_at / can_trade）
    let listed_txt = read_text(&dir.join("listed.txt"));
    let mut ll = listed_txt.lines();
    let checked_for = ymd(ll.next().unwrap());
    let mut listed = vec![false; nc];
    for l in ll { if let Some(&i) = code_idx.get(l.trim()) { listed[i] = true; } }
    let mut status_events: Vec<Vec<(u32, String, u8)>> = vec![Vec::new(); nc];
    for l in read_text(&dir.join("status.txt")).lines() {
        let f: Vec<&str> = l.split_whitespace().collect();
        if f.len() < 4 { continue; }
        if let Some(&i) = code_idx.get(f[0]) {
            let s = match f[3] { "TRADABLE" => 0, "SUSPENDED" => 1, "DELISTED" => 2, _ => 0 };
            status_events[i].push((ymd(f[1]), f[2].to_string(), s));
        }
    }
    let mut tradable = vec![true; nd * nc];
    for c in 0..nc {
        let ev = &status_events[c];
        for d in 0..nd {
            let day = dates[d];
            let mut st = 0u8; // 無事件 → TRADABLE
            for (ed, et, s) in ev.iter() {
                if (*ed, et.as_str()) <= (day, "133000") { st = *s; }
            }
            let mut ok = st == 0;
            if ok && day >= checked_for && !listed[c] { ok = false; } // UNVERIFIED_LISTING
            tradable[d * nc + c] = ok;
        }
    }

    // 估值價：ffill 後，下市區間歸零（valuation.prepare_valuation, delisted_valuation='zero'）
    let mut marks = close.clone();
    for c in 0..nc {
        let mut last = f64::NAN;
        for d in 0..nd {
            let v = marks[d * nc + c];
            if v.is_nan() { marks[d * nc + c] = last; } else { last = v; }
        }
    }
    for l in read_text(&dir.join("delisted.txt")).lines() {
        let f: Vec<&str> = l.split_whitespace().collect();
        if f.len() < 3 { continue; }
        let Some(&c) = code_idx.get(f[0]) else { continue };
        let s = ymd(f[1]);
        let e = if f[2] == "-" { u32::MAX } else { ymd(f[2]) };
        for d in 0..nd { if dates[d] >= s && dates[d] < e { marks[d * nc + c] = 0.0; } }
    }

    let mut rebalance = vec![false; nd];
    for l in read_text(&dir.join(rebalance_file())).lines() {
        if let Some(&d) = day_idx.get(&ymd(l.trim())) { rebalance[d] = true; }
    }

    let mut corp: HashMap<usize, Vec<CorpEvent>> = HashMap::new();
    for l in read_text(&dir.join("corp.txt")).lines() {
        let f: Vec<&str> = l.split_whitespace().collect();
        if f.len() < 7 { continue; }
        let (Some(&d), Some(&c)) = (day_idx.get(&ymd(f[0])), code_idx.get(f[1])) else { continue };
        corp.entry(d).or_default().push(CorpEvent {
            code: c, cash: f[2].parse().unwrap(),
            payment: if f[3] == "-" { None } else { Some(ymd(f[3])) },
            ratio: f[4].parse().unwrap(), kind: f[5].to_string(), unresolved: f[6] == "1",
        });
    }
    let mut delivery = HashMap::new();
    for l in read_text(&dir.join("delivery.txt")).lines() {
        let f: Vec<&str> = l.split_whitespace().collect();
        if f.len() < 4 { continue; }
        if let Some(&c) = code_idx.get(f[0]) { delivery.insert((c, ymd(f[1])), (ymd(f[2]), ymd(f[3]))); }
    }
    let opt = |n: &str| { let p = dir.join(n); if p.exists() { read_f64(&p) } else { Vec::new() } };
    let (v7_streak, v7_rma, v7_age) = (opt("v7_streak.f64"), opt("v7_rma.f64"), opt("v7_age.f64"));
    Data {
        nd, nc, dates, in_target_index, codes, close, marks, limit_up, limit_dn, rank, target, cap_ok, tradable,
        rebalance, corp, delivery,
        start_capital: meta["start_capital"].parse().unwrap(),
        start_date: ymd(&meta["start_date"]),
        v7_streak, v7_rma, v7_age,
    }
}

// ---------- 帳務 ----------
#[derive(Clone, Debug)]
struct Pos { code: usize, shares: i64, locked: i64, wc: f64, dm: f64 }

struct Book { pos: Vec<Pos> } // 保留插入順序（等同 Python dict）
impl Book {
    fn idx(&self, c: usize) -> Option<usize> { self.pos.iter().position(|p| p.code == c) }
    fn get(&self, c: usize) -> Option<&Pos> { self.pos.iter().find(|p| p.code == c) }
    fn get_mut(&mut self, c: usize) -> Option<&mut Pos> { self.pos.iter_mut().find(|p| p.code == c) }
    fn available(&self, c: usize) -> i64 { self.get(c).map(|p| (p.shares - p.locked).max(0)).unwrap_or(0) }
    fn remove(&mut self, c: usize) { if let Some(i) = self.idx(c) { self.pos.remove(i); } }
}

struct Receivable { amount: f64, payment: Option<u32>, accrued: u32 }
struct Pending { code: usize, shares: i64, ex_date: u32 }

struct Ledger { receivables: Vec<Receivable>, pending: Vec<Pending> }

fn number(v: f64) -> f64 { if v.is_nan() { 0.0 } else { v } }

impl Ledger {
    fn value(&self) -> f64 { py_sum(self.receivables.iter().map(|r| r.amount)) }

    fn unlock(&mut self, data: &Data, day: u32, book: &mut Book) -> Result<(), String> {
        let mut remaining = Vec::new();
        for row in self.pending.drain(..) {
            if row.shares == 0 { continue; }
            match data.delivery.get(&(row.code, row.ex_date)) {
                Some(&(release, announced)) if announced <= day && release <= day => {
                    let p = book.get_mut(row.code).ok_or("Pending stock rights lost before delivery")?;
                    if p.locked < row.shares { return Err("Pending stock rights lost before delivery".into()); }
                    p.locked -= row.shares;
                }
                _ => remaining.push(row),
            }
        }
        self.pending = remaining;
        Ok(())
    }

    fn advance(&mut self, data: &Data, d: usize, book: &mut Book, mut cash: f64) -> Result<f64, String> {
        let day = data.dates[d];
        self.unlock(data, day, book)?;
        if let Some(evs) = data.corp.get(&d) {
            for ev in evs {
                let Some(pi) = book.idx(ev.code) else { continue };
                if ev.unresolved {
                    // 研究診斷用：設 RB_LOG_UNRESOLVED=<檔案> 時只記錄、略過該事件繼續跑；預設維持停止。
                    match std::env::var("RB_LOG_UNRESOLVED") {
                        Ok(path) if !path.is_empty() => {
                            use std::io::Write;
                            if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(&path) {
                                let _ = writeln!(f, "{} {}", day, data.codes[ev.code]);
                            }
                            continue;
                        }
                        _ => return Err(format!("公司行動尚未對帳：{} {}", day, data.codes[ev.code])),
                    }
                }
                let (shares, locked) = (book.pos[pi].shares, book.pos[pi].locked);
                let issued = shares - locked;
                if issued < 0 { return Err("Locked shares exceed total economic shares".into()); }
                if ev.cash > 0.0 && issued != 0 {
                    self.receivables.push(Receivable { amount: issued as f64 * ev.cash, payment: ev.payment, accrued: day });
                }
                let ratio = ev.ratio;
                if (ratio - 1.0).abs() > 1e-8 {
                    let new: i64;
                    let mut remainder: f64;
                    if ev.kind == "STOCK_DIVIDEND" {
                        if ratio < 1.0 { return Err("Stock dividend cannot cancel shares".into()); }
                        let exact = issued as f64 * (ratio - 1.0);
                        let extra = (exact + 1e-8).floor() as i64;
                        new = shares + extra;
                        remainder = exact - extra as f64;
                        book.pos[pi].locked = locked + extra;
                        if extra != 0 { self.pending.push(Pending { code: ev.code, shares: extra, ex_date: day }); }
                    } else {
                        let exact = shares as f64 * ratio;
                        let mut n = (exact + 1e-8).floor() as i64;
                        remainder = exact - n as f64;
                        if locked != 0 {
                            let mut total = 0;
                            for item in self.pending.iter_mut().filter(|r| r.code == ev.code) {
                                item.shares = (item.shares as f64 * ratio + 1e-8).floor() as i64;
                                total += item.shares;
                            }
                            book.pos[pi].locked = total;
                            n = (issued as f64 * ratio + 1e-8).floor() as i64 + total;
                            remainder = exact - n as f64;
                            self.pending.retain(|r| r.shares > 0);
                        }
                        new = n;
                    }
                    if remainder.abs() < 1e-8 { remainder = 0.0; }
                    let price = number(data.close[d * data.nc + ev.code]);
                    if remainder != 0.0 && price <= 0.0 {
                        return Err(format!("無法估值畸零股權益 {} {}", day, data.codes[ev.code]));
                    }
                    if remainder != 0.0 {
                        self.receivables.push(Receivable { amount: remainder * price, payment: None, accrued: day });
                    }
                    book.pos[pi].shares = new;
                }
            }
        }
        self.unlock(data, day, book)?;
        let mut unsettled = Vec::new();
        for row in self.receivables.drain(..) {
            let due = match row.payment {
                Some(p) => Some(p),
                None if row.accrued >= UNKNOWN_PAYMENT_FROM =>
                    Some(civil_from_days(days_from_civil(row.accrued) + UNKNOWN_PAYMENT_DAYS)),
                None => None,
            };
            if matches!(due, Some(x) if x <= day) { cash += row.amount; } else { unsettled.push(row); }
        }
        self.receivables = unsettled;
        Ok(cash)
    }

    fn pending_value(&self, data: &Data, d: usize) -> f64 {
        py_sum(self.pending.iter().filter(|r| r.shares != 0)
            .map(|r| r.shares as f64 * number(data.marks[d * data.nc + r.code])))
    }
}

// ---------- 手續費 ----------
fn order_fee(amount: f64, sell: bool, slip: f64) -> f64 {
    if amount == 0.0 { return 0.0; }
    let extra = if slip > 0.0 { (amount * slip + 1e-9).floor() } else { 0.0 };
    let commission = py_max(MIN_COMMISSION, (amount * BUY_FEE + 1e-9).floor());
    let sale_rate = py_max(0.0, SELL_FEE - BUY_FEE);
    let tax = if sell { (amount * sale_rate + 1e-9).floor() } else { 0.0 };
    commission + tax + extra
}

/// 同一天同一檔同方向合併成一筆委託（最低手續費只收一次）。
struct OrderFees { amounts: HashMap<(usize, bool), f64>, slip: f64 }
impl OrderFees {
    fn quote(&self, c: usize, sell: bool, amount: f64) -> f64 {
        let prior = *self.amounts.get(&(c, sell)).unwrap_or(&0.0);
        order_fee(prior + amount, sell, self.slip) - order_fee(prior, sell, self.slip)
    }
    fn charge(&mut self, c: usize, sell: bool, amount: f64) -> f64 {
        let f = self.quote(c, sell, amount);
        *self.amounts.entry((c, sell)).or_insert(0.0) += amount;
        f
    }
}

// ---------- 整數配置（sizing.py）----------
#[derive(Clone)]
struct Req { code: usize, price: f64, qty: i64 }

fn proportional_quantities(data: &Data, requests: &[Req], budget: f64) -> HashMap<usize, i64> {
    let mut rows: Vec<&Req> = requests.iter().collect();
    rows.sort_by(|a, b| data.codes[a.code].cmp(&data.codes[b.code]));
    let budget = py_max(0.0, budget);
    let total = py_sum(rows.iter().map(|r| r.qty as f64 * r.price));
    let scale = if total > 0.0 { py_min(1.0, budget / total) } else { 0.0 };
    let mut q: HashMap<usize, i64> = HashMap::new();
    let mut ideal: HashMap<usize, f64> = HashMap::new();
    for r in &rows {
        let id = r.qty as f64 * scale;
        ideal.insert(r.code, id);
        q.insert(r.code, 0i64.max(r.qty.min(id.floor() as i64)));
    }
    let mut remaining = budget - py_sum(rows.iter().map(|r| q[&r.code] as f64 * r.price));
    let mut cand = rows.clone();
    cand.sort_by(|a, b| {
        let ka = -(ideal[&a.code] - q[&a.code] as f64);
        let kb = -(ideal[&b.code] - q[&b.code] as f64);
        ka.partial_cmp(&kb).unwrap().then_with(|| data.codes[a.code].cmp(&data.codes[b.code]))
    });
    for r in cand {
        let cur = q[&r.code];
        if cur < r.qty && r.price <= remaining + 1e-9 {
            q.insert(r.code, cur + 1);
            remaining -= r.price;
        }
    }
    let spent = py_sum(rows.iter().map(|r| q[&r.code] as f64 * r.price));
    assert!(spent <= budget + 1e-7, "Integer allocation exceeds budget");
    q
}

fn proportional_sales(data: &Data, requests: &[Req], required: f64) -> HashMap<usize, i64> {
    let mut rows: Vec<Req> = requests.to_vec();
    rows.sort_by(|a, b| data.codes[a.code].cmp(&data.codes[b.code]));
    let total = py_sum(rows.iter().map(|r| r.qty as f64 * r.price));
    let required = py_min(py_max(0.0, required), total);
    let mut q = proportional_quantities(data, &rows, required);
    let mut sold = py_sum(rows.iter().map(|r| q[&r.code] as f64 * r.price));
    while sold + 1e-8 < required {
        let best = rows.iter().filter(|r| q[&r.code] < r.qty).min_by(|a, b| {
            let ka = (a.price - (required - sold)).abs();
            let kb = (b.price - (required - sold)).abs();
            ka.partial_cmp(&kb).unwrap().then_with(|| data.codes[a.code].cmp(&data.codes[b.code]))
        });
        let Some(r) = best else { break };
        *q.get_mut(&r.code).unwrap() += 1;
        sold += r.price;
    }
    q
}

// ---------- 每週調倉（execution.py execute_week，mode='close'）----------
fn coef_of(p: &Params, rank: usize) -> f64 { if rank <= p.tier1 { p.c1 } else if rank <= p.tier2 { p.c2 } else { p.c3 } }

struct Week<'a> { data: &'a Data, d: usize }
impl<'a> Week<'a> {
    fn px(&self, c: usize) -> f64 { self.data.close[self.d * self.data.nc + c] }
    fn mark(&self, c: usize) -> f64 { self.data.marks[self.d * self.data.nc + c] }
    fn can_trade(&self, c: usize) -> bool { self.data.tradable[self.d * self.data.nc + c] }
    fn lu(&self, c: usize) -> bool { self.data.limit_up[self.d * self.data.nc + c] }
    fn ld(&self, c: usize) -> bool { self.data.limit_dn[self.d * self.data.nc + c] }
    fn mv(&self, book: &Book) -> f64 {
        py_sum(book.pos.iter().filter_map(|p| {
            let m = self.mark(p.code);
            if !m.is_nan() && m > 0.0 { Some((p.shares - p.locked).max(0) as f64 * m) } else { None }
        }))
    }
}

fn select_universe(data: &Data, d: usize, book: &Book, pr: &Params) -> (Vec<usize>, HashMap<usize, usize>) {
    let nc = data.nc;
    let mut codes_a: Vec<usize> = (0..nc)
        .filter(|&c| data.target[d * nc + c] != 0 && data.cap_ok[d * nc + c] != 0 && data.tradable[d * nc + c])
        .collect();
    let score = |c: usize| {
        if pr.shuffle_seed != 0 { return random_key(pr.shuffle_seed, c); }
        let s = data.rank[d * nc + c]; if s.is_nan() { -1.0 } else { s }
    };
    codes_a.sort_by(|&a, &b| score(b).partial_cmp(&score(a)).unwrap()); // 穩定排序、由大到小
    let ranks: HashMap<usize, usize> = codes_a.iter().enumerate().map(|(i, &c)| (c, i + 1)).collect();
    let held = |c: usize| book.get(c).map(|p| p.shares - p.locked > 0).unwrap_or(false);
    let retained: Vec<usize> = codes_a.iter().take(pr.retention).copied().filter(|&c| held(c)).take(pr.max_hold).collect();
    let mut want = retained.clone();
    let need = pr.max_hold - retained.len();
    want.extend(codes_a.iter().take(pr.max_hold).copied().filter(|c| !retained.contains(c)).take(need));
    want.sort_by_key(|c| ranks[c]);
    let want_rank = want.iter().map(|&c| (c, ranks[&c])).collect();
    (want, want_rank)
}

struct Plan { code: usize, target: f64, price: f64, diff: f64 }

/// pandas rank(pct=True)（平均名次、缺值不計）→ 前 sr_top ×sr_hi、後 sr_bot ×sr_lo、缺值 ×1。
fn rank_mult(pr: &Params, vals: &[(usize, f64)]) -> HashMap<usize, f64> {
    let mut valid: Vec<(usize, f64)> = vals.iter().copied().filter(|(_, v)| !v.is_nan()).collect();
    valid.sort_by(|a, b| a.1.partial_cmp(&b.1).unwrap());
    let n = valid.len() as f64;
    let mut out: HashMap<usize, f64> = vals.iter().map(|&(c, _)| (c, 1.0)).collect();
    let mut i = 0;
    while i < valid.len() {
        let mut j = i;
        while j + 1 < valid.len() && valid[j + 1].1 == valid[i].1 { j += 1; }
        let avg = ((i + 1 + j + 1) as f64) / 2.0;
        let pct = avg / n;
        let m = if pct >= pr.sr_top { pr.sr_hi } else if pct <= pr.sr_bot { pr.sr_lo } else { 1.0 };
        for k in i..=j { out.insert(valid[k].0, m); }
        i = j + 1;
    }
    out
}

fn sr_multipliers(pr: &Params, data: &Data, d: usize, want: &[usize]) -> HashMap<usize, f64> {
    let nc = data.nc;

    let perm: Vec<usize> = if pr.sr_shuffle_seed != 0 && !perm_within() { sr_perm(pr.sr_shuffle_seed, nc) } else { Vec::new() };

    let at = |v: &Vec<f64>, c: usize| { let c2 = if perm.is_empty() { c } else { perm[c] }; v[d * nc + c2] };
    let ms = rank_mult(pr, &want.iter().map(|&c| (c, at(&data.v7_streak, c))).collect::<Vec<_>>());
    // RB_KEEP_RMA=1：打亂代號只打亂新因子（v7_streak），營收加速維持原樣；供「疊在 V6＋營收上」的安慰劑使用
    let keep_rma = std::env::var("RB_KEEP_RMA").map(|v| v == "1").unwrap_or(false);
    let mr = rank_mult(pr, &want.iter().map(|&c| (c, if keep_rma { data.v7_rma[d * nc + c] } else { at(&data.v7_rma, c) })).collect::<Vec<_>>());
    let mult: Vec<f64> = want.iter().map(|&c| (ms[&c] * mr[&c]).clamp(0.5, 1.5)).collect();
    // RB_PERM_WITHIN=1：安慰劑改成每週只在候選名單內打亂係數（係數分布不變）；預設仍是整段打亂代號
    if pr.sr_shuffle_seed != 0 && perm_within() {
        let key = pr.sr_shuffle_seed ^ (d as u64 + 1).wrapping_mul(0x9E37_79B9_7F4A_7C15);
        let mut idx: Vec<usize> = (0..want.len()).collect();
        idx.sort_by(|&a, &b| random_key(key, want[a]).partial_cmp(&random_key(key, want[b])).unwrap());
        return want.iter().enumerate().map(|(i, &c)| (c, mult[idx[i]])).collect();
    }
    want.iter().copied().zip(mult).collect()
}

fn perm_within() -> bool {
    static FLAG: std::sync::OnceLock<bool> = std::sync::OnceLock::new();
    *FLAG.get_or_init(|| std::env::var("RB_PERM_WITHIN").map(|v| v == "1").unwrap_or(false))
}

fn sr_perm(seed: u64, nc: usize) -> Vec<usize> {
    let mut idx: Vec<usize> = (0..nc).collect();
    idx.sort_by(|&a, &b| random_key(seed ^ 0xA5A5_5A5A, a).partial_cmp(&random_key(seed ^ 0xA5A5_5A5A, b)).unwrap());
    idx
}

fn execute_week(pr: &Params, data: &Data, d: usize, book: &mut Book, mut cash: f64, receivable: f64) -> Result<f64, String> {
    let w = Week { data, d };
    let mut fees = OrderFees { amounts: HashMap::new(), slip: pr.slip };
    let (want, want_rank) = select_universe(data, d, book, pr);
    let rank_of = |c: usize| *want_rank.get(&c).unwrap_or(&8);
    // V7：本週候選內 SRc 係數（shadow_revenue.sr_locker）與訊號年齡衰減
    let lm_map: HashMap<usize, f64> = if pr.v7 { sr_multipliers(pr, data, d, &want) } else { HashMap::new() };
    let lm_of = |c: usize| *lm_map.get(&c).unwrap_or(&1.0);
    let decay = |c: usize| {
        if data.v7_age[d * data.nc + c] >= pr.age_s { 1.0 * (pr.age_m - 1.0) + 1.0 } else { 0.0 * (pr.age_m - 1.0) + 1.0 }
    };

    // 賣出：掉出名單者
    let keys: Vec<usize> = book.pos.iter().map(|p| p.code).collect();
    for c in keys {
        if want.contains(&c) { continue; }
        let sh = book.available(c);
        if sh == 0 { continue; }
        let p = w.px(c);
        if p.is_nan() || p <= 0.0 || !w.can_trade(c) || w.ld(c) { continue; }
        let fee = fees.charge(c, true, sh as f64 * p);
        cash += sh as f64 * p - fee;
        let pp = book.get_mut(c).unwrap();
        pp.shares -= sh;
        if pp.shares == 0 { book.remove(c); }
    }

    let total = cash + w.mv(book) + receivable;
    let lst: Vec<usize> = want.iter().copied().filter(|&c| {
        let p = w.px(c);
        !p.is_nan() && p > 0.0 && w.can_trade(c) && (book.get(c).is_some() || !w.lu(c))
    }).collect();
    let mut plans: Vec<Plan> = Vec::new();
    if !lst.is_empty() {
        let ccoef: Vec<f64> = lst.iter().map(|&c| match book.get(c) {
            Some(p) if (p.shares - p.locked).max(0) > 0 && p.wc != 0.0 =>
                if pr.v7 { p.wc * (p.dm * decay(c)) } else { p.wc },
            _ => if pr.v7 { coef_of(pr, rank_of(c)) * (lm_of(c) * decay(c)) } else { coef_of(pr, rank_of(c)) },
        }).collect();
        let sumc = py_sum(ccoef.iter().copied());
        if sumc == 0.0 { return Err("資金係數總和為 0（Python 會 ZeroDivisionError）".into()); }
        let pb = total * 1.0 * (1.0 - pr.buffer);
        for (i, &c) in lst.iter().enumerate() {
            let tv = pb * ccoef[i] / sumc;
            let p = w.px(c);
            let cur_sh = book.available(c);
            plans.push(Plan { code: c, target: tv, price: p, diff: tv - cur_sh as f64 * p });
        }
    }

    // 超配減碼
    for pl in &plans {
        let c = pl.code;
        if book.get(c).is_none() || pl.diff >= -pl.price || pl.diff.abs() <= pl.target * THRESH { continue; }
        if !w.can_trade(c) || w.ld(c) { continue; }
        let sh = (py_floordiv(-pl.diff, pl.price) as i64).min(book.available(c));
        if sh <= 0 { continue; }
        let fee = fees.charge(c, true, sh as f64 * pl.price);
        cash += sh as f64 * pl.price - fee;
        let pp = book.get_mut(c).unwrap();
        pp.shares -= sh;
        if pp.shares == 0 { book.remove(c); }
    }

    let pending_buys = |book: &Book, band: bool| -> Vec<Req> {
        let mut out = Vec::new();
        for pl in &plans {
            let c = pl.code;
            if pl.price <= 0.0 || w.lu(c) { continue; }
            let current = book.available(c);
            let gap = pl.target - current as f64 * pl.price;
            if gap < pl.price && !band { continue; }
            if current > 0 && !band && gap.abs() <= pl.target * THRESH { continue; }
            let qty = if band { ((gap / pl.price).ceil() as i64).max(0) } else { ((gap / pl.price).floor() as i64).max(0) };
            if qty != 0 { out.push(Req { code: c, price: pl.price, qty }); }
        }
        out
    };
    let reserve = |fees: &OrderFees, reqs: &[Req]| py_sum(reqs.iter().map(|r| fees.quote(r.code, false, r.qty as f64 * r.price)));
    let buy_budget = |fees: &OrderFees, book: &Book, cash: f64, reqs: &[Req]| {
        let stocks = w.mv(book);
        let nav = cash + stocks + receivable;
        let res = reserve(fees, reqs);
        py_max(0.0, py_min(cash - res, pr.exp_max * (nav - res) - stocks))
    };

    // 先保留整籃買單，必要時按比例賣超配部位籌資
    let requests = pending_buys(book, false);
    let demand = py_sum(requests.iter().map(|r| r.qty as f64 * r.price));
    let stocks = w.mv(book);
    let nav = cash + stocks + receivable;
    let buy_cost = reserve(&fees, &requests);
    let need_cap = py_max(0.0, stocks + demand - pr.exp_max * (nav - buy_cost));
    let need_cash = py_max(0.0, demand + buy_cost - cash);
    let required = py_max(need_cap, need_cash);
    if required > 0.0 {
        let mut excess = Vec::new();
        for pl in &plans {
            let c = pl.code;
            if book.get(c).is_none() || !w.can_trade(c) || w.ld(c) { continue; }
            let qty = (((book.available(c) as f64 * pl.price - pl.target) / pl.price).floor() as i64).max(0);
            if qty != 0 { excess.push(Req { code: c, price: pl.price, qty }); }
        }
        let mut q = proportional_sales(data, &excess, required);
        for _ in 0..12 {
            let sale_cost = py_sum(excess.iter().map(|r| fees.quote(r.code, true, q[&r.code] as f64 * r.price)));
            let funded = py_sum(excess.iter().map(|r| q[&r.code] as f64 * r.price));
            let needed = py_max(need_cap + pr.exp_max * sale_cost, need_cash + sale_cost);
            if funded + 1e-9 >= needed { break; }
            let rep = proportional_sales(data, &excess, needed);
            if rep == q { break; }
            q = rep;
        }
        for r in &excess {
            let qty = q[&r.code];
            if qty == 0 { continue; }
            let fee = fees.charge(r.code, true, qty as f64 * r.price);
            cash += qty as f64 * r.price - fee;
            let pp = book.get_mut(r.code).unwrap();
            pp.shares -= qty;
            if pp.shares == 0 { book.remove(r.code); }
        }
    }

    let maximum_buy_shares = |fees: &OrderFees, book: &Book, cash: f64, c: usize, price: f64| -> i64 {
        let stocks = w.mv(book);
        let nav = cash + stocks + receivable;
        let (mut low, mut high) = (0i64, (py_floordiv(cash + 1e-9, price) as i64).max(0));
        while low < high {
            let q = (low + high + 1) / 2;
            let cost = fees.quote(c, false, q as f64 * price);
            if q as f64 * price + cost <= cash + 1e-9 && stocks + q as f64 * price <= pr.exp_max * (nav - cost) + 1e-9 {
                low = q;
            } else { high = q - 1; }
        }
        low
    };
    let fill = |fees: &mut OrderFees, book: &mut Book, cash: &mut f64, reqs: &[Req], budget: f64| -> Result<usize, String> {
        let q = proportional_quantities(data, reqs, budget);
        let mut n = 0;
        for r in reqs {
            let qty = q[&r.code];
            if qty == 0 { continue; }
            if qty > maximum_buy_shares(fees, book, *cash, r.code, r.price) {
                return Err("Reserved buy basket exceeds actual fee-aware exposure budget".into());
            }
            let is_new = book.available(r.code) == 0;
            let fee = fees.charge(r.code, false, qty as f64 * r.price);
            *cash -= qty as f64 * r.price + fee;
            let wc = coef_of(pr, rank_of(r.code));
            let dm = lm_of(r.code);
            match book.get_mut(r.code) {
                Some(p) => { p.shares += qty; if is_new { p.wc = wc; p.dm = dm; } }
                None => book.pos.push(Pos { code: r.code, shares: qty, locked: 0, wc, dm }),
            }
            n += 1;
        }
        Ok(n)
    };

    let requests = pending_buys(book, false);
    let budget = buy_budget(&fees, book, cash, &requests);
    fill(&mut fees, book, &mut cash, &requests, budget)?;
    let stocks = w.mv(book);
    let nav = cash + stocks + receivable;
    if nav > 0.0 && stocks / nav < pr.exp_min {
        for _ in 0..3 {
            let stocks = w.mv(book);
            let nav = cash + stocks + receivable;
            if nav <= 0.0 || stocks / nav >= pr.exp_aim { break; }
            let reqs = pending_buys(book, true);
            let budget = py_min(buy_budget(&fees, book, cash, &reqs),
                                py_max(0.0, pr.exp_aim * (nav - reserve(&fees, &reqs)) - stocks));
            if fill(&mut fees, book, &mut cash, &reqs, budget)? == 0 { break; }
        }
    }

    // 超過倉位上限時減碼
    let assigned: HashMap<usize, f64> = plans.iter().map(|p| (p.code, p.target)).collect();
    let mut priority: Vec<(usize, f64)> = book.pos.iter().filter(|p| (p.shares - p.locked).max(0) > 0).map(|p| {
        let px = w.px(p.code);
        let key = if px.is_nan() { -1e99 } else { (p.shares - p.locked).max(0) as f64 * px - *assigned.get(&p.code).unwrap_or(&0.0) };
        (p.code, key)
    }).collect();
    priority.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap());
    let mut cap_blocked = false;
    for (c, _) in priority {
        let stocks = w.mv(book);
        let nav = cash + stocks + receivable;
        if nav <= 0.0 || stocks / nav <= pr.exp_max + 1e-12 { break; }
        let price = w.px(c);
        if price.is_nan() || price <= 0.0 || !w.can_trade(c) || w.ld(c) || book.available(c) == 0 { cap_blocked = true; continue; }
        let (mut low, mut high) = (1i64, book.available(c));
        while low < high {
            let q = (low + high) / 2;
            let cost = fees.quote(c, true, q as f64 * price);
            if stocks - q as f64 * price <= pr.exp_max * (nav - cost) + 1e-9 { high = q; } else { low = q + 1; }
        }
        let fee = fees.charge(c, true, low as f64 * price);
        cash += low as f64 * price - fee;
        let pp = book.get_mut(c).unwrap();
        pp.shares -= low;
        if pp.shares == 0 { book.remove(c); }
    }
    let stocks = w.mv(book);
    let final_nav = cash + stocks + receivable;
    if final_nav > 0.0 && stocks / final_nav > pr.exp_max + 1e-10 && !cap_blocked {
        return Err("調倉後股票倉位超過上限，且沒有可核對的成交限制".into());
    }
    if cash < -1e-7 || !cash.is_finite() { return Err("模擬現金超支或不是有效數字".into()); }
    Ok(cash)
}

// ---------- 每日迴圈（simulation.py run_reference）----------
struct NavRow { date: u32, nav: f64, cash: f64, stocks: f64, receivables: f64 }

fn run(data: &Data, pr: &Params) -> Result<Vec<NavRow>, String> {
    let mut cash = data.start_capital;
    let mut book = Book { pos: Vec::new() };
    let mut ledger = Ledger { receivables: Vec::new(), pending: Vec::new() };
    let mut out = Vec::new();
    let nc = data.nc;
    for d in 0..data.nd {
        let day = data.dates[d];
        if day < data.start_date { continue; }
        cash = ledger.advance(data, d, &mut book, cash)?;
        let receivable = ledger.value() + ledger.pending_value(data, d);
        if data.rebalance[d] && data.in_target_index[d] {
            cash = execute_week(pr, data, d, &mut book, cash, receivable)
                .map_err(|e| format!("{} {}", day, e))?;
        }
        let mv = py_sum(book.pos.iter().filter_map(|p| {
            let m = data.marks[d * nc + p.code];
            if !m.is_nan() && m > 0.0 { Some((p.shares - p.locked) as f64 * m) } else { None }
        }));
        out.push(NavRow { date: day, nav: cash + mv + receivable, cash, stocks: mv, receivables: receivable });
    }
    Ok(out)
}

fn stats(nav: &[(u32, f64)], start_capital: f64) -> (f64, f64, f64) {
    let final_ = nav.last().unwrap().1;
    let years = (days_from_civil(nav.last().unwrap().0) - days_from_civil(nav[0].0)) as f64 / 365.25;
    let cagr = if years > 0.0 { (final_ / start_capital).powf(1.0 / years) - 1.0 } else { 0.0 };
    let mut peak = f64::MIN;
    let mut mdd = 0.0f64;
    for &(_, v) in nav {
        peak = peak.max(v);
        let p = peak.max(start_capital);
        mdd = mdd.min((v - p) / p);
    }
    (final_, cagr, mdd)
}

// ---------- 參數掃描 ----------
const GRID_HEADER: &str = "name,max_hold,retention,tier1,tier2,c1,c2,c3,buffer,exp_min,exp_max,exp_aim";
const GRID_HEADER_EXT: &str = "name,max_hold,retention,tier1,tier2,c1,c2,c3,buffer,exp_min,exp_max,exp_aim,slip,shuffle_seed";
const GRID_HEADER_V7: &str = "name,max_hold,retention,tier1,tier2,c1,c2,c3,buffer,exp_min,exp_max,exp_aim,slip,shuffle_seed,v7,sr_top,sr_bot,sr_hi,sr_lo,age_s,age_m,sr_shuffle_seed";

fn read_grid(path: &Path) -> Vec<Params> {
    let text = read_text(path);
    let mut lines = text.lines().filter(|l| !l.trim().is_empty() && !l.starts_with('#'));
    let head = lines.next().expect("參數表是空的").trim();
    let v7h = head == GRID_HEADER_V7;
    let ext = v7h || head == GRID_HEADER_EXT;
    assert!(ext || head == GRID_HEADER, "參數表欄位必須是：{GRID_HEADER}（可再加 ,slip,shuffle_seed 或完整 V7 欄位）");
    let width = if v7h { 22 } else if ext { 14 } else { 12 };
    lines.map(|l| {
        let f: Vec<&str> = l.split(',').map(|x| x.trim()).collect();
        assert_eq!(f.len(), width, "參數表這一行欄位數不對：{l}");
        let u = |i: usize| f[i].parse::<usize>().unwrap_or_else(|_| panic!("無法辨識整數：{l}"));
        let x = |i: usize| f[i].parse::<f64>().unwrap_or_else(|_| panic!("無法辨識數字：{l}"));
        let p = Params { name: f[0].to_string(), max_hold: u(1), retention: u(2), tier1: u(3), tier2: u(4),
                         c1: x(5), c2: x(6), c3: x(7), buffer: x(8), exp_min: x(9), exp_max: x(10), exp_aim: x(11),
                         slip: if ext { x(12) } else { 0.0 },
                         shuffle_seed: if ext { f[13].parse::<u64>().unwrap_or_else(|_| panic!("無法辨識種子：{l}")) } else { 0 },
                         v7: v7h && f[14] == "1",
                         sr_top: if v7h { x(15) } else { 0.7 }, sr_bot: if v7h { x(16) } else { 0.3 },
                         sr_hi: if v7h { x(17) } else { 1.5 }, sr_lo: if v7h { x(18) } else { 0.5 },
                         age_s: if v7h { x(19) } else { 45.0 }, age_m: if v7h { x(20) } else { 0.1 },
                         sr_shuffle_seed: if v7h { f[21].parse::<u64>().unwrap_or_else(|_| panic!("無法辨識種子：{l}")) } else { 0 } };
        assert!(p.max_hold >= 1 && p.retention >= p.max_hold && p.tier1 <= p.tier2, "參數不合理：{l}");
        assert!(p.exp_min <= p.exp_aim && p.exp_aim <= p.exp_max && p.exp_max < 1.0, "倉位帶不合理：{l}");
        p
    }).collect()
}

fn year_of(d: u32) -> u32 { d / 10000 }

/// 調倉星期：環境變數 RB_WEEKDAY=1～5（預設 5，讀 rebalance.txt）。
fn rb_weekday() -> u32 { std::env::var("RB_WEEKDAY").ok().and_then(|s| s.parse().ok()).unwrap_or(5) }
fn rebalance_file() -> String { let w = rb_weekday(); if w == 5 { "rebalance.txt".into() } else { format!("rebalance_w{w}.txt") } }
fn py_file(stem: &str) -> String { let w = rb_weekday(); if w == 5 { format!("{stem}.csv") } else { format!("{stem}_w{w}.csv") } }

/// splitmix64：每檔股票一個固定的隨機分數（0～1），整段期間不變。
fn random_key(seed: u64, c: usize) -> f64 {
    let mut z = seed.wrapping_mul(0x9E3779B97F4A7C15) ^ (c as u64).wrapping_add(0x632BE59BD9B4E019);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D049BB133111EB);
    z ^= z >> 31;
    (z >> 11) as f64 / (1u64 << 53) as f64
}

/// 回傳一列結果：期末、CAGR、MDD、兩段年化（2015～2020／2021～）、分年報酬。
fn summarize(rows: &[NavRow], start_capital: f64, years: &[u32]) -> Vec<f64> {
    let navs: Vec<(u32, f64)> = rows.iter().map(|r| (r.date, r.nav)).collect();
    let (f, cagr, mdd) = stats(&navs, start_capital);
    let seg = |lo: u32, hi: u32| -> f64 {
        let part: Vec<&(u32, f64)> = navs.iter().filter(|(d, _)| year_of(*d) >= lo && year_of(*d) <= hi).collect();
        if part.is_empty() { return f64::NAN; }
        // 起點用前一段最後一天的淨值（第一段用起始資金）
        let base = navs.iter().filter(|(d, _)| year_of(*d) < lo).last().map(|x| (x.0, x.1));
        let (d0, v0) = base.unwrap_or((part[0].0, start_capital));
        let (d1, v1) = *part[part.len() - 1];
        let y = (days_from_civil(d1) - days_from_civil(d0)) as f64 / 365.25;
        if y > 0.0 { (v1 / v0).powf(1.0 / y) - 1.0 } else { f64::NAN }
    };
    let mut out = vec![f, cagr, mdd, seg(0, 2020), seg(2021, 9999)];
    for &yr in years {
        let prev = navs.iter().filter(|(d, _)| year_of(*d) < yr).last().map(|x| x.1).unwrap_or(start_capital);
        let end = navs.iter().filter(|(d, _)| year_of(*d) == yr).last().map(|x| x.1);
        out.push(end.map(|e| e / prev - 1.0).unwrap_or(f64::NAN));
    }
    out
}

fn sweep(data: &Data, grid: &[Params], threads: usize, out_path: &Path) {
    let years: Vec<u32> = { let mut y: Vec<u32> = data.dates.iter().filter(|&&d| d >= data.start_date).map(|&d| year_of(d)).collect(); y.dedup(); y };
    let next = std::sync::atomic::AtomicUsize::new(0);
    let results: std::sync::Mutex<Vec<Option<Result<(Vec<f64>, Vec<f64>), String>>>> = std::sync::Mutex::new(vec![None; grid.len()]);
    let t0 = Instant::now();
    std::thread::scope(|s| {
        for _ in 0..threads.max(1) {
            s.spawn(|| loop {
                let i = next.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                if i >= grid.len() { break; }
                let r = run(data, &grid[i]).map(|rows| (summarize(&rows, data.start_capital, &years), rows.iter().map(|x| x.nav).collect()));
                results.lock().unwrap()[i] = Some(r);
            });
        }
    });
    let secs = t0.elapsed().as_secs_f64();
    let results = results.into_inner().unwrap();
    let mut csv = format!("{GRID_HEADER_V7},final,cagr,mdd,cagr_2015_2020,cagr_2021_on");
    for y in &years { csv += &format!(",y{y}"); }
    csv += ",error\n";
    let mut failed = 0;
    let ndays = data.dates.iter().filter(|&&d| d >= data.start_date).count();
    let mut navbin: Vec<u8> = Vec::with_capacity(grid.len() * ndays * 8);
    for (p, r) in grid.iter().zip(results) {
        csv += &format!("{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{},{}", p.name, p.max_hold, p.retention, p.tier1, p.tier2,
                        p.c1, p.c2, p.c3, p.buffer, p.exp_min, p.exp_max, p.exp_aim, p.slip, p.shuffle_seed,
                        p.v7 as u8, p.sr_top, p.sr_bot, p.sr_hi, p.sr_lo, p.age_s, p.age_m, p.sr_shuffle_seed);
        match r.unwrap() {
            Ok((v, nav)) => { for x in v { csv += &format!(",{x:?}"); } csv += ",\n"; for x in nav { navbin.extend_from_slice(&x.to_le_bytes()); } }
            Err(e) => { failed += 1; for _ in 0..ndays { navbin.extend_from_slice(&f64::NAN.to_le_bytes()); } for _ in 0..(5 + years.len()) { csv += ","; } csv += &format!(",{}\n", e.replace(',', " ")); }
        }
    }
    fs::write(out_path, csv).unwrap();
    // 每組每日淨值：列 = 參數組（與 csv 同順序），欄 = 交易日；小端 f64
    fs::write(out_path.with_extension("nav.f64"), &navbin).unwrap();
    let dates: Vec<String> = data.dates.iter().filter(|&&d| d >= data.start_date).map(|d| d.to_string()).collect();
    fs::write(out_path.with_extension("dates.txt"), dates.join("\n")).unwrap();
    println!("掃描 {} 組參數，{} 執行緒，{:.2}s，失敗 {} 組 → {}", grid.len(), threads, secs, failed, out_path.display());
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let dir = PathBuf::from(args.get(1).expect("用法：rust_backtest <資料夾> [重複次數] 或 rust_backtest <資料夾> sweep <參數表.csv> [執行緒數] [輸出.csv]"));
    if args.get(2).map(|s| s == "sweep").unwrap_or(false) {
        let grid_path = PathBuf::from(args.get(3).expect("缺少參數表路徑"));
        let threads: usize = args.get(4).map(|s| s.parse().expect("執行緒數")).unwrap_or(4);
        let out = args.get(5).map(PathBuf::from).unwrap_or_else(|| dir.join("sweep_results.csv"));
        let grid = read_grid(&grid_path);
        let t0 = Instant::now();
        let data = load(&dir);
        println!("載入 {:.2}s", t0.elapsed().as_secs_f64());
        sweep(&data, &grid, threads, &out);
        return;
    }
    let repeat: usize = args.get(2).and_then(|s| s.parse().ok()).unwrap_or(20);
    let v6 = Params::v6();
    if args.get(2).map(|s| s == "v7check").unwrap_or(false) {
        let data = load(&dir);
        assert!(!data.v7_age.is_empty(), "沒有 V7 訊號檔，請重新執行 export_data.py");
        let v7 = Params { name: "V7".into(), v7: true, ..Params::v6() };
        let rows = run(&data, &v7).unwrap_or_else(|e| panic!("模擬失敗：{e}"));
        let py = read_text(&dir.join(py_file("python_v7_nav")));
        let pyv: Vec<(u32, f64)> = py.lines().skip(1).map(|l| { let f: Vec<&str> = l.split(',').collect(); (ymd(f[0]), f[1].parse().unwrap()) }).collect();
        assert_eq!(pyv.len(), rows.len(), "天數不同");
        let mut exact = 0; let mut first: Option<(u32, f64, f64)> = None; let mut mx = 0.0f64;
        for (p, r) in pyv.iter().zip(rows.iter()) {
            assert_eq!(p.0, r.date);
            let a = (p.1 - r.nav).abs(); if a == 0.0 { exact += 1; } mx = mx.max(a / p.1);
            if first.is_none() && a > 1e-6 { first = Some((r.date, p.1, r.nav)); }
        }
        let navs: Vec<(u32, f64)> = rows.iter().map(|r| (r.date, r.nav)).collect();
        let (f, c, m) = stats(&navs, data.start_capital);
        println!("V7 Rust：期末 {:.4}，CAGR {:.4}%，MDD {:.4}%；逐位元相同 {}/{} 天，最大相對差 {:.3e}，第一個差異 {:?}", f, c * 100.0, m * 100.0, exact, rows.len(), mx, first);
        return;
    }
    let t0 = Instant::now();
    let data = load(&dir);
    let t_load = t0.elapsed().as_secs_f64();
    let t1 = Instant::now();
    let rows = run(&data, &v6).unwrap_or_else(|e| panic!("模擬失敗：{e}"));
    let t_first = t1.elapsed().as_secs_f64();
    let t2 = Instant::now();
    for _ in 0..repeat { let _ = run(&data, &v6).unwrap(); }
    let t_avg = if repeat > 0 { t2.elapsed().as_secs_f64() / repeat as f64 } else { t_first };

    let mut csv = String::from("date,nav,cash,stocks,receivables\n");
    for r in &rows { csv += &format!("{},{:?},{:?},{:?},{:?}\n", r.date, r.nav, r.cash, r.stocks, r.receivables); }
    fs::write(dir.join("rust_nav.csv"), csv).unwrap();

    let navs: Vec<(u32, f64)> = rows.iter().map(|r| (r.date, r.nav)).collect();
    let (f, cagr, mdd) = stats(&navs, data.start_capital);
    println!("Rust：{} 天，期末 {:.4}，CAGR {:.4}%，MDD {:.4}%", rows.len(), f, cagr * 100.0, mdd * 100.0);
    println!("Rust 時間：載入+前處理 {:.3}s，模擬首次 {:.4}s，模擬平均（{} 次）{:.4}s", t_load, t_first, repeat, t_avg);

    // 與 Python 對照
    if let Ok(py) = fs::read_to_string(dir.join(py_file("python_nav"))) {
        let pyrows: Vec<(u32, f64, f64, f64, f64)> = py.lines().skip(1).map(|l| {
            let f: Vec<&str> = l.split(',').collect();
            (ymd(f[0]), f[1].parse().unwrap(), f[2].parse().unwrap(), f[3].parse().unwrap(), f[4].parse().unwrap())
        }).collect();
        if pyrows.len() != rows.len() { println!("天數不同：Python {} vs Rust {}", pyrows.len(), rows.len()); }
        let mut max_abs = 0.0f64; let mut max_rel = 0.0f64; let mut max_day = 0;
        let mut first_diff: Option<(u32, f64, f64)> = None; let mut exact = 0usize;
        for (p, r) in pyrows.iter().zip(rows.iter()) {
            assert_eq!(p.0, r.date, "日期不對齊");
            let a = (p.1 - r.nav).abs();
            if a == 0.0 { exact += 1; }
            if a > max_abs { max_abs = a; max_day = r.date; }
            max_rel = max_rel.max(a / p.1.abs());
            if first_diff.is_none() && a > 1e-6 { first_diff = Some((r.date, p.1, r.nav)); }
        }
        let pn: Vec<(u32, f64)> = pyrows.iter().map(|p| (p.0, p.1)).collect();
        let (pf, pc, pm) = stats(&pn, data.start_capital);
        println!("Python：期末 {:.4}，CAGR {:.4}%，MDD {:.4}%", pf, pc * 100.0, pm * 100.0);
        println!("逐日淨值：逐位元相同 {}/{} 天，最大絕對差 {:.3e}（{}），最大相對差 {:.3e}", exact, rows.len(), max_abs, max_day, max_rel);
        match first_diff {
            Some((d, p, r)) => println!("第一個差異 > 1e-6 的日期 {}：Python {:?} Rust {:?}", d, p, r),
            None => println!("沒有任何一天差異超過 1e-6"),
        }
    }
}
