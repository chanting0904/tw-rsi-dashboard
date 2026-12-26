"""Continue the issued model from an immutable, verified upgrade snapshot."""
import copy
import json
import subprocess
from pathlib import Path
import pandas as pd
from version import STRATEGY_VERSION, SUPPORTED_STRATEGY_VERSIONS
from .jsonio import document_digest, clean_json


def load_checkpoint(root, output_dir, before):
    seed = load_seed(root)
    paths = sorted((Path(output_dir)/'live_checkpoints').glob('*.json'))
    paths = [p for p in paths if p.stem < str(pd.Timestamp(before).date())]
    if not paths:
        return seed
    checkpoint = json.loads(paths[-1].read_text(encoding='utf-8'))
    digest = checkpoint.pop('checkpoint_digest', None)
    if digest != document_digest(checkpoint) or checkpoint['date'] != paths[-1].stem:
        raise ValueError('已發布持股快照損壞，停止產生計畫')
    previous = checkpoint['previous_signal']
    if (checkpoint['previous_signal_digest'] != document_digest(previous)
            or previous['rebalance_date'] != checkpoint['date']):
        raise ValueError('已發布持股快照與訊號不一致')
    return checkpoint


def checkpoint_document(result, signal, seed):
    state = result['closing_state']
    if state['date'] != signal['rebalance_date']:
        raise ValueError('持股快照必須對應調倉當日')
    # from_strategy 記錄上一份持股快照是由哪一版策略產生（V5→V6 升版時即為 V5）。
    checkpoint = dict(schema=1, strategy_version=STRATEGY_VERSION, from_strategy=seed.get('strategy_version', 'V5'),
        from_release=signal['release_version'], effective_date=str((pd.Timestamp(state['date'])+pd.Timedelta(days=1)).date()),
        capital_basis=signal['capital_basis'], previous_signal=signal,
        previous_signal_digest=document_digest(signal), parent_digest=seed['previous_signal_digest'], **state)
    checkpoint['checkpoint_digest'] = document_digest(checkpoint)
    return checkpoint


def check_predecessor(output_dir, seed, before):
    candidates = []
    for name in ['latest_signals.json', 'previous_capital_signal.json']:
        path = Path(output_dir)/name
        if path.exists():
            value = json.loads(path.read_text(encoding='utf-8'))
            if value['rebalance_date'] < str(pd.Timestamp(before).date()):
                candidates.append(value)
    if candidates:
        previous = max(candidates, key=lambda x: x['rebalance_date'])
        if document_digest(previous) != seed['previous_signal_digest']:
            raise ValueError('上週已發布計畫缺少相符持股快照，停止重新建立不同持股')


def validate_published_carry(previous, current):
    quotes = {a['stock_code']:dict(price=a['price'],
        tradable=a.get('trading_status', 'TRADABLE') in ('TRADABLE', 'OUTSIDE_TARGET'),
        buyable=a.get('buy_allowed', True), sellable=a.get('sell_allowed', True)) for a in current['actions']}
    args = dict(previous=previous, current=current, previousCapital=100000, capital=100000, quotes=quotes)
    process = subprocess.run(['node', str(Path(__file__).with_name('guarded_bridge.cjs'))],
        input=json.dumps(clean_json(args))+'\n', capture_output=True, text=True, encoding='utf-8', check=True, timeout=30)
    reply = json.loads(process.stdout)
    if not reply['ok']:
        raise ValueError('已發布持股承接驗證失敗：'+reply['error'])


def events_after_seed(events, seed, closure_moves):
    """調倉日臨時休市、計畫順延成交：原計畫已算過的換股與股利，順延後第一個交易日不可再算一次。"""
    day = pd.Timestamp(seed['date'])
    sessions = [actual for actual, planned in (closure_moves or {}).items() if pd.Timestamp(planned) == day]
    applied = {str(a['stock_code']) for a in seed.get('previous_signal', {}).get('actions', []) if a.get('price_kind') == 'EX_RIGHTS_REFERENCE'}
    if not events or not sessions or not applied:
        return events
    result = dict(events)
    for actual in map(pd.Timestamp, sessions):
        if actual in result:
            result[actual] = {code: item for code, item in result[actual].items() if code not in applied}
    return result


def check_seed_actions(events, seed):
    """快照日當天的減資、面額變更或配股，若在前一晚還不知道，計畫就沒有換股；下週從隔天算起，永遠補不回來，必須停下來。"""
    day = pd.Timestamp(seed['date'])
    applied = {str(a['stock_code']) for a in seed.get('previous_signal', {}).get('actions', []) if a.get('price_kind') == 'EX_RIGHTS_REFERENCE'}
    missed = [code for code, item in (events or {}).get(day, {}).items()
              if code in seed['positions'] and code not in applied and seed['positions'][code].get('shares', 0) > 0
              and pd.Timestamp(seed['positions'][code]['entry_d']) < day
              and not (item.get('kind') == 'STOCK_DIVIDEND' and seed['positions'][code].get('locked_shares', 0) >= seed['positions'][code]['shares'])
              and ('unresolved_factor' in item or abs(float(item.get('ratio', 1.)) - 1) > 1e-8)]
    if missed:
        raise ValueError(f"上週持股在 {day.date()} 有換股或配股，但當時的計畫沒有算到，停止產生計畫：{'、'.join(sorted(missed))}")


def load_seed(root):
    path=Path(root)/'live_model_seed.json'
    if not path.exists():
        return None
    seed=json.loads(path.read_text(encoding='utf-8'))
    if seed.get('schema')!=1 or seed.get('strategy_version') not in SUPPORTED_STRATEGY_VERSIONS:
        raise ValueError('Unsupported live model seed')
    previous=seed['previous_signal']
    if previous['rebalance_date']!=seed['date'] or document_digest(previous)!=seed['previous_signal_digest']:
        raise ValueError('Live predecessor does not match seed digest')
    if not pd.Timestamp(seed['date'])<pd.Timestamp(seed['effective_date']):
        raise ValueError('Invalid live model activation date')
    return seed


def restore_seed(seed,ledger):
    positions=copy.deepcopy(seed['positions'])
    for pos in positions.values():
        pos['entry_d']=pd.Timestamp(pos['entry_d'])
        if not 0<=pos.get('locked_shares',0)<=pos['shares'] or int(pos['shares'])!=pos['shares']:
            raise ValueError('Invalid opening model shares')
    ledger.receivables=copy.deepcopy(seed['receivables'])
    for row in ledger.receivables:
        for key in ('payment','known_on','accrued'):
            if row.get(key) is not None:row[key]=pd.Timestamp(row[key])
        # 種子內無發放日的舊應收沒有記錄權益日，從種子日起算推定入帳日。
        if row.get('payment') is None and row.get('accrued') is None:row['accrued']=pd.Timestamp(seed['date'])
    ledger.pending=copy.deepcopy(seed['pending'])
    for row in ledger.pending:row['ex_date']=pd.Timestamp(row['ex_date'])
    for code,pos in positions.items():
        locked=sum(row['shares'] for row in ledger.pending if row['code']==code)
        if locked!=pos.get('locked_shares',0):raise ValueError('Opening locked stock rights do not reconcile')
    records=[dict(date=pd.Timestamp(seed['date']),code=code,pool=pos['pool'],side='SEED',price=pos['avg'],
                  shares=pos['shares'],amount=pos['shares']*pos['avg'],rank=None,reason='MODEL_MIGRATION_SEED',
                  full=False,is_new=False,commission=0.,tax=0.,fee=0.) for code,pos in positions.items() if pos['shares']]
    return positions,float(seed['cash']),records
