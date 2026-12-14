import json
import unittest
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

import requests

import push_channel
from common.util import requests_post
from query_task import get_query_task
from query_task._query_task import BEIJING


def response(data):
    result = requests.Response()
    result.status_code = 200
    result.encoding = "utf-8"
    result._content = (data if isinstance(data, str) else json.dumps(data)).encode()
    return result


def bilibili(status, **extra):
    items = {"42": {"live_status": status, "uname": "主播", "room_id": 123, "title": "标题",
                    "cover_from_user": "cover", "face": "avatar"}}
    return response({"code": 0, "data": {**items, **extra}})


def douyin(status):
    return response({"status_code": 0, "data": {
        "room_status": status, "data": [{"status": 2 if status == 0 else 4, "title": "标题"}],
        "user": {"nickname": "主播"}}})


def huya(status, streams=True):
    data = {"gameLiveInfo": {"nick": "主播", "roomName": "标题"}, "gameStreamInfoList": [{}] if streams else []}
    room = 'var TT_ROOM_DATA = ' + json.dumps({"state": status}) + ';' if status else ''
    return response('<script>' + room + '</script><script>var config = {stream: ' +
                    json.dumps({"data": [data]}) + '};</script>')


def douyu(status, loop=0):
    return response({"room": {"show_status": status, "videoLoop": loop, "nickname": "主播", "room_name": "标题"}})


class LiveEndTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 14, 18, 3, tzinfo=BEIJING)
        clock = self.mock("query_task._query_task.datetime")
        clock.now.side_effect = lambda tz=None: self.now if tz else self.now.replace(tzinfo=None)
        self.get = self.mock("common.util.requests_get")
        self.post = self.mock("common.util.requests_post")
        self.mock("common.proxy.my_proxy.get_proxy").return_value = None
        self.mock("query_task.query_douyin.QueryDouyin.init_ttwid")
        self.buvid = self.mock("query_task.query_bilibili.QueryBilibili.init_buvid3")
        self.channel = Mock()
        channels = patch.dict(push_channel.push_channel_dict, {"test": self.channel})
        channels.start()
        self.addCleanup(channels.stop)

    def mock(self, name):
        mock = patch(name)
        self.addCleanup(mock.stop)
        return mock.start()

    def task(self, platform="bilibili", **options):
        return get_query_task({"type": platform, "enable": True, "enable_living_check": True,
                               "enable_live_end_notify": True, "target_push_name_list": ["test"],
                               "uid_list": [42], "room_id_list": [42], "douyin_id_list": [42], **options})

    def poll(self, task, *samples):
        for sample in samples:
            self.post.return_value = self.get.return_value = sample
            task.query()
            self.now += timedelta(minutes=1)

    def test_four_platforms(self):
        for platform, name, offline, live, end, url in (
            ("bilibili", "B站", bilibili(0), bilibili(1), bilibili(2), "https://live.bilibili.com/123"),
            ("douyin", "抖音", douyin(2), douyin(0), douyin(2), "https://live.douyin.com/42"),
            ("huya", "虎牙", huya("OFF", False), huya("ON"), huya("REPLAY"), "https://www.huya.com/42"),
            ("douyu", "斗鱼", douyu(2), douyu(1), douyu(1, 1), "https://www.douyu.com/42"),
        ):
            with self.subTest(platform=platform):
                self.channel.reset_mock()
                task = self.task(platform)
                self.poll(task, offline, live, live, end)
                self.channel.push.assert_called_once()
                start = self.channel.push.call_args.args
                self.assertEqual(start[:3], (f"【{name}】【主播】开播了", "标题", url))
                self.poll(task, offline, offline)
                self.assertEqual(self.channel.push.call_count, 2)
                stop = self.channel.push.call_args.args
                self.assertEqual(stop[0], f"【{name}】【主播】下播了")
                self.assertIn("直播时长：约 2 分钟", stop[1])
                self.assertEqual(stop[2:4], (url, None))
                self.poll(task, live)
                self.assertEqual(self.channel.push.call_count, 3)
        self.buvid.assert_not_called()

    def test_short_interruption_does_not_restart_clock(self):
        task = self.task()
        self.poll(task, bilibili(0), bilibili(1), bilibili(0), bilibili(1))
        self.channel.push.assert_called_once()
        self.now += timedelta(minutes=65)
        self.poll(task, bilibili(0), bilibili(0))
        self.assertEqual(self.channel.push.call_args.args[1],
                         "开播时间：12-14 18:04（北京时间）\n下播时间：12-14 19:12（北京时间）\n直播时长：约 1 小时 8 分钟")

    def test_unknown_interrupts_confirmation(self):
        for platform, live, end, unknown in (
            ("bilibili", bilibili(1), bilibili(0), None),
            ("bilibili", bilibili(1), bilibili(0), response({"code": 0, "data": {}})),
            ("bilibili", bilibili(1), bilibili(0), bilibili(99)),
            ("douyin", douyin(0), douyin(2), response({"status_code": 0, "data": {"data": [], "room_status": 2}})),
            ("douyin", douyin(0), douyin(2), douyin(None)),
            ("huya", huya("ON"), huya("OFF"), huya("UNKNOWN", False)),
            ("huya", huya("ON"), huya("OFF"), huya(None, False)),
            ("douyu", douyu(1), douyu(2), douyu(9)),
            ("douyu", douyu(1), douyu(2), response("<html>")),
        ):
            with self.subTest(platform=platform):
                self.channel.reset_mock()
                task = self.task(platform)
                self.poll(task, live, end, unknown, end)
                self.channel.push.assert_not_called()
                first = self.now - timedelta(minutes=1)
                self.poll(task, end)
                self.channel.push.assert_called_once()
                self.assertEqual(self.channel.push.call_args.args[1], f"下播时间：{first:%m-%d %H:%M}（北京时间）")

    def test_huya_missing_state_cannot_turn_replay_into_live(self):
        self.poll(self.task("huya"), huya("REPLAY"), huya(None))
        self.channel.push.assert_not_called()
        self.poll(self.task("huya", enable_live_end_notify=False), huya(None, False), huya(None))
        self.channel.push.assert_called_once()

    def test_partial_batch_and_missing_metadata(self):
        task = self.task(uid_list=[42, 43])
        both = bilibili(1, **{"43": {"live_status": 1, "room_id": 345, "uname": "乙"}})
        end = response({"code": 0, "data": {"42": {"live_status": 0}, "43": {"live_status": 2}}})
        self.poll(task, both, end, bilibili(0), end)
        self.channel.push.assert_called_once()
        self.assertEqual(self.channel.push.call_args.args[0], "【B站】【主播】下播了")
        self.poll(task, end)
        self.assertEqual(self.channel.push.call_count, 2)
        self.assertEqual(self.channel.push.call_args.args[2], "https://live.bilibili.com/345")

    def test_duplicate_ids_cannot_confirm_same_poll(self):
        task = self.task("douyu", room_id_list=[42, "42"])
        self.poll(task, douyu(1), douyu(2))
        self.assertEqual(self.get.call_count, 2)
        self.channel.push.assert_not_called()
        self.poll(task, douyu(2))
        self.channel.push.assert_called_once()

    def test_douyin_retry_only_counts_once(self):
        task = self.task("douyin")
        self.get.side_effect = [douyin(0), response(""), douyin(2), douyin(2)]
        task.query()
        task.query()
        self.channel.push.assert_not_called()
        task.query()
        self.channel.push.assert_called_once()
        self.assertEqual(self.get.call_count, 4)

    def test_bilibili_dynamic_check_still_initializes_session(self):
        task = self.task(enable_dynamic_check=True)
        with patch.object(task, "query_dynamic_v2") as dynamic, patch("query_task.query_bilibili.time.sleep"):
            self.poll(task, bilibili(1))
        self.buvid.assert_called_once()
        dynamic.assert_called_once_with(42)
        self.post.assert_called_once()

    def test_disabled_by_default(self):
        task = get_query_task({"type": "bilibili", "enable": True, "enable_living_check": True,
                               "target_push_name_list": ["test"], "uid_list": [42]})
        self.poll(task, bilibili(1), bilibili(0), bilibili(1), bilibili(0), bilibili(0))
        self.channel.push.assert_called_once()
        self.assertEqual(self.channel.push.call_args.args[:4],
                         ("【B站】【主播】开播了", "标题", "https://live.bilibili.com/123", "cover"))
        self.assertEqual(self.channel.push.call_args.args[4]["avatar_url"], "avatar")

    def test_live_check_required(self):
        self.poll(self.task(enable_living_check=False), bilibili(1), bilibili(0), bilibili(0))
        self.post.assert_not_called()
        self.channel.push.assert_not_called()

    def test_limited_window_does_not_send_stale_end(self):
        task = self.task(begin_time="08:00", end_time="18:04")
        self.poll(task, bilibili(1), bilibili(0), bilibili(0))
        self.assertEqual(self.post.call_count, 2)
        self.now += timedelta(hours=14)
        self.poll(task, bilibili(0), bilibili(0))
        self.channel.push.assert_not_called()

    def test_midnight_and_failed_start_push(self):
        self.now = self.now.replace(hour=23, minute=58)
        self.channel.push.side_effect = [RuntimeError("unavailable"), None]
        with self.assertLogs(level="ERROR"):
            self.poll(self.task(), bilibili(0), bilibili(1), bilibili(0), bilibili(0))
        self.assertEqual(self.channel.push.call_count, 2)
        self.assertIn("下播时间：12-15 00:00", self.channel.push.call_args.args[1])
        self.assertIn("约 1 分钟", self.channel.push.call_args.args[1])

    def test_telegram_and_webhook(self):
        telegram = push_channel.TelegramBot({"api_token": "fake", "chat_id": "test"})
        webhook = push_channel.Webhook({"webhook_url": "https://example.org", "request_method": "POST"})
        send = self.mock("requests.post")
        send.return_value = response({"ok": True, "result": {"message_id": 1}})
        self.post.side_effect = requests_post
        with patch.dict(push_channel.push_channel_dict, {"tg": telegram, "hook": webhook}):
            task = self.task("douyin", target_push_name_list=["tg", "hook"])
            self.poll(task, douyin(0), douyin(2), douyin(2))
        self.assertEqual(send.call_count, 2)
        telegram_request, webhook_request = send.call_args_list
        message = telegram_request.kwargs.get("json") or json.loads(telegram_request.kwargs["data"])
        self.assertIn("[【抖音】【主播】下播了](https://live.douyin.com/42)", message["text"])
        self.assertNotIn("link_preview_options", message)
        payload = webhook_request.kwargs["json"]["query_task_data"]
        self.assertEqual(payload["title"], "【抖音】【主播】下播了")
        self.assertIsNone(payload["pic_url"])
