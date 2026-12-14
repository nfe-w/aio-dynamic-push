from http.client import RemoteDisconnected
from threading import Timer

import requests
from urllib3.exceptions import ProtocolError, ReadTimeoutError

from common.logger import log
from . import PushChannel


class TelegramBot(PushChannel):
    _retry_delays = (1, 2)

    def __init__(self, config):
        super().__init__(config)
        self.api_token = str(config.get("api_token", ""))
        self.chat_id = str(config.get("chat_id", ""))
        if self.api_token == "" or self.chat_id == "":
            log.error(f"【推送_{self.name}】配置不完整，推送功能将无法正常使用")

    def push(self, title, content, jump_url=None, pic_url=None, extend_data=None):
        body = {
            "chat_id": self.chat_id,
            "text": f"[{title}]({jump_url})\n`{content}`",
            "parse_mode": "Markdown"
        }
        if pic_url is not None:
            body["link_preview_options"] = {
                "is_disabled": False,
                "url": pic_url
            }
        self._send(body, 0)

    def _send(self, body, attempt):
        url = f"https://api.telegram.org/bot{self.api_token}/sendMessage"
        # URL 含有令牌，不记录请求地址、异常详情或响应正文。
        try:
            response = requests.post(url, json=body, timeout=10, allow_redirects=False)
        except requests.RequestException as exc:
            delay = self._handle_error(exc, attempt)
        else:
            delay = self._handle_response(response, attempt)

        if delay is not None:
            # 查询任务在主线程串行运行，等待和重发均放在后台。
            timer = Timer(delay, self._send, args=(body, attempt + 1))
            timer.daemon = True
            timer.start()

    def _handle_error(self, exc, attempt):
        if isinstance(exc, requests.exceptions.SSLError):
            log.error(f"【推送_{self.name}】失败，TLS 错误")
        elif isinstance(exc, requests.ConnectionError):
            # Requests 也会将等待响应时的断开和读取响应体超时包装为连接错误。
            cause = exc.args[0] if exc.args else None
            if isinstance(cause, ProtocolError) and cause.args:
                cause = cause.args[-1]
            if isinstance(cause, (ReadTimeoutError, RemoteDisconnected)):
                log.error(f"【推送_{self.name}】响应中断或读取超时，无法确认发送结果")
                return
            return self._retry_delay(attempt, "连接失败")
        else:
            log.error(f"【推送_{self.name}】无法确认发送结果，{type(exc).__name__}")

    def _handle_response(self, response, attempt):
        try:
            data = response.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            data = {}

        code = response.status_code
        if code == 200:
            result = data.get("result")
            if data.get("ok") is True and isinstance(result, dict) and type(result.get("message_id")) is int:
                log.info(f"【推送_{self.name}】成功")
                return
            if data.get("ok") is not False or type(data.get("error_code")) is not int:
                log.error(f"【推送_{self.name}】回执无效，无法确认发送结果")
                return
            code = data["error_code"]

        if code == 429 or 500 <= code < 600:
            parameters = data.get("parameters")
            retry_after = parameters.get("retry_after") if isinstance(parameters, dict) else None
            return self._retry_delay(attempt, f"错误码 {code}", retry_after)
        log.error(f"【推送_{self.name}】失败，错误码 {code}")

    def _retry_delay(self, attempt, reason, retry_after=None):
        if attempt >= len(self._retry_delays):
            log.error(f"【推送_{self.name}】{reason}，已达重试上限")
            return
        delay = self._retry_delays[attempt]
        if type(retry_after) is int:
            if retry_after > 60:
                log.error(f"【推送_{self.name}】{reason}，等待时间超过 60 秒，停止重试")
                return
            delay = max(delay, retry_after)
        log.warning(f"【推送_{self.name}】{reason}，{delay} 秒后重试")
        return delay
