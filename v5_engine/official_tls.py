"""官方資料連線設定：只依賴 requests，供不安裝 pandas 的工作流程（月營收）共用。"""
import ssl

import requests
from requests.adapters import HTTPAdapter

# 公開資訊觀測站舊站 mopsov 自 2026-12-01 起只提供 RSA 金鑰交換的 AES-GCM 套件，
# Python 預設套件清單不含，會 SSLV3_ALERT_HANDSHAKE_FAILURE。僅對該主機額外允許這兩個套件（仍限 TLS 1.2 以上）。
MOPSOV = 'https://mopsov.twse.com.tw'
MOPSOV_CIPHERS = 'DEFAULT:AES256-GCM-SHA384:AES128-GCM-SHA256'


class _MopsovAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        context = ssl.create_default_context()
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.set_ciphers(MOPSOV_CIPHERS)
        kwargs['ssl_context'] = context
        return super().init_poolmanager(*args, **kwargs)


def official_session():
    session = requests.Session()
    session.mount(MOPSOV, _MopsovAdapter())
    return session
