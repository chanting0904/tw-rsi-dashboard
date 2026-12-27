from dataclasses import dataclass
from datetime import date
import math


@dataclass(frozen=True)
class StrategyConfig:
    start_capital: float = 100_000
    start_date: str = '2015-01-01'
    buy_fee: float = .000399
    sell_fee: float = .003399
    minimum_commission: float = 1.
    threshold: float = 1.0
    buffer: float = .05
    exposure_min: float = .90
    exposure_max: float = .95
    exposure_aim: float = .925
    max_hold_a: int = 15
    # V6：排名分數 = RSI20（前一交易日）的 EWM，span 天數。
    a_rank_span: int = 5
    a_retention_rank: int = 20
    cap_threshold: float = 6e5
    delisted_valuation: str = 'zero'
    # 營收加速加減碼的啟用期間 ((開始調倉日, 結束調倉日或 None), …)；空白＝純 V6。
    revenue_weight_periods: tuple = ()

    def __post_init__(self):
        if not math.isfinite(self.start_capital) or self.start_capital <= 0:
            raise ValueError('本金必須是有限的正數')
        if not (0 <= self.buy_fee < 1 and 0 <= self.sell_fee < 1):
            raise ValueError('Invalid modeled transaction fees')
        if (not math.isfinite(self.minimum_commission) or self.minimum_commission < 0
                or self.sell_fee < self.buy_fee):
            raise ValueError('Invalid minimum commission or sale tax')
        if not isinstance(self.a_rank_span, int) or self.a_rank_span < 1:
            raise ValueError('A ranking EWM span must be a positive integer')
        if not isinstance(self.a_retention_rank, int) or self.a_retention_rank < self.max_hold_a:
            raise ValueError('A retention rank must cover the entry rank limit')
        if self.delisted_valuation not in ('zero', 'last_quote'):
            raise ValueError('Unknown delisted asset valuation policy')
        ends = None
        for start, end in self.revenue_weight_periods:
            if date.fromisoformat(start) <= (ends or date.min) or (end is not None and date.fromisoformat(end) < date.fromisoformat(start)):
                raise ValueError('營收加速啟用期間必須依序且不重疊')
            ends = date.max if end is None else date.fromisoformat(end)


STRATEGY_COEFFICIENTS = (2.5, 1.0, .5)
# 正式計畫使用的啟用期間。2027-02-02 複審後使用者決定要換，才填 (('2027-02-12', None),)；
# 之後換回 V6 就補上結束日，不要刪掉，否則過去的比重會被改寫。
REVENUE_WEIGHT_PERIODS = ()


def rank_scores(r20s, config):
    """V6 ranking score; r20s already ends at the previous actual session."""
    span = config.a_rank_span
    return r20s.ewm(span=span, min_periods=span).mean()
