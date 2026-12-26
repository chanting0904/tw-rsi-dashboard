"""Pure cash/share simulation; no authentication or file writes on import."""
import copy
import pandas as pd
from .execution import execute_week
from .performance import summarize_simulation
from .config import STRATEGY_COEFFICIENTS


def run_reference(ctx, weekday=5, mode='close', coefs=STRATEGY_COEFFICIENTS, start=None, end=None, record=True, executor=None, seed=None,
                  monthly_contribution=0.0):
    """monthly_contribution：研究用，每月第一個交易日把這筆現金加進帳戶（下次調倉才買進）；正式流程為 0。"""
    if mode not in ('close', 'open'):
        raise ValueError('Unsupported execution mode')
    from .live_actions import prepare_live_actions
    prepare_live_actions(ctx)
    dates = ctx.pick_days(weekday)
    if ctx.live_day is not None:dates=dates[dates<=ctx.live_day]
    dates = dates[dates >= pd.Timestamp(ctx.config.start_date)]
    first_day = pd.Timestamp(seed['date']) if seed is not None else pd.Timestamp(start or ctx.config.start_date)
    dates = dates[dates >= first_day]
    if seed is not None and ctx.closure_moves:
        # 原定調倉日臨時休市而延後成交時，已發布快照即代表該週計畫，不再重算延後的那一天。
        dates = dates[[not (day in ctx.closure_moves and ctx.closure_moves[day] <= first_day) for day in dates]]
    if end is not None:
        dates = dates[dates <= pd.Timestamp(end)]
    price_frame = ctx.open_ if mode == 'open' else ctx.close
    adjusted = ctx.adjusted_close if ctx.adjusted_close is not None else price_frame
    from .valuation import prepare_valuation
    ctx.valuation_close = prepare_valuation(ctx, price_frame)
    from .price_limits import limit_flags
    limit_up, limit_dn = limit_flags(price_frame, adjusted)
    cash, positions = float(ctx.config.start_capital), {}
    nav_hist, trades, plans = [], [], []
    from .corporate_actions import CorporateLedger
    events = ctx.corporate_events
    if seed is not None:
        from .live_model import events_after_seed
        events = events_after_seed(events, seed, ctx.closure_moves)
    ledger = CorporateLedger(events, getattr(ctx,'share_delivery_events',None))
    if seed is not None:
        from .live_model import restore_seed
        positions,cash,trades=restore_seed(seed,ledger)
        opening_prices = pd.Series(seed['valuation_prices']) if 'valuation_prices' in seed else ctx.valuation_close.loc[first_day]
        pending=ledger.pending_assets(first_day,positions,opening_prices,known_through=first_day)
        reserve=ledger.value+sum(asset['book_value'] for asset in pending)
        stocks=sum((pos['shares']-pos.get('locked_shares',0))*float(opening_prices[c])
                   for c,pos in positions.items() if pd.notna(opening_prices[c]) and opening_prices[c]>0)
        if abs(cash+stocks+reserve-seed['nav'])>1e-5:raise ValueError('Opening V4 model NAV does not reconcile')
        nav_hist.append(dict(date=first_day,nav=seed['nav'],cash=cash,stocks=stocks,receivables=reserve,
                             pending_stock_value=sum(asset['book_value'] for asset in pending)))
    sessions = ctx.close.index[ctx.close.index > first_day] if seed is not None else ctx.close.index[ctx.close.index >= first_day]
    if ctx.live_day is not None:sessions=sessions[sessions<=ctx.live_day]
    if end is not None:
        sessions = sessions[sessions <= pd.Timestamp(end)]
    rebalance_days = set(dates)
    previous_month = None
    for day in sessions:
        added = 0.0
        if monthly_contribution and previous_month is not None and (day.year, day.month) != previous_month:
            added = float(monthly_contribution)
            cash += added
        previous_month = (day.year, day.month)
        if ctx.live_day is None or day <= ctx.signal_day:
            cash, corporate_records = ledger.advance(day, positions, cash, ctx.close.loc[day])
            trades.extend(corporate_records)
        else:
            unknown=set(ctx.live_action_unverified)&set(positions)
            if unknown:
                raise ValueError('持股除權息公告日期未核實，停止產生計畫：'+','.join(sorted(unknown)))
            cash,corporate_records=ledger.advance(day,positions,cash,ctx.close.loc[day],
                day_events=ctx.live_action_events,known_through=ctx.signal_day)
            trades.extend(corporate_records)
        marks = ctx.valuation_close.loc[day]
        pending = ledger.pending_assets(day, positions, marks, known_through=ctx.signal_day if ctx.live_day is not None and day>ctx.signal_day else day)
        ctx.share_entitlements = pending
        ctx.receivable_total = ledger.value+sum(asset['book_value'] for asset in pending)
        if day in rebalance_days and day in ctx.targetA.index:
            cash, fills, plan = (executor or execute_week)(ctx, positions, cash, day, mode, coefs, limit_up, limit_dn, record)
            trades.extend(fills)
            if plan is not None:
                plans.append(plan)
        prices = ctx.valuation_close.loc[day]
        market_value = sum((pos['shares']-pos.get('locked_shares',0)) * float(prices[code]) for code, pos in positions.items()
                           if pd.notna(prices[code]) and float(prices[code]) > 0)
        nav_hist.append({'date': day, 'nav': cash + market_value + ctx.receivable_total,
                         'cash': cash, 'stocks': market_value, 'receivables': ctx.receivable_total,
                         'pending_stock_value': sum(asset['book_value'] for asset in pending),
                         **({'contribution': added} if added else {})})
    if not nav_hist:
        raise ValueError('沒有可模擬的已完成交易週')
    summary_config=ctx.config
    if seed is not None:
        from dataclasses import replace
        summary_config=replace(ctx.config,start_capital=float(seed['nav']),start_date=seed['date'])
    result = summarize_simulation(nav_hist, trades, ctx.close, summary_config, weekday, mode, coefs, start, end)
    result['weekly_plans'] = plans
    result['corporate_action_audit'] = ledger.audit
    result['receivables'] = ledger.receivables
    result['pending_assets'] = ctx.share_entitlements
    result['closing_state'] = dict(date=str(sessions[-1].date()), nav=nav_hist[-1]['nav'], cash=cash,
        positions=copy.deepcopy(positions), receivables=copy.deepcopy(ledger.receivables), pending=copy.deepcopy(ledger.pending),
        valuation_prices={code:float(ctx.valuation_close.at[sessions[-1],code]) for code in positions})
    return result


