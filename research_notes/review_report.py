# -*- coding: utf-8 -*-
"""複審一鍵報告（研究用，2026-12-27）：檢查資料、依序跑三個監測工具、整理成一份報告。

任何一步資料不齊或中止就停下，不給結論；只照既定規則列出結果，不替使用者決定，也不影響正式計畫。
先手動跑完「月營收資料更新」「月營收影子紀錄」兩個工作流程、git pull、python db_release.py download，再執行：
  python research_notes/review_report.py 2026-10-02 2027-02-01
約需 5 分鐘；報告存 research_output/review_<結束日>.md（不上傳）。
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
V6, V7, RMA = 'V6 原版', 'V7 64（SRc＋衰減 S45，複審主案）', '只用營收加速（RMA，觀察）'
CLOSE = 1.0        # 差距在幾點以內不算確定的輸贏（12-26 獨立重算換引擎會差約 0.5 點）
AMPLIFIED = 1.5    # 起伏是平常的幾倍以上算「放大」，改用 N133 的讀法


def expected_month(end):
    """結束日當天應該已經公布到哪個月的營收（每月 10 日截止，隔日起算）。"""
    year, month, day = map(int, end.split('-'))
    month -= 1 if day > 12 else 2
    return f'{year - (month < 1)}-{(month - 1) % 12 + 1:02d}'


def read_shadow(text, start, end):
    """影子紀錄報告的複審對照表；日期或營收月份不對、或配股查詢失敗就中止。"""
    head = re.search(r'複審對照（自 (\S+) 起，資料至 (\S+?)；月營收最新 (\d{4}-\d\d) 月份 (\d+) 筆', text)
    if not head:
        raise SystemExit('影子紀錄報告找不到複審對照表，請重新執行「月營收影子紀錄」')
    if head[1] != start or head[2] != end:
        raise SystemExit(f'影子紀錄是 {head[1]}～{head[2]}，不是 {start}～{end}；請先執行「月營收影子紀錄」再 git pull')
    if head[3] < expected_month(end):
        raise SystemExit(f'月營收只到 {head[3]}，應該要有 {expected_month(end)}；請先執行「月營收資料更新」')
    failed = [x for x in text.splitlines() if '⚠' in x and '查詢失敗' in x]
    if failed:
        raise SystemExit('影子紀錄有配股查詢失敗，請重跑一次再比較：' + failed[0][:120])
    rows = {}
    for line in text[head.end():].splitlines():
        cells = [x.strip() for x in line.strip().strip('|').split('|')]
        if cells[0] in (V6, V7, RMA) and len(cells) == 5 and cells[0] not in rows:
            rows[cells[0]] = [float(cells[i].rstrip('%')) for i in (1, 3)]
    if len(rows) != 3:
        raise SystemExit('複審對照表少了版本，不出報告')
    return rows


def read_monitor(text):
    """revenue_monitor.py 的輸出 → {名稱: (天數, 累計, 狀態, 起伏倍數)}。"""
    out = {}
    for m in re.finditer(r'【(\S+?)】\S+，(\d+) 個交易日，累計 ([+-][\d.]+) 百分點 → (\S+)[^\n]*\n[^\n]*平常的 ([\d.]+) 倍', text):
        out[m[1]] = (int(m[2]), float(m[3]), m[4][:2], float(m[5]))
    if not {'營收加速', '強勢', '弱勢出場'} <= set(out):
        raise SystemExit('監測輸出不完整，不出報告')
    return out


def read_adjusted(text, end):
    """revenue_adjusted.py 的 d、e 兩列最後一個完整月份的逐月值（結束日在 5 日以前就看上個月）。"""
    month = int(end[5:7]) - (int(end[8:]) <= 5)
    month = month or 12
    out = {}
    for name in 'de':
        m = re.search(rf'^{name} [^\n]*逐月 \{{([^}}]*)\}}', text, re.M)
        value = m and re.search(rf'(?:^|, ){month}: (-?[\d.]+)', m[1])
        if not value:
            raise SystemExit(f'扣除版 {name} 沒有 {month} 月的數字，不出報告')
        out[name] = float(value[1])
    return month, out


def verdict(rows):
    """照使用者規則：五日平均累計仍輸 V6 就不換；只列結果，不替使用者決定。"""
    out, ahead = [], []
    for name in (RMA, V7):
        gap = round(rows[name][0] - rows[V6][0], 2)
        if gap <= 0:
            out.append(f'- **{name}**：五日平均 {gap:+.2f} 點，沒有贏 V6 → 照你的規則**不換**。')
        else:
            ahead.append(name)
            out.append(f'- **{name}**：五日平均 {gap:+.2f} 點，贏 V6 → 通過「沒輸 V6」這一條，換不換由你決定。')
        if abs(gap) <= CLOSE:
            out.append(f'  - 差距在 {CLOSE:.0f} 點以內，換一種算法就可能翻過來，不算確定的輸贏。')
    if len(ahead) == 2:
        out.append('- 兩個都領先：證據上優先看「只用營收加速」（V7 64 多出來的零件換到別的股票沒有用、回撤較深，N170）。')
    return out


def reading(monitor):
    """N132／N133 的事先讀法。名單內排名只供參考，不計入。"""
    main = {k: monitor[k] for k in ('營收加速', '強勢', '弱勢出場')}
    alarms = [k for k, v in main.items() if v[2] == '警報']
    lights = [k for k, v in main.items() if v[2] in ('警報', '注意')]
    wide = max(v[3] for v in main.values()) >= AMPLIFIED
    if not lights:
        return '沒有任何一條亮燈。這不代表有效：真的失效時也有約兩成機率不亮。'
    if len(alarms) >= 2 or '弱勢出場' in alarms:
        return '**較明確的壞消息**：' + '、'.join(alarms) + ' 警報。'
    if wide:
        if len(lights) >= 2:
            return '**中等壞消息**：' + '、'.join(lights) + ' 亮燈；現在起伏比平常大，誤報也多。'
        return f'{lights[0]} 亮燈，但現在起伏比平常大，單獨一條不能判斷（效果正常時也常會亮）。'
    if alarms or len(lights) >= 2:
        return '**明確的壞消息**：' + '、'.join(lights) + ' 亮燈，而且起伏正常。'
    return f'{lights[0]} 注意，先記下，還不算壞消息。'


def run(tool, *args):
    r = subprocess.run([sys.executable, '-X', 'utf8', '-W', 'ignore', str(ROOT / 'research_notes' / tool), *args], cwd=ROOT,
                       capture_output=True, text=True, encoding='utf-8', env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    if r.returncode:
        raise SystemExit(f'{tool} 中止，先不下結論：\n' + (r.stdout + r.stderr)[-800:])
    return r.stdout


def list_sizes(start, end):
    """每天 V6 名單檔數。"""
    import pandas as pd
    sys.path[:0] = [str(ROOT)]
    import v5_engine.market as M
    from v5_engine.config import StrategyConfig
    os.chdir(ROOT)
    c = M.load_market(StrategyConfig(), '.')
    n = (c.targetA.fillna(False).astype(bool) & c.cap_ok.reindex_like(c.targetA).fillna(True).astype(bool)).sum(axis=1)
    return n[(n.index >= pd.Timestamp(start)) & (n.index <= pd.Timestamp(end))]


def build(start, end, rows, monitor, adjusted, sizes, warning, monitor_text, adjusted_text):
    month, value = adjusted
    short = int((sizes <= 7).sum())
    both = value['d'] < 0 and value['e'] < 0
    lines = [f'# 複審報告（{start}～{end}）', '', '## 照你的規則', '',
             '| 版本 | 五日平均 | 減 V6 | 只看週五 | 減 V6 |', '|---|---|---|---|---|']
    for n in (V6, RMA, V7):
        gap = [f'{rows[n][i] - rows[V6][i]:+.2f} 點' if n != V6 else '—' for i in (0, 1)]
        lines.append(f'| {n} | {rows[n][0]:+.2f}% | {gap[0]} | {rows[n][1]:+.2f}% | {gap[1]} |')
    lines += ['', *verdict(rows), '', '## 監測線', '', '| 監測 | 天數 | 累計 | 狀態 | 起伏是平常的 |', '|---|---|---|---|---|']
    lines += [f'| {k} | {v[0]} | {v[1]:+.2f} | {v[2]} | {v[3]:.1f} 倍 |' for k, v in monitor.items()]
    lines += ['', '- ' + reading(monitor), '- 名單內排名雜訊大，只供參考，不計入上面的讀法。',
              f'- {month} 月扣除強勢、漲幅、市值、產業後 {value["d"]:+.2f}，再扣個股波動與大盤敏感度後 {value["e"]:+.2f}。'
              + ('**⚠ 兩個都是負的：這個月的落後不只是電子股大起大落造成的，是不利的訊號；但只有一個月，還不是定論。**' if both else
                 '只有前者為負，多半是電子股大起大落造成的。' if value['d'] < 0 else ''),
              '', '## 看數字前先知道', '',
              f'- 這段期間 V6 名單 ≤7 檔的有 {short} 天（共 {len(sizes)} 天，最後一天 {int(sizes.iloc[-1])} 檔）。名單很短時，弱勢出場與完整候選的領先或落後不算證據（N160）。',
              '- 誠實預期：只用營收加速每年約比 V6 多 1.5 點、0 也可能（N165）；V7 64 差不多但回撤較深（N170）；弱勢出場約 0（N164）。',
              '- 就算營收加速每年真的多 1.5 點，四個月後仍輸 V6 的機率約 42%。這次的輸贏不能證明它有沒有用。',
              '- V6 自己一兩年輸給一般強勢股屬正常（N168、N169）。', '', '## 警戒線', '', warning.strip(), '',
              '## 監測工具原始輸出', '', '```', monitor_text.strip(), '', adjusted_text.strip(), '```', '']
    return '\n'.join(lines)


def main(start, end):
    through = json.loads((ROOT / 'output' / 'data_status.json').read_text(encoding='utf-8'))['through']
    if through < end:
        raise SystemExit(f'官方行情只到 {through}，還沒到 {end}')
    rows = read_shadow((ROOT / 'research_notes' / 'shadow_revenue.md').read_text(encoding='utf-8'), start, end)
    print('影子紀錄日期與營收月份正確，開始跑監測（約 5 分鐘）', flush=True)
    monitor_text = run('revenue_monitor.py', start, end)
    monitor = read_monitor(monitor_text)
    adjusted_text = run('revenue_adjusted.py', start, end)
    adjusted = read_adjusted(adjusted_text, end)
    warning = run('warning_line.py', end)
    text = build(start, end, rows, monitor, adjusted, list_sizes(start, end), warning, monitor_text, adjusted_text)
    out = ROOT / 'research_output' / f'review_{end}.md'
    out.parent.mkdir(exist_ok=True)
    out.write_text(text, encoding='utf-8')
    print(text + f'\n已存 {out}')


if __name__ == '__main__':
    main(*sys.argv[1:3])
