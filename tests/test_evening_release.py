import datetime as dt
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import check_and_run
import publish_gate
import recovery_check
from weekly_status import write_status


class EveningReleaseTests(unittest.TestCase):
    def mode(self, today, *, holidays=None, complete=False, public_ok=True, **options):
        holidays = holidays or set()
        execution = publish_gate.last_trading_day_of_week(today, holidays)
        signal = {'rebalance_date': execution.isoformat() if execution else None, 'actions': []}
        key = publish_gate.fingerprint(signal)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'output').mkdir()
            (root / 'output/latest_signals.json').write_text(json.dumps(signal))
            (root / 'output/weekly_status.json').write_text(json.dumps({
                'state': 'ready', 'rebalance_date': signal['rebalance_date'], 'canonical_hash': key}))
            with patch.object(recovery_check, 'ROOT', root), \
                 patch.object(recovery_check, 'load_holidays', return_value=holidays), \
                 patch.object(recovery_check, 'evaluate', return_value={'ok': complete}), \
                 patch.object(recovery_check, 'verify_public_index', side_effect=None if public_ok else RuntimeError('offline')):
                return recovery_check.recovery_mode(today, **options)[0]

    def test_thursday_evening_prepares_friday(self):
        self.assertEqual(self.mode(dt.date(2026, 10, 29), evening=True), 'full')

    def test_thursday_morning_only_updates_daily_prices(self):
        self.assertEqual(self.mode(dt.date(2026, 10, 29), daily=True), 'daily')

    def test_friday_reuses_completed_thursday_plan(self):
        self.assertEqual(self.mode(dt.date(2026, 10, 30), daily=True, complete=True), 'skip')

    def test_friday_only_repairs_publication_when_signal_exists(self):
        self.assertEqual(self.mode(dt.date(2026, 10, 30), daily=True, complete=True, public_ok=False), 'publish')

    def test_missing_evening_plan_is_computed_in_morning(self):
        self.assertEqual(self.mode(dt.date(2026, 10, 30), daily=True), 'full')

    def test_holiday_release_is_wednesday_for_thursday_execution(self):
        holidays = {'2026-10-09'}
        self.assertEqual(self.mode(dt.date(2026, 10, 7), holidays=holidays, evening=True), 'full')
        self.assertEqual(self.mode(dt.date(2026, 10, 8), holidays=holidays, evening=True), 'skip')

    def test_evening_run_delayed_past_midnight_still_publishes(self):
        # 週四 21:00 的排程被 GitHub 延到週五 04:22 才開始，仍要補發週五計畫。
        friday = dt.date(2026, 10, 30)
        self.assertEqual(self.mode(friday, evening=True, daily=True, now=dt.datetime(2026, 10, 30, 4, 22)), 'full')
        self.assertEqual(self.mode(friday, evening=True, now=dt.datetime(2026, 10, 30, 4, 50)), 'full')
        self.assertEqual(self.mode(friday, evening=True, complete=True, now=dt.datetime(2026, 10, 30, 4, 50)), 'skip')

    def test_delayed_wednesday_evening_run_does_not_publish_thursday_early(self):
        # 週三 21:45 的排程被延到週四 04:33，不可在週四收盤前提早發布。
        thursday = dt.date(2026, 10, 29)
        self.assertEqual(self.mode(thursday, evening=True, now=dt.datetime(2026, 10, 29, 4, 33)), 'skip')
        self.assertEqual(self.mode(thursday, evening=True, daily=True, now=dt.datetime(2026, 10, 29, 4, 33)), 'daily')

    def test_evening_run_delayed_past_noon_still_belongs_to_previous_evening(self):
        # 2026-12-09 21:45 的排程延到 12-10 12:39 才開始，當天未收盤，不可當成當晚發布。
        thursday, friday = dt.date(2026, 12, 10), dt.date(2026, 12, 11)
        for clock in ((12, 39), (19, 59)):
            self.assertEqual(self.mode(thursday, evening=True, now=dt.datetime(2026, 12, 10, *clock)), 'skip')
            self.assertEqual(self.mode(thursday, evening=True, daily=True, now=dt.datetime(2026, 12, 10, *clock)), 'daily')
        self.assertEqual(self.mode(thursday, evening=True, now=dt.datetime(2026, 12, 10, 21, 5)), 'full')
        self.assertEqual(self.mode(friday, evening=True, now=dt.datetime(2026, 12, 11, 12, 39)), 'full')

    def test_evening_release_starts_at_eight(self):
        # 主要發布為 20:00（雲端觸發 20:05）；每個晚間排程都要帶 --evening，只有第一個更新日常行情。
        thursday = dt.date(2026, 12, 17)
        for clock in ((20, 0), (20, 5)):
            self.assertEqual(self.mode(thursday, evening=True, daily=True, now=dt.datetime(2026, 12, 17, *clock)), 'full')
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/update_pages.yml').read_text(encoding='utf-8')
        self.assertIn("'0 12 * * 1-5') python recovery_check.py --evening --daily ;;", workflow)
        self.assertIn("'0 13 * * 1-5'|'45 13 * * 1-5') python recovery_check.py --evening ;;", workflow)
        for cron in ('0 12 * * 1-5', '0 13 * * 1-5', '45 13 * * 1-5'):
            self.assertIn(f"- cron: '{cron}'", workflow)

    def test_monday_only_week_is_released_on_previous_friday_evening(self):
        # 2027-02-01 該週只有週一開盤：週四晚上照常發布週五計畫，週五晚上提前發布週一計畫。
        holidays = {'2027-02-02', '2027-02-03', '2027-02-04', '2027-02-05'}
        thursday, friday, monday = dt.date(2027, 1, 28), dt.date(2027, 1, 29), dt.date(2027, 2, 1)
        self.assertEqual(publish_gate.plan_execution_day(thursday, holidays, now=dt.datetime(2027, 1, 28, 21)), friday)
        self.assertEqual(publish_gate.plan_execution_day(friday, holidays, now=dt.datetime(2027, 1, 29, 10)), friday)
        self.assertEqual(publish_gate.plan_execution_day(friday, holidays, now=dt.datetime(2027, 1, 29, 21)), monday)
        self.assertEqual(publish_gate.plan_execution_day(dt.date(2027, 1, 30), holidays, now=dt.datetime(2027, 1, 30, 9)), monday)
        self.assertEqual(self.mode(thursday, holidays=holidays, evening=True), 'full')
        self.assertEqual(self.mode(friday, holidays=holidays, evening=True), 'full')
        # 延到週六清晨才開始的週五晚間排程仍要補發週一計畫。
        self.assertEqual(self.mode(dt.date(2027, 1, 30), holidays=holidays, evening=True,
                                   now=dt.datetime(2027, 1, 30, 4, 30)), 'full')

    def test_delayed_morning_run_never_starts_next_weeks_plan(self):
        # 早上的排程常延到下午；2 點後流程已改看下週一，那份計畫要等收盤行情，由晚間排程處理。
        holidays = {'2027-02-02', '2027-02-03', '2027-02-04', '2027-02-05'}
        friday = dt.date(2027, 1, 29)
        for hour, minute in ((14, 15), (15, 40)):
            self.assertEqual(self.mode(friday, holidays=holidays, now=dt.datetime(2027, 1, 29, hour, minute)), 'skip')
        self.assertEqual(self.mode(friday, holidays=holidays, now=dt.datetime(2027, 1, 29, 10, 15)), 'full')
        self.assertEqual(self.mode(dt.date(2026, 12, 11), now=dt.datetime(2026, 12, 11, 14, 49)), 'full')

    def test_research_files_with_chinese_names_do_not_cancel_the_deployment(self):
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/update_pages.yml').read_text(encoding='utf-8')
        self.assertIn('core.quotepath=false diff --name-only HEAD origin/main', workflow)

    def test_normal_friday_evening_does_not_jump_to_next_week(self):
        friday = dt.date(2026, 12, 11)
        self.assertEqual(publish_gate.plan_execution_day(friday, set(), now=dt.datetime(2026, 12, 11, 21)), friday)
        self.assertEqual(self.mode(friday, evening=True), 'skip')

    def test_fully_closed_week_does_not_publish(self):
        holidays = {f'2026-10-{day}' for day in range(26, 31)}
        self.assertEqual(self.mode(dt.date(2026, 10, 29), holidays=holidays, evening=True), 'skip')

    def test_evening_status_uses_friday_date(self):
        thursday, friday = dt.date(2026, 10, 29), dt.date(2026, 10, 30)
        with tempfile.TemporaryDirectory() as folder:
            status = write_status('running', today=thursday, holidays=set(), path=Path(folder) / 'status.json')
            self.assertEqual(status['rebalance_date'], friday.isoformat())

    def test_engine_receives_execution_day_instead_of_evening_day(self):
        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 10, 29, 21, 45, tzinfo=tz)

        with tempfile.TemporaryDirectory() as folder, \
             patch.object(check_and_run, 'ROOT', folder), \
             patch.object(check_and_run, 'HOLS', set()), \
             patch.object(check_and_run, 'FORCE', False), \
             patch.object(check_and_run.datetime, 'datetime', Clock), \
             patch.object(check_and_run.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as run, \
             patch('publish_gate.evaluate', return_value={'ok': True, 'rebalance_date': '2026-10-30', 'canonical_hash': 'fixture'}), \
             patch('weekly_status.write_status'):
            with self.assertRaises(SystemExit) as end:
                check_and_run.main()
            self.assertEqual(end.exception.code, 0)
            self.assertEqual(run.call_args_list[0].args[0][-2:], ['--live-rebalance', '2026-10-30'])

    def test_staged_engine_receives_published_holdings_checkpoints(self):
        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 11, 5, 21, 0, tzinfo=tz)

        seen = []

        def engine(command, env=None, **_):
            if env and 'V5_OUTPUT_DIR' in env:
                seen.append((Path(env['V5_OUTPUT_DIR']) / 'live_checkpoints/2026-10-30.json').exists())
            return SimpleNamespace(returncode=0)

        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'output/live_checkpoints').mkdir(parents=True)
            (Path(folder) / 'output/live_checkpoints/2026-10-30.json').write_text('{}')
            with patch.object(check_and_run, 'ROOT', folder), \
                 patch.object(check_and_run, 'HOLS', set()), \
                 patch.object(check_and_run, 'FORCE', False), \
                 patch.object(check_and_run.datetime, 'datetime', Clock), \
                 patch.object(check_and_run.subprocess, 'run', side_effect=engine), \
                 patch('publish_gate.evaluate', return_value={'ok': True, 'rebalance_date': '2026-11-06', 'canonical_hash': 'fixture'}), \
                 patch('weekly_status.write_status'):
                with self.assertRaises(SystemExit):
                    check_and_run.main()
        self.assertEqual(seen, [True])

    LUNAR = {'2027-02-02', '2027-02-03', '2027-02-04', '2027-02-05'}

    def test_postponed_plan_is_executed_as_published_not_recomputed(self):
        def run_at(now, closures):
            class Clock(dt.datetime):
                @classmethod
                def now(cls, tz=None):
                    return now.replace(tzinfo=tz)
            Clock.__name__ = 'datetime'
            with tempfile.TemporaryDirectory() as folder, patch.object(check_and_run, 'ROOT', folder), \
                 patch.object(check_and_run, 'HOLS', self.LUNAR), patch.object(check_and_run, 'FORCE', False), \
                 patch.object(check_and_run.datetime, 'datetime', Clock), patch.dict('os.environ', {'REQUIRE_PLAN': '1'}), \
                 patch.object(check_and_run.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as run, \
                 patch('publish_gate.confirmed_closures', return_value=closures), \
                 patch('publish_gate.evaluate', return_value={'ok': True, 'rebalance_date': '', 'canonical_hash': 'fixture'}), \
                 patch('weekly_status.write_status'):
                try:
                    check_and_run.main()
                except SystemExit as end:
                    self.assertEqual(end.code, 0)
                return run.call_count
        for now in (dt.datetime(2027, 1, 29, 20, 6), dt.datetime(2027, 1, 30, 4), dt.datetime(2027, 2, 1, 6, 30)):
            self.assertEqual(run_at(now, {'2027-01-29'}), 0)      # 調倉日停市：照原計畫延後
            self.assertGreater(run_at(now, set()), 0)
        self.assertGreater(run_at(dt.datetime(2027, 1, 28, 20, 6), {'2027-01-28'}), 0)   # 週四停市：週五計畫照常產生

    def weekly_run(self, day, *, require='0'):
        class Clock(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(day.year, day.month, day.day, 2, 0, tzinfo=tz)

        with tempfile.TemporaryDirectory() as folder, \
             patch.object(check_and_run, 'ROOT', folder), \
             patch.object(check_and_run, 'HOLS', self.LUNAR), \
             patch.object(check_and_run, 'FORCE', False), \
             patch.dict('os.environ', {'REQUIRE_PLAN': require}), \
             patch.object(check_and_run.datetime, 'datetime', Clock), \
             patch.object(check_and_run.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as run, \
             patch('publish_gate.evaluate', return_value={'ok': True, 'rebalance_date': '', 'canonical_hash': 'fixture'}), \
             patch('weekly_status.write_status'):
            try:
                check_and_run.main()
                code = None
            except SystemExit as end:
                code = end.code
            return code, (run.call_args_list[0].args[0][-1] if run.call_args_list else None)

    def test_weekend_can_recover_the_monday_only_week(self):
        # 週五晚上沒發布成功時，1/30（六）、1/31（日）都要能補做 2/1（一）的計畫，不可空跑後顯示成功。
        for day in (dt.date(2027, 1, 30), dt.date(2027, 1, 31), dt.date(2027, 2, 1)):
            self.assertEqual(self.weekly_run(day, require='1'), (0, '2027-02-01'))
            with tempfile.TemporaryDirectory() as folder:
                status = write_status('running', today=day, holidays=self.LUNAR, path=Path(folder) / 'status.json')
                self.assertEqual(status['rebalance_date'], '2027-02-01')

    def test_ordinary_saturday_is_still_skipped(self):
        self.assertEqual(self.weekly_run(dt.date(2027, 1, 9)), (None, None))
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(write_status('running', today=dt.date(2027, 1, 9), holidays=self.LUNAR, path=Path(folder) / 'status.json'))

    def test_required_plan_that_is_skipped_fails_loudly(self):
        self.assertEqual(self.weekly_run(dt.date(2027, 1, 9), require='1'), (4, None))
        workflow = (Path(__file__).resolve().parents[1] / '.github/workflows/update_pages.yml').read_text(encoding='utf-8')
        self.assertIn("REQUIRE_PLAN: ${{ steps.recovery.outputs.mode == 'full' && '1' || '0' }}", workflow)


if __name__ == '__main__':
    unittest.main()