def run(ctx, weekday=5, mode='close', coefs=STRATEGY_COEFFICIENTS, start=None, end=None, record=True, *, reference=None,
        monthly_contribution=0.0):
    """Use the same guarded share planner as Web/TG, with actual market blocks."""
    from .guarded_execution import GuardedExecution
    if reference is None:
        reference = run_reference(ctx, weekday, mode, coefs, start, end, True, monthly_contribution=monthly_contribution)
    with GuardedExecution(ctx, reference) as executor:
        result = run_reference(ctx, weekday, mode, coefs, start, end, record, executor,
                               monthly_contribution=monthly_contribution)
    result['execution_policy'] = 'guarded_weekly_capital_v1'
    return result


def run_seeded(ctx,seed,weekday=5,mode='close',coefs=STRATEGY_COEFFICIENTS,end=None,*,reference=None):
    from .guarded_execution import GuardedExecution
    from .live_model import check_seed_actions
    check_seed_actions(ctx.corporate_events,seed)
    if reference is None:
        reference=run_reference(ctx,weekday,mode,coefs,end=end)
    with GuardedExecution(ctx,reference,seed=seed) as executor:
        result=run_reference(ctx,weekday,mode,coefs,end=end,executor=executor,seed=seed)
    result['execution_policy']='guarded_weekly_capital_v1'
    result['live_model_origin']=dict(from_strategy=seed['from_strategy'],seed_date=seed['date'],effective_date=seed['effective_date'],previous_signal_digest=seed['previous_signal_digest'],reference_policy='full_history_v6')
    return result
