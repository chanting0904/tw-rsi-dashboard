import unittest
from test_accounting import sample_context
from v5_engine.simulation import run
from v5_engine.canonical import canonical_for

class GuardedModelTests(unittest.TestCase):
    def test_retained_stock_does_not_create_new_buy_limit_warning(self):
        ctx=sample_context();result=run(ctx);plan=result['weekly_plans'][-1]
        plan['blocked_limitup_targets']=1
        plan['reference_blocked_limitup_targets']=0
        signal=canonical_for(ctx,plan,result['trades_df'],'test')
        self.assertFalse(any('新目標股漲停' in w for w in signal['warnings']))
        self.assertEqual(signal['execution_policy'],'guarded_weekly_capital_v1')

    def test_unfunded_names_are_published_in_rank_order_outside_the_actions(self):
        ctx=sample_context();result=run(ctx);plan=result['weekly_plans'][-1]
        self.assertIn('unfunded_targets',plan)
        plan['unfunded_targets']=[dict(stock_code='5353',stock_name='台林',rank=5),dict(stock_code='5388',stock_name='中磊',rank=2)]
        signal=canonical_for(ctx,plan,result['trades_df'],'test')
        self.assertEqual([t['stock_code'] for t in signal['unfunded_targets']],['5388','5353'])
        self.assertFalse({'5388','5353'} & {a['stock_code'] for a in signal['actions']})
        plan.pop('unfunded_targets')
        self.assertEqual(canonical_for(ctx,plan,result['trades_df'],'test')['unfunded_targets'],[])
