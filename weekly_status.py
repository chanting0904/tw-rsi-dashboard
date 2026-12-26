"""Public workflow state; never includes exception text, credentials or holdings."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo
from publish_gate import load_holidays, plan_execution_day, prev_trading_day_str, fingerprint

ROOT = Path(__file__).resolve().parent
STATUS_FILE = ROOT / 'output' / 'weekly_status.json'


def write_status(state, *, stage='signal', attempt=1, max_attempts=3,
                 today=None, path=None, holidays=None):
    now = dt.datetime.now(ZoneInfo('Asia/Taipei'))
    today = today or now.date()
    holidays = load_holidays() if holidays is None else holidays
    expected = plan_execution_day(today, holidays, now=now)
    release_day = (dt.date.fromisoformat(prev_trading_day_str(expected, holidays))
                   if expected else None)
    # Both runs describe the execution date, never the evening publication date.
    # 兩天之間的休市日也能補做（與 check_and_run.py 相同範圍）。
    if expected is None or not release_day <= today <= expected:
        return None
    if state != 'ready' and already_published(Path(path) if path else STATUS_FILE, expected):
        return None    # 計畫已發布且仍有效；後續某一輪失敗另有告警，不可把可用的計畫改成失敗並鎖住試算
    result = {'state': state, 'rebalance_date': expected.isoformat(),
              'updated_at': now.isoformat(), 'stage': stage,
              'attempt': attempt, 'max_attempts': max_attempts,
              'run_id': os.environ.get('GITHUB_RUN_ID', '')}
    if state == 'ready':
        signal = json.loads((ROOT / 'output/latest_signals.json').read_text(encoding='utf-8'))
        if signal.get('rebalance_date') != expected.isoformat():
            raise ValueError('不能把舊訊號標記為本週已完成')
        result['canonical_hash'] = fingerprint(signal)
    destination = Path(path) if path else STATUS_FILE
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(destination)
    return result


def already_published(destination, expected):
    """狀態、訊號與網頁內容三者都是同一期計畫才算已發布；訊號算好但網頁重建失敗時不算。"""
    from publication_check import embedded_data
    try:
        page = embedded_data((destination.parent.parent / 'index.html').read_text(encoding='utf-8'))
        status = json.loads(destination.read_text(encoding='utf-8'))
        signal = json.loads((destination.parent / 'latest_signals.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return False
    return (status.get('state') == 'ready' and page.get('rebal_date') == expected.isoformat()
            and page.get('canonical_hash') == status.get('canonical_hash') and status.get('rebalance_date') == expected.isoformat()
            and signal.get('rebalance_date') == expected.isoformat()
            and status.get('canonical_hash') == fingerprint(signal))


def sync_ready_status(signal, validation, performance, *, path=None):
    """Keep an already-ready dated plan bound to its verified release."""
    from v5_engine.jsonio import validation_matches
    destination = Path(path) if path else STATUS_FILE
    try:
        status = json.loads(destination.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    verified = (status.get('state') == 'ready'
                and status.get('rebalance_date') == signal.get('rebalance_date')
                and signal.get('release_version')
                and performance.get('release_version') == signal.get('release_version')
                and validation.get('verdict') == 'PASS'
                and validation_matches(signal, validation, performance))
    if verified and status.get('canonical_hash') != fingerprint(signal):
        status = {**status, 'canonical_hash': fingerprint(signal),
                  'release_version': signal.get('release_version'),
                  'updated_at': dt.datetime.now(ZoneInfo('Asia/Taipei')).isoformat()}
        temporary = destination.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(destination)
    return status


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('state', choices=['running', 'retrying', 'ready', 'failed'])
    parser.add_argument('--stage', default='pipeline')
    args = parser.parse_args()
    write_status(args.state, stage=args.stage)


if __name__ == '__main__':
    main()
