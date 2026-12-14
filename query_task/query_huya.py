import json
import re

from bs4 import BeautifulSoup

from common import util
from common.logger import log
from common.proxy import my_proxy
from query_task import QueryTask


class QueryHuya(QueryTask):
    def __init__(self, config):
        super().__init__(config)
        self.room_id_list = config.get("room_id_list", [])

    def query(self):
        if not self.enable:
            return
        try:
            if self.begin_query():
                my_proxy.current_proxy_ip = my_proxy.get_proxy(proxy_check_url="https://www.huya.com")
                if self.enable_living_check:
                    for room_id in dict.fromkeys(map(str, self.room_id_list)):
                        self.query_live_status(room_id)
        except Exception as e:
            log.error(f"【虎牙-查询任务-{self.name}】出错：{e}", exc_info=True)

    def query_live_status(self, room_id=None):
        if room_id is None:
            return
        query_url = f'https://www.huya.com/{room_id}'
        response = util.requests_get(query_url, f"虎牙-查询直播状态-{self.name}", use_proxy=True)
        if util.check_response_is_ok(response):
            if len(response.text) == 0:
                log.error(f"【虎牙-查询直播状态-{self.name}】请求返回数据为空，room_id：{room_id}")
                return
            soup = BeautifulSoup(response.text, "html.parser")
            scripts = [s.string for s in soup.find_all("script") if s.string]
            live = None
            if self.enable_live_end_notify:
                # 即使页面仍有视频流，回放也算作下播。
                for script in scripts:
                    match = re.search(r"\bTT_ROOM_DATA\s*=\s*", script)
                    if match:
                        try:
                            room, _ = json.JSONDecoder().raw_decode(script[match.end():])
                        except ValueError:
                            return
                        if not isinstance(room, dict) or room.get("state") not in ("ON", "OFF", "REPLAY"):
                            return
                        live = room["state"] == "ON"
                        break
                if live is None:
                    log.warning(f"【虎牙-查询直播状态-{self.name}】缺少房间状态，room_id：{room_id}")
                    return

            info = {}
            for script in scripts:
                if "stream: " not in script:
                    continue
                try:
                    raw = script.split("stream: ", 1)[1].split("};", 1)[0]
                    data = json.loads(raw.replace("undefined", "null"))["data"][0]
                    if isinstance(data.get("gameLiveInfo"), dict):
                        info = data["gameLiveInfo"]
                    streams = data.get("gameStreamInfoList")
                except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                    log.error(f"【虎牙-查询直播状态-{self.name}】直播流解析失败，room_id：{room_id}")
                    break
                if live is None and isinstance(streams, list):
                    live = bool(streams)
                break
            if live is None:
                return
            screenshot = info.get("screenshot")
            screenshot = screenshot.split("?")[0] if isinstance(screenshot, str) else None
            self.handle_live_status(room_id, live, "虎牙", info.get("nick"), query_url,
                                    info.get("roomName"), screenshot, info.get("avatar180"))
