# -*- coding: utf-8 -*-
"""資料庫存放在 GitHub Release（local-db），不進 git 歷史。

    python db_release.py download   # 下載全部資料庫到 local_db/（雲端每次執行前；本機要同步時也可用）
    python db_release.py upload     # 只上傳這次有變動的檔案
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB = ROOT / "local_db"
TAG = "local-db"
MANIFEST = DB / ".release_manifest.json"
STAGED = ".new"
REQUIRED = {"amount.feather", "basic_info.feather", "capital.feather", "close.feather", "roe.feather",
            "volume.feather", "history_prices.sqlite3", "history_reference.sqlite3", "official.sqlite3"}


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as source:
        for block in iter(lambda: source.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def files():
    return sorted(p for p in DB.iterdir() if p.is_file() and p.suffix in (".feather", ".sqlite3"))


def replace_asset(path):
    """先用備份名稱傳完，再換掉舊檔。gh 的 --clobber 是先刪後傳，傳到一半失敗會讓 Release 缺檔、之後每輪都停在下載。"""
    with tempfile.TemporaryDirectory() as folder:
        staged = Path(folder) / (path.name + STAGED)
        try:
            os.link(path, staged)
        except OSError:
            shutil.copy2(path, staged)
        subprocess.run(["gh", "release", "upload", TAG, str(staged), "--clobber"], check=True, cwd=ROOT)
    listing = subprocess.run(["gh", "api", f"repos/{{owner}}/{{repo}}/releases/tags/{TAG}"], check=True, cwd=ROOT,
                  capture_output=True, text=True, encoding="utf-8").stdout
    assets = {a["name"]: a for a in json.loads(listing)["assets"]}
    fresh = assets.get(path.name + STAGED)
    if not fresh or fresh["state"] != "uploaded" or fresh["size"] != path.stat().st_size:
        raise SystemExit("資料庫上傳後大小不符，保留原檔：" + path.name)
    if path.name in assets:
        subprocess.run(["gh", "api", "-X", "DELETE", f"repos/{{owner}}/{{repo}}/releases/assets/{assets[path.name]['id']}"], check=True, cwd=ROOT)
    subprocess.run(["gh", "api", "-X", "PATCH", f"repos/{{owner}}/{{repo}}/releases/assets/{fresh['id']}", "-f", "name=" + path.name],
        check=True, cwd=ROOT, stdout=subprocess.DEVNULL)


def recover_staged(before):
    """上次剛好停在「舊檔已刪、還沒改名」時，用備份名稱那份補上；回傳需要重新上傳的檔名。
    before 是下載前各檔的修改時間：沒有被這次下載更新的，就是 Release 上缺的檔。"""
    recovered = set()
    for staged in DB.glob("*" + STAGED):
        target = staged.with_name(staged.name[:-len(STAGED)])
        if target.exists() and target.stat().st_mtime_ns != before.get(target.name):
            staged.unlink()
        else:
            staged.replace(target)
            recovered.add(target.name)
    return recovered


def download():
    DB.mkdir(exist_ok=True)
    before = {p.name: p.stat().st_mtime_ns for p in files()}
    subprocess.run(["gh", "release", "download", TAG, "-D", str(DB), "--clobber"], check=True, cwd=ROOT)
    recovered = recover_staged(before)
    missing = REQUIRED - {p.name for p in files()}
    if missing:
        raise SystemExit("Release 缺少資料庫檔案：" + ", ".join(sorted(missing)))
    MANIFEST.write_text(json.dumps({p.name: digest(p) for p in files() if p.name not in recovered}, indent=1), encoding="utf-8")
    print("資料庫已下載：", len(files()), "個檔案")


def upload():
    if not MANIFEST.exists():
        print("本次沒有成功下載資料庫，不上傳（避免覆蓋）")
        return
    before = json.loads(MANIFEST.read_text(encoding="utf-8"))
    changed = [p for p in files() if before.get(p.name) != digest(p)]
    if not changed:
        print("資料庫沒有變動")
        return
    for path in changed:
        replace_asset(path)
    MANIFEST.write_text(json.dumps({p.name: digest(p) for p in files()}, indent=1), encoding="utf-8")
    print("資料庫已上傳：", ", ".join(p.name for p in changed))


if __name__ == "__main__":
    {"download": download, "upload": upload}[sys.argv[1]]()
