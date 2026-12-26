import datetime as dt
import json
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from retry_runner import run_with_retries, save_reason
from weekly_status import write_status


class RetryTests(unittest.TestCase):
    def test_first_success_has_no_sleep(self):
        run, sleep, report = Mock(return_value=SimpleNamespace(returncode=0)), Mock(), Mock()
        self.assertEqual(run_with_retries(['offline'], run=run, sleep=sleep, report=report), 0)
        sleep.assert_not_called()
        report.assert_not_called()

    def test_transient_failure_recovers_on_third_attempt(self):
        run = Mock(side_effect=[SimpleNamespace(returncode=n) for n in [3, 3, 0]])
        sleep, report = Mock(), Mock()
        self.assertEqual(run_with_retries(['offline'], weekly=True, run=run, sleep=sleep, report=report), 0)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [60, 180])
        self.assertNotIn('failed', [c.args[0] for c in report.call_args_list])

    def test_persistent_failure_returns_failure_and_stops(self):
        run, sleep, report = Mock(return_value=SimpleNamespace(returncode=2)), Mock(), Mock()
        self.assertEqual(run_with_retries(['offline'], weekly=True, run=run, sleep=sleep, report=report), 2)
        self.assertEqual(run.call_count, 3)
        self.assertEqual(report.call_args.args[0], 'failed')

    def test_final_error_line_is_kept_for_the_alert(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'last_error.txt'
            save_reason('Traceback (most recent call last):\n  File "x"\nValueError: 公司行動缺少有效參考價：4207\n', path)
            self.assertEqual(path.read_text(encoding='utf-8'), 'ValueError: 公司行動缺少有效參考價：4207')
            save_reason(None, Path(folder) / 'none.txt')
            self.assertFalse((Path(folder) / 'none.txt').exists())

    def test_midweek_failure_does_not_write_weekly_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'status.json'
            self.assertIsNone(write_status('failed', today=dt.date(2026, 10, 14), path=path, holidays=set()))
            self.assertFalse(path.exists())

    def test_failure_after_publication_keeps_the_usable_plan(self):
        from publish_gate import fingerprint
        day, later = dt.date(2026, 10, 15), dt.date(2026, 10, 16)
        signal = {'rebalance_date': '2026-10-16', 'actions': []}
        ready = {'state': 'ready', 'rebalance_date': '2026-10-16', 'canonical_hash': fingerprint(signal)}
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'output'
            output.mkdir()
            path = output / 'weekly_status.json'
            page = lambda day, code: (Path(folder) / 'index.html').write_text(
                'const DATA = ' + json.dumps({'rebal_date': day, 'canonical_hash': code}) + ';', encoding='utf-8')
            page('2026-10-16', ready['canonical_hash'])
            (output / 'latest_signals.json').write_text(json.dumps(signal), encoding='utf-8')
            for today in (day, later):
                for state in ('running', 'retrying', 'failed'):
                    path.write_text(json.dumps(ready), encoding='utf-8')
                    self.assertIsNone(write_status(state, today=today, path=path, holidays=set()))
                    self.assertEqual(json.loads(path.read_text(encoding='utf-8')), ready)
            # 上一期的完成狀態、或計畫內容與狀態不符時，仍要如實標示失敗。
            for stale in ({**ready, 'rebalance_date': '2026-10-08'}, {**ready, 'canonical_hash': 'other'}, {**ready, 'state': 'running'}):
                path.write_text(json.dumps(stale), encoding='utf-8')
                self.assertEqual(write_status('failed', today=later, path=path, holidays=set())['state'], 'failed')

            # 訊號算好、但網頁重建失敗：頁面仍是上一期，不可留下「已完成」。
            page('2026-10-08', 'previous')
            for state in ('retrying', 'failed'):
                path.write_text(json.dumps(ready), encoding='utf-8')
                self.assertEqual(write_status(state, today=later, path=path, holidays=set())['state'], state)

    def test_plan_step_times_out_before_the_whole_job(self):
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/update_pages.yml').read_text(encoding='utf-8')
        job = int(re.search(r'runs-on: ubuntu-latest\s+timeout-minutes: (\d+)', workflow).group(1))
        step = int(re.search(r"timeout-minutes: (\d+)[^\n]*\n\s+env:\n\s+FORCE_FULL", workflow).group(1))
        self.assertLess(step, job - 10)

    def test_public_state_does_not_leak_error_or_credentials(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'status.json'
            write_status('failed', today=dt.date(2026, 10, 16), path=path, holidays=set())
            data = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(data['rebalance_date'], '2026-10-16')
            self.assertEqual(data['state'], 'failed')
            self.assertNotIn('error', data)


if __name__ == '__main__':
    unittest.main()
