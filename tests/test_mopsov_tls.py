"""V6.0.12/V6.0.13：公開資訊觀測站舊站只提供 RSA 金鑰交換套件，官方連線須對 mopsov 額外允許。"""
import subprocess
import sys
import unittest
from pathlib import Path

from v5_engine.official_tls import MOPSOV_CIPHERS, _MopsovAdapter, official_session

ROOT = Path(__file__).resolve().parents[1]
NO_PANDAS = r'''
import builtins
real = builtins.__import__
def guard(name, *args, **kwargs):
    if name.split('.')[0] in ('pandas', 'numpy'):
        raise ImportError(name)
    return real(name, *args, **kwargs)
builtins.__import__ = guard
import monthly_revenue
monthly_revenue.session()
'''


class MopsovTlsTests(unittest.TestCase):
    def test_session_mounts_adapter_only_for_mopsov(self):
        s = official_session()
        self.assertIsInstance(s.get_adapter('https://mopsov.twse.com.tw/mops/web/ajax_t108sb27'), _MopsovAdapter)
        self.assertNotIsInstance(s.get_adapter('https://www.twse.com.tw/exchangeReport/TWTAUU'), _MopsovAdapter)

    def test_cipher_list_includes_rsa_gcm(self):
        self.assertIn('AES256-GCM-SHA384', MOPSOV_CIPHERS)
        self.assertTrue(MOPSOV_CIPHERS.startswith('DEFAULT'))

    def test_monthly_revenue_does_not_need_pandas(self):
        subprocess.run([sys.executable, '-c', NO_PANDAS], check=True, cwd=ROOT)


if __name__ == '__main__':
    unittest.main()
