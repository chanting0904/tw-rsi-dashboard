# -*- coding: utf-8 -*-
"""最後交易日前一交易日20:00起產生計畫，最後交易日早上僅補做未完成部分。
（週五休市 → 週三晚間產生週四計畫，與回測 w5_close 一致）。
FORCE_FULL=1 可手動強制（workflow_dispatch full 用）。"""
import datetime, os, subprocess, sys
import shutil
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo
from publish_gate import load_holidays, plan_execution_day

ROOT = os.path.dirname(os.path.abspath(__file__))
FORCE = os.environ.get("FORCE_FULL") == "1"


HOLS = load_holidays()


def trading(d):
    return d.weekday() < 5 and d.strftime("%Y-%m-%d") not in HOLS


def require_plan():
    """核對程式已判定要補跑計畫卻被略過時，必須以失敗結束並告警，不能顯示成功。"""
    if os.environ.get("REQUIRE_PLAN") == "1":
        print("[error] 應補做本次調倉計畫，但日期判斷略過了")
        sys.exit(4)


def main():
    now = datetime.datetime.now(ZoneInfo("Asia/Taipei"))
    today = now.date()
    from publish_gate import confirmed_closures, last_trading_day_of_week, prev_trading_day_str
    execution_day = plan_execution_day(today, HOLS, now=now)
    if execution_day is None:
        print("[skip] 本週完全休市，不建立調倉計畫")
        require_plan()
        return
    basis_day = datetime.date.fromisoformat(prev_trading_day_str(execution_day, HOLS))
    if basis_day.isoformat() in confirmed_closures() and basis_day == last_trading_day_of_week(basis_day, HOLS):
        # 上一個調倉日臨時休市、那份計畫要延到這一天執行：照原計畫下單，不可重算（重算會把沒成交的單當成已成交）。
        print(f"[skip] {basis_day} 臨時休市，原計畫延到 {execution_day} 執行，不重新計算")
        return
    # 兩天之間只會是休市日（例如 2027-01-30～31 補做 02-01 的計畫），也要能補跑。
    if FORCE or basis_day <= today <= execution_day:
        print(f"[full] {today} 產生 {execution_day} 調倉計畫，資料基準 {basis_day}")
        # [V5] GitHub Actions 唯一來源：先由正式引擎產生 canonical（選股邏輯/參數不變）。
        #      validation 失敗 → v5_canonical 自身 exit(1)，這裡接住並中止、不發布。
        from publish_gate import evaluate
        with tempfile.TemporaryDirectory(prefix="v5-stage-", dir=ROOT) as temp:
            staged = Path(temp) / "output"
            staged.mkdir()
            for name in ("baseline.json", "regression_history.json", "latest_signals.json", "previous_capital_signal.json"):
                source = Path(ROOT) / "output" / name
                if source.exists():
                    shutil.copy2(source, staged / name)
            if (Path(ROOT)/'output/history').exists():
                shutil.copytree(Path(ROOT)/'output/history',staged/'history',dirs_exist_ok=True)
            # 上週已發布的持股快照必須一起帶入，否則會誤判上週持股不符而停止產生計畫。
            if (Path(ROOT)/'output/live_checkpoints').exists():
                shutil.copytree(Path(ROOT)/'output/live_checkpoints',staged/'live_checkpoints',dirs_exist_ok=True)
            env = dict(os.environ, V5_OUTPUT_DIR=str(staged))
            r0 = subprocess.run([sys.executable, os.path.join(ROOT, "v5_canonical.py"),
                                 "--live-rebalance", execution_day.isoformat()], env=env)
            if r0.returncode != 0:
                sys.exit(3)
            gate = evaluate(force=FORCE, output_dir=str(staged), notify=False)
            if not gate["ok"]:
                print("[gate] FAIL：", gate["reason"])
                sys.exit(2)
            published = Path(ROOT) / "output"
            shutil.copytree(staged, published, dirs_exist_ok=True)
            # Drop old partial-week previews from the generated history only.
            names = {path.name for path in (staged / "history").glob("*.json")}
            for path in (published / "history").glob("*.json"):
                if path.name not in names:
                    path.unlink()
        print(f"[gate] PASS rebalance={gate['rebalance_date']} hash={gate['canonical_hash']}")
        from weekly_status import write_status
        write_status('ready')
        r = subprocess.run([sys.executable, os.path.join(ROOT, "update_data.py")])
        sys.exit(r.returncode)
    else:
        print(f"[skip] {today} 非本週訊號日或最後交易日（{today.strftime('%A')}），本日不選股")
        require_plan()


if __name__ == "__main__":
    main()
