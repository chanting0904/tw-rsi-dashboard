import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import db_release


class FakeRelease:
    """模擬 GitHub Release：fail_on 指定哪一種指令失敗。"""
    def __init__(self, files, fail_on=None):
        self.assets = {name: (i, body) for i, (name, body) in enumerate(files.items(), 1)}
        self.fail_on, self.next_id = fail_on, 100

    def run(self, command, **_):
        kind = 'upload' if command[:3] == ['gh', 'release', 'upload'] else 'download' if command[:3] == ['gh', 'release', 'download'] else \
            command[command.index('-X') + 1] if '-X' in command else 'list'
        if kind == self.fail_on:
            if kind == 'upload':
                self.assets.pop(Path(command[4]).name, None)    # --clobber 先刪後傳，傳輸中斷時舊檔已經不在
            raise subprocess.CalledProcessError(1, command)
        if kind == 'upload':
            path = Path(command[4])
            self.assets[path.name] = (self.next_id, path.read_bytes())
            self.next_id += 1
        elif kind == 'download':
            for name, (_, body) in self.assets.items():
                (Path(command[command.index('-D') + 1]) / name).write_bytes(body)
        elif kind == 'list':
            return SimpleNamespace(stdout=json.dumps({'assets': [
                {'name': n, 'id': i, 'size': len(b), 'state': 'uploaded'} for n, (i, b) in self.assets.items()]}))
        else:
            asset = int(next(x for x in command if '/assets/' in x).rsplit('/', 1)[1])
            name = next(n for n, (i, _) in self.assets.items() if i == asset)
            value = self.assets.pop(name)
            if kind == 'PATCH':
                self.assets[command[-1].split('=', 1)[1]] = value
        return SimpleNamespace(stdout='')

    def bodies(self):
        return {n: b for n, (_, b) in self.assets.items()}


class DatabaseReleaseTests(unittest.TestCase):
    def workspace(self, fake, folder):
        db = Path(folder) / 'local_db'
        return patch.multiple(db_release, DB=db, MANIFEST=db / 'm.json', REQUIRED={'a.sqlite3', 'b.feather'}), patch.object(db_release.subprocess, 'run', fake.run)

    def change(self, fail_on=None):
        fake = FakeRelease({'a.sqlite3': b'old', 'b.feather': b'same'})
        with tempfile.TemporaryDirectory() as folder:
            values, run = self.workspace(fake, folder)
            with values, run:
                db_release.download()
                (db_release.DB / 'a.sqlite3').write_bytes(b'newer')
                fake.fail_on = fail_on
                try:
                    db_release.upload()
                except subprocess.CalledProcessError:
                    pass
        fake.fail_on = None
        return fake

    def fresh_download(self, fake):
        with tempfile.TemporaryDirectory() as folder:
            values, run = self.workspace(fake, folder)
            with values, run:
                db_release.download()
                body = (db_release.DB / 'a.sqlite3').read_bytes()
                db_release.upload()
                self.assertFalse(list(db_release.DB.glob('*.new')))
        return body

    def test_only_changed_files_are_replaced(self):
        self.assertEqual(self.change().bodies(), {'a.sqlite3': b'newer', 'b.feather': b'same'})

    def test_interrupted_transfer_keeps_the_old_file(self):
        fake = self.change('upload')
        self.assertEqual(fake.bodies(), {'a.sqlite3': b'old', 'b.feather': b'same'})

    def test_every_later_interruption_still_leaves_a_usable_database(self):
        for step, expected in (('list', b'old'), ('DELETE', b'old'), ('PATCH', b'newer')):
            fake = self.change(step)
            self.assertEqual(self.fresh_download(fake), expected, step)
            self.assertIn('a.sqlite3', fake.bodies())    # 下一輪就會把正式檔名補回去

    def test_stale_local_copy_does_not_hide_a_missing_release_file(self):
        fake = FakeRelease({'a.sqlite3.new': b'newer', 'b.feather': b'same'})
        with tempfile.TemporaryDirectory() as folder:
            values, run = self.workspace(fake, folder)
            with values, run:
                db_release.DB.mkdir()
                (db_release.DB / 'a.sqlite3').write_bytes(b'stale')
                db_release.download()
                self.assertEqual((db_release.DB / 'a.sqlite3').read_bytes(), b'newer')


if __name__ == '__main__':
    unittest.main()
