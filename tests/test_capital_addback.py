"""減資停牌補算：換股比例、退款與顯示條件。"""
import sqlite3
import tempfile
import unittest
from pathlib import Path

from v5_engine.capital_addback import addback_items, official_reductions

EVENT = {'6108': dict(resume_date='2026-12-18', reason='退還股款', before=33.6, reference=43.71)}


def signal(day, basis, shares, quote='2026-12-09'):
    return dict(rebalance_date=day, price_basis_date=basis, actions=[
        dict(stock_code='6108', stock_name='競國', current_shares=shares, post_shares=shares, price_date=quote)])


class CapitalAddbackTests(unittest.TestCase):
    def test_resume_day_plan_offers_new_shares_and_refund(self):
        item, = addback_items(signal('2026-12-18', '2026-12-17', 27263), signal('2026-12-11', '2026-12-10', 38948), EVENT)
        self.assertEqual((item['ratio'], item['refund'], item['reference']), (.7, 3., 43.71))

    def test_week_before_resumption_is_also_covered(self):
        previous = signal('2026-12-04', '2026-12-03', 38948, '2026-12-03')
        self.assertEqual(len(addback_items(signal('2026-12-11', '2026-12-10', 38948), previous, EVENT)), 1)

    def test_not_shown_when_trading_resumed_unheld_or_ratio_disagrees(self):
        previous = signal('2026-12-11', '2026-12-10', 38948)
        self.assertEqual(addback_items(signal('2026-12-25', '2026-12-24', 27263, '2026-12-24'), previous, EVENT), [])
        self.assertEqual(addback_items(signal('2026-12-18', '2026-12-17', 27263), dict(actions=[]), EVENT), [])
        self.assertEqual(addback_items(signal('2026-12-18', '2026-12-17', 30000), previous, EVENT), [])
        # 尚未停牌、仍有基準日收盤價：App 仍會計入，不可重複加。
        self.assertEqual(addback_items(signal('2026-12-18', '2026-12-17', 27263, '2026-12-17'), previous, EVENT), [])

    def test_loss_reduction_has_no_refund(self):
        event = {'6108': dict(resume_date='2026-12-18', reason='彌補虧損', before=7.0, reference=10.0)}
        item, = addback_items(signal('2026-12-18', '2026-12-17', 700), signal('2026-12-11', '2026-12-10', 1000), event)
        self.assertEqual((item['ratio'], item['refund']), (.7, 0.))

    def test_split_during_suspension_uses_the_exact_exchange_rate(self):
        event = {'6108': dict(resume_date='2026-12-18', reason='面額變更', before=145.5, reference=36.38)}
        item, = addback_items(signal('2026-12-18', '2026-12-17', 4000), signal('2026-12-11', '2026-12-10', 1000), event)
        self.assertEqual((item['ratio'], item['refund']), (4., 0.))
        event['6108'].update(reason='彌補虧損', before=7.0, reference=10.0)
        self.assertEqual(len(addback_items(signal('2026-12-18', '2026-12-17', 16), signal('2026-12-11', '2026-12-10', 23), event)), 1)   # 23×0.7 捨去

    def test_official_database_is_read_and_optional(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(official_reductions(folder, '2026-12-18'), {})
            (Path(folder) / 'local_db').mkdir()
            database = sqlite3.connect(Path(folder) / 'local_db/official.sqlite3')
            database.execute('CREATE TABLE values_by_date(dataset,day,code,value,source)')
            for name, value in (('減資原因', '退還股款'), ('停止買賣前收盤價格', 33.6), ('恢復買賣參考價', 43.71)):
                database.execute('INSERT INTO values_by_date VALUES(?,?,?,?,?)', ('capital_reduction_tse:' + name, '2026-12-18', '6108', value, 'x'))
            database.commit()
            database.close()
            self.assertEqual(official_reductions(folder, '2026-12-18'), EVENT)
            self.assertEqual(official_reductions(folder, '2026-12-19'), {})


if __name__ == '__main__':
    unittest.main()
