"""官方名單單份斷線時只重抓該份；真正的錯誤不重試。"""
import io
import unittest
import urllib.error
from unittest.mock import patch

from v5_engine import security_status


def http_error(code):
    return urllib.error.HTTPError('https://example.test', code, 'x', {}, io.BytesIO())


class OfficialRetryTests(unittest.TestCase):
    def attempts(self, outcomes):
        waits, outcomes = [], iter(outcomes)

        def once(_):
            value = next(outcomes)
            if isinstance(value, Exception):
                raise value
            return value
        with patch.object(security_status, 'fetch_json_once', once), \
             patch.object(security_status.with_retries, '__kwdefaults__', dict(delays=security_status.RETRY_DELAYS, sleep=waits.append)):
            try:
                return security_status.fetch_json('https://example.test'), waits
            except Exception as error:
                return error, waits

    def test_transient_failures_are_retried(self):
        result, waits = self.attempts([http_error(525), urllib.error.URLError(ConnectionResetError(104, 'reset')), TimeoutError(), [1]])
        self.assertEqual((result, waits), ([1], [3, 8, 15]))

    def test_permanent_or_invalid_responses_still_stop(self):
        result, waits = self.attempts([http_error(404)])
        self.assertEqual((result.code, waits), (404, []))
        result, waits = self.attempts([ValueError('Invalid exchange response')])
        self.assertIsInstance(result, ValueError)
        self.assertEqual(waits, [])
        result, waits = self.attempts([http_error(525)] * 6)
        self.assertEqual((result.code, waits), (525, list(security_status.RETRY_DELAYS)))


if __name__ == '__main__':
    unittest.main()
