import json

from common import util
from common.logger import log
from common.proxy import my_proxy
from query_task import QueryTask


class QueryDouyu(QueryTask):
    def __init__(self, config):
        super().__init__(config)
        self.room_id_list = config.get("room_id_list", [])

    def query(self):
        if not self.enable:
            return
        try:
            if self.begin_query():
                my_proxy.current_proxy_ip = my_proxy.get_proxy(proxy_check_url="https://www.douyu.com")
                if self.enable_living_check:
                    for room_id in dict.fromkeys(map(str, self.room_id_list)):
                        self.query_live_status(room_id)
        except Exception as e:
            log.error(f"【斗鱼-查询任务-{self.name}】出错：{e}", exc_info=True)

    def query_live_status(self, room_id=None):
        if room_id is None:
            return
        query_url = f'https://www.douyu.com/betard/{room_id}'
        response = util.requests_get(query_url, f"斗鱼-查询直播状态-{self.name}", use_proxy=True)
        if util.check_response_is_ok(response):
            try:
                result = json.loads(response.content)
            except ValueError:
                log.error(f"【斗鱼-查询直播状态-{self.name}】【{room_id}】响应解析失败")
                return
            room = result.get("room") if isinstance(result, dict) else None
            if not isinstance(room, dict):
                log.error(f"【斗鱼-查询直播状态-{self.name}】【{room_id}】请求返回数据room为空")
                return

            status = room.get("show_status")
            if type(status) is not int or status not in (1, 2):
                return
            live = status == 1
            if self.enable_live_end_notify and live:
                # 录像轮播也可能返回 show_status=1。
                loop = room.get("videoLoop")
                if type(loop) is not int or loop not in (0, 1):
                    return
                live = loop == 0
            avatar = room.get("avatar")
            self.handle_live_status(room_id, live, "斗鱼", room.get("nickname"), f"https://www.douyu.com/{room_id}",
                                    room.get("room_name"), room.get("room_pic"),
                                    avatar.get("small") if isinstance(avatar, dict) else None)
