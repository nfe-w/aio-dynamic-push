import unittest

from query_task import QueryTask


class LiveTask(QueryTask):
    """每次查询只输入本轮有效结果，记录实际触发的通知。"""

    def __init__(self, **config):
        super().__init__(config)
        self.messages = []

    def query(self, *results):
        self.begin_query()
        for room, live in results:
            self.handle_live_status(room, live, "B站", room, f"https://live.bilibili.com/{room}")

    def push(self, title, content, jump_url=None, pic_url=None, extend_data=None):
        self.messages.append((title, content))


class LiveEndTest(unittest.TestCase):
    def test_brief_dropout_does_not_split_stream(self):
        task = LiveTask(enable_live_end_notify=True)
        task.query(("A", False))
        task.query(("A", True))
        task.query(("A", False))
        task.query(("A", True))
        task.query(("A", False))
        self.assertEqual([title for title, _ in task.messages], ["【B站】【A】开播了"])

        task.query(("A", False))
        self.assertEqual(len(task.messages), 2)
        self.assertIn("直播时长", task.messages[1][1])
        task.query(("A", False))
        task.query(("A", True))
        self.assertEqual([title for title, _ in task.messages],
                         ["【B站】【A】开播了", "【B站】【A】下播了", "【B站】【A】开播了"])

    def test_confirmation_requires_consecutive_polls_per_room(self):
        task = LiveTask(enable_live_end_notify=True)
        task.query(("A", True), ("B", True))
        task.query(("A", False), ("A", False), ("B", False))
        self.assertFalse(task.messages)

        task.query(("A", False))  # 本轮缺少 B，只有 A 能确认下播
        self.assertEqual(len(task.messages), 1)
        self.assertEqual(task.messages[0][0], "【B站】【A】下播了")
        self.assertNotIn("直播时长", task.messages[0][1])

        task.query(("B", False))
        self.assertEqual(len(task.messages), 1)
        task.query(("B", False))
        self.assertEqual([title for title, _ in task.messages], ["【B站】【A】下播了", "【B站】【B】下播了"])

    def test_existing_config_still_reports_immediate_restart(self):
        task = LiveTask()
        for live in (True, False, True, False, False):
            task.query(("A", live))
        self.assertEqual([title for title, _ in task.messages], ["【B站】【A】开播了"])
