import json
import unittest
from http.client import RemoteDisconnected
from unittest.mock import patch

import requests
from urllib3.exceptions import ProtocolError, ReadTimeoutError

from push_channel.telegram_bot import TelegramBot


def response(status, data=None):
    result = requests.Response()
    result.status_code = status
    result._content = json.dumps(data).encode() if data is not None else b"<html>"
    return result


class TelegramBotTest(unittest.TestCase):
    def setUp(self):
        self.bot = TelegramBot({"name": "test", "api_token": "fake-token", "chat_id": "fake-chat"})
        self.success = response(200, {"ok": True, "result": {"message_id": 42}})
        post = patch("push_channel.telegram_bot.requests.post")
        timer = patch("push_channel.telegram_bot.Timer")
        self.post = post.start()
        self.timer = timer.start()
        self.addCleanup(post.stop)
        self.addCleanup(timer.stop)

    def run_retry(self, delay):
        self.timer.assert_called_once()
        self.timer.return_value.start.assert_called_once_with()
        interval, callback = self.timer.call_args.args
        self.assertEqual(interval, delay)
        args = self.timer.call_args.kwargs["args"]
        self.timer.reset_mock()
        callback(*args)

    def test_success_preserves_message_and_stops(self):
        self.post.return_value = self.success
        with self.assertLogs(level="INFO") as logs:
            self.bot.push("标题", "内容", "https://example.org", "https://example.org/image")
        self.assertIn("成功", logs.output[-1])
        self.post.assert_called_once_with(
            "https://api.telegram.org/botfake-token/sendMessage",
            json={"chat_id": "fake-chat", "text": "[标题](https://example.org)\n`内容`",
                  "parse_mode": "Markdown",
                  "link_preview_options": {"is_disabled": False, "url": "https://example.org/image"}},
            timeout=10, allow_redirects=False)
        self.timer.assert_not_called()

    def test_connection_error_then_success(self):
        self.post.side_effect = [requests.ConnectionError("fake-token"), self.success]
        with self.assertLogs(level="INFO") as logs:
            self.bot.push("title", "content")
            self.post.assert_called_once()
            self.run_retry(1)
        self.assertEqual(self.post.call_count, 2)
        self.assertEqual(self.post.call_args_list[0], self.post.call_args_list[1])
        self.assertNotIn("link_preview_options", self.post.call_args.kwargs["json"])
        self.assertNotIn("fake-token", str(logs.output))
        self.assertIn("成功", logs.output[-1])
        self.timer.assert_not_called()

    def test_connection_reset_can_retry(self):
        error = requests.ConnectionError(ProtocolError("aborted", ConnectionResetError()))
        self.post.side_effect = [error, self.success]
        with self.assertLogs(level="INFO") as logs:
            self.bot.push("title", "content")
            self.run_retry(1)
        self.assertIn("成功", logs.output[-1])
        self.timer.assert_not_called()

    def test_transient_errors_stop_after_three_attempts(self):
        self.post.side_effect = [requests.ConnectTimeout(), response(502), response(503)]
        with self.assertLogs(level="WARNING") as logs:
            self.bot.push("title", "content")
            self.run_retry(1)
            self.run_retry(2)
        self.assertEqual(self.post.call_count, 3)
        self.assertIn("上限", logs.output[-1])
        self.timer.assert_not_called()

    def test_rate_limit_respects_retry_after(self):
        data = {"ok": False, "error_code": 429, "parameters": {"retry_after": 8}}
        for status in (429, 200):
            with self.subTest(status=status), self.assertLogs(level="INFO") as logs:
                self.post.side_effect = [response(status, data), self.success]
                self.bot.push("title", "content")
                self.run_retry(8)
                self.assertIn("成功", logs.output[-1])
                self.timer.assert_not_called()

    def test_rejection_or_uncertain_delivery_does_not_resend(self):
        for outcome in (
            response(403, {"ok": False, "description": "fake-chat"}),
            response(200, {"ok": False, "error_code": 400}),
            response(429, {"parameters": {"retry_after": 61}}),
            response(200), response(200, []), response(200, {"ok": True}),
            response(200, {"ok": 1, "result": {"message_id": 42}}),
            response(200, {"ok": True, "result": {"message_id": False}}),
            requests.exceptions.SSLError("fake-token"),
            requests.ReadTimeout("fake-token"),
            requests.ConnectionError(ReadTimeoutError(None, "fake-token", "timeout")),
            requests.ConnectionError(ProtocolError("aborted", RemoteDisconnected())),
        ):
            with self.subTest(outcome=outcome), self.assertLogs(level="INFO") as logs:
                self.post.reset_mock()
                self.post.side_effect = [outcome]
                self.bot.push("title", "content")
                self.post.assert_called_once()
                self.timer.assert_not_called()
                self.assertEqual(logs.records[-1].levelname, "ERROR")
                for value in ("成功", "fake-token", "fake-chat"):
                    self.assertNotIn(value, str(logs.output))
