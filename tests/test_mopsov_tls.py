"""V6.0.12：公開資訊觀測站舊站只提供 RSA 金鑰交換套件，官方連線須對 mopsov 額外允許。"""
import unittest

from v5_engine.official_sources import MOPSOV_CIPHERS, _MopsovAdapter, official_session


class MopsovTlsTests(unittest.TestCase):
    def test_session_mounts_adapter_only_for_mopsov(self):
        s = official_session()
        self.assertIsInstance(s.get_adapter('https://mopsov.twse.com.tw/mops/web/ajax_t108sb27'), _MopsovAdapter)
        self.assertNotIsInstance(s.get_adapter('https://www.twse.com.tw/exchangeReport/TWTAUU'), _MopsovAdapter)

    def test_cipher_list_includes_rsa_gcm(self):
        self.assertIn('AES256-GCM-SHA384', MOPSOV_CIPHERS)
        self.assertTrue(MOPSOV_CIPHERS.startswith('DEFAULT'))


if __name__ == '__main__':
    unittest.main()
