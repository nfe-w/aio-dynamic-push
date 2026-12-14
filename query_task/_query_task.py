from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

import push_channel
from common.logger import log


BEIJING = timezone(timedelta(hours=8))


@dataclass
class LiveState:
    live: bool
    username: Optional[str]
    url: Optional[str]
    last_poll: int
    started: Optional[datetime] = None
    offline_since: Optional[datetime] = None


def live_end_message(started, ended):
    if started is None or started > ended:
        return f"下播时间：{ended:%m-%d %H:%M}（北京时间）"

    hours, minutes = divmod(int((ended - started).total_seconds() // 60), 60)
    if hours:
        duration = f"约 {hours} 小时" + (f" {minutes} 分钟" if minutes else "")
    else:
        duration = f"约 {minutes} 分钟" if minutes else "不足 1 分钟"
    return (f"开播时间：{started:%m-%d %H:%M}（北京时间）\n"
            f"下播时间：{ended:%m-%d %H:%M}（北京时间）\n"
            f"直播时长：{duration}")


class QueryTask(ABC):
    def __init__(self, config):
        self.name = config.get("name", "")
        self.enable = config.get("enable", False)
        self.type = config.get("type", "")
        self.intervals_second = config.get("intervals_second", 60)
        self.begin_time = config.get("begin_time", "00:00")
        self.end_time = config.get("end_time", "23:59")
        self.target_push_name_list = config.get("target_push_name_list", [])
        self.enable_dynamic_check = config.get("enable_dynamic_check", False)
        self.enable_living_check = config.get("enable_living_check", False)
        self.enable_live_end_notify = config.get("enable_live_end_notify", False)

        self.len_of_deque = 100
        self.dynamic_dict = {}
        self._live_states = {}
        self._poll = 0
        self._window_date = None

    @abstractmethod
    def query(self):
        raise NotImplementedError("Subclasses must implement the query method")

    def begin_query(self):
        """按本机时间检查任务窗口。每轮只计一次，失败或缺失的结果会打断下播确认。"""
        now = datetime.now()
        if not self.begin_time <= now.strftime("%H:%M") <= self.end_time:
            return False
        self._poll += 1
        if self.enable_live_end_notify and (self.begin_time, self.end_time) != ("00:00", "23:59"):
            if self._window_date != now.date():
                # 停查期间可能已经下播，不补发。保留未开播记录以继续检测开播。
                self._live_states = {k: v for k, v in self._live_states.items() if not v.live}
                self._window_date = now.date()
        return True

    def handle_live_status(self, key, live, platform, username, url, title=None, cover=None, avatar=None):
        """每个主播每轮只传入一次可信状态。未知结果跳过，不当作未开播。"""
        state = self._live_states.get(key)
        if state is None:
            self._live_states[key] = LiveState(live, username, url, self._poll)
            log.info(f"【{platform}-查询直播状态-{self.name}】【{username or key}】初始化")
            return
        if state.last_poll == self._poll:
            return
        if state.last_poll + 1 != self._poll:
            state.offline_since = None
        state.last_poll = self._poll
        state.username = username or state.username
        state.url = url or state.url
        if state.live == live:
            state.offline_since = None
            return

        name = f"【{platform}】【{state.username or key}】"
        now = datetime.now(BEIJING)
        if live:
            state.live = True
            state.started = now
            log.info(f"{name}开播了，准备推送：{title}")
            self.push(f"{name}开播了", title or "", state.url, cover, extend_data={'avatar_url': avatar})
        elif not self.enable_live_end_notify:
            state.live = False
        elif state.offline_since is None:
            state.offline_since = now
        else:
            content = live_end_message(state.started, state.offline_since)
            state.live = False
            state.started = state.offline_since = None
            log.info(f"{name}下播了，准备推送")
            self.push(f"{name}下播了", content, state.url, extend_data={'avatar_url': avatar})

    def handle_for_result_null(self, null_id="-1", dict_key=None, module_name="未指定", user_name=None):
        """
        对动态状态请求返回为空时进行特殊处理
        :param null_id: 用于占位的id
        :param dict_key: dynamic_dict的key，通常为用户id
        :param module_name: 用于日志输出的模块名
        :param user_name: 用于日志输出的用户名或id
        """
        if dict_key is None:
            log.error(f"{module_name}，handle_for_result_null，参数dynamic_dict_key不能为空")
        if user_name is None:
            user_name = dict_key

        if self.dynamic_dict.get(dict_key, None) is None:
            # 当 dynamic_dict 中无 dict_key 时，证明是第一次请求且用户没发布过动态，进行初始化
            self.dynamic_dict[dict_key] = deque(maxlen=self.len_of_deque)
            self.dynamic_dict[dict_key].append(null_id)
            log.info(f"【{module_name}-查询动态状态-{self.name}】【{user_name}】动态初始化：{self.dynamic_dict[dict_key]}")
        else:
            # 当 dynamic_dict 中有 dict_key 时，检测 deque 的第一个元素是不是 null_id
            previous_id = self.dynamic_dict[dict_key].pop()
            self.dynamic_dict[dict_key].append(previous_id)
            if previous_id != null_id:
                # 当第一个元素不是 null_id 时，代表用户已经发布过动态了，此时可能是请求被拦截；否则代表用户持续没有发布动态
                log.error(f"【{module_name}-查询动态状态-{self.name}】【{user_name}】动态列表为空")

    def push(self, title, content, jump_url=None, pic_url=None, extend_data=None):
        for item in self.target_push_name_list:
            target_push_channel = push_channel.push_channel_dict.get(item, None)
            if target_push_channel is None:
                log.error(f"【{self.name}】推送通道【{item}】不存在")
            else:
                try:
                    if extend_data is None:
                        extend_data = {}
                    extend_data = {
                        **extend_data,
                        'query_task_config': {
                            'name': self.name,
                            'enable': self.enable,
                            'type': self.type,
                            'intervals_second': self.intervals_second,
                            'begin_time': self.begin_time,
                            'end_time': self.end_time,
                            'target_push_name_list': self.target_push_name_list,
                            'enable_dynamic_check': self.enable_dynamic_check,
                            'enable_living_check': self.enable_living_check,
                        },
                    }
                    if pic_url == '':
                        pic_url = None
                    target_push_channel.push(title, content, jump_url, pic_url, extend_data)
                except Exception as e:
                    log.error(f"【{self.name}】推送通道【{item}】出错：{e}", exc_info=True)
