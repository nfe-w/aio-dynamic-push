import unittest
from http.client import RemoteDisconnected
from io import BytesIO

import requests
from urllib3.exceptions import ProtocolError, ReadTimeoutError

from push_channel import TelegramBot


def response(status, body=b""):
    result = requests.Response()
    result.status_code = status
    result.raw = BytesIO(body)
    return result


class TelegramBotTest(unittest.TestCase):
    def setUp(self):
        self.bot = TelegramBot({"api_token": "example", "chat_id": "test"})

    def test_connection_failure_retries_but_lost_response_does_not(self):
        with self.assertLogs(level="WARNING") as logs:
            self.assertEqual(self.bot._handle_error(requests.ConnectionError("secret"), 0), 1)
            reset = requests.ConnectionError(ProtocolError("aborted", ConnectionResetError()))
            self.assertEqual(self.bot._handle_error(reset, 0), 1)
            for error in (
                requests.exceptions.SSLError("secret"),
                requests.ReadTimeout("secret"),
                requests.ConnectionError(ReadTimeoutError(None, "secret", "timeout")),
                requests.ConnectionError(ProtocolError("aborted", RemoteDisconnected())),
            ):
                self.assertIsNone(self.bot._handle_error(error, 0), type(error).__name__)
        self.assertNotIn("secret", str(logs.output))

    def test_only_confirmed_message_is_successful(self):
        with self.assertLogs(level="INFO") as logs:
            sent = response(200, b'{"ok":true,"result":{"message_id":42}}')
            self.assertIsNone(self.bot._handle_response(sent, 1))
        self.assertEqual(logs.records[-1].levelname, "INFO")
        for body in (
            b"<html>",
            b'{"ok":false,"error_code":400}',
            b'{"ok":true}',
            b'{"ok":1,"result":{"message_id":42}}',
            b'{"ok":true,"result":{"message_id":false}}',
        ):
            with self.subTest(body=body), self.assertLogs(level="ERROR"):
                self.assertIsNone(self.bot._handle_response(response(200, body), 0))

    def test_rate_limit_and_retry_budget(self):
        limited = b'{"ok":false,"error_code":429,"parameters":{"retry_after":8}}'
        with self.assertLogs(level="WARNING"):
            self.assertEqual(self.bot._handle_response(response(429, limited), 0), 8)
            self.assertEqual(self.bot._handle_response(response(200, limited), 0), 8)
            self.assertIsNone(self.bot._handle_response(response(429, b'{"parameters":{"retry_after":61}}'), 0))
            self.assertEqual(self.bot._handle_response(response(502), 1), 2)
            self.assertIsNone(self.bot._handle_response(response(503), 2))
