"""Decode public text completions; an empty or unfinished stream is not an answer."""
import json


class ResponseError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def numeric_usage(value):
    if not isinstance(value, dict):
        return {}
    return {k: numeric_usage(v) if isinstance(v, dict) else v
            for k, v in value.items() if isinstance(k, str)
            and (isinstance(v, dict) or type(v) in (int, float))}


class TextResponse:
    """Consume JSON or SSE without retaining private reasoning or error bodies."""
    def __init__(self, content_type):
        self.protocol = 'sse' if 'text/event-stream' in content_type.lower() else 'json'
        self.buffer = b''
        self.event = []
        self.content = []
        self.tools = []
        self.usage = {}
        self.finish_reason = None
        self.done = False
        self.events = 0
        self.bytes = 0

    def public(self):
        return {'usage': self.usage or None, 'choices': [{'finish_reason': self.finish_reason,
                'message': {'content': ''.join(self.content), 'tool_calls': self.tools}}]}

    def consume(self, value, streaming):
        if not isinstance(value, dict):
            raise ResponseError('invalid_response', '响应应为 JSON 对象。')
        if value.get('error') is not None:
            raise ResponseError('upstream_error', '服务在响应正文中报告了错误。')
        if isinstance(value.get('usage'), dict):
            self.usage = numeric_usage(value['usage'])
        choices = value.get('choices')
        if not isinstance(choices, list):
            raise ResponseError('invalid_response', '响应缺少 choices 列表。')
        for choice in choices:
            if not isinstance(choice, dict) or choice.get('index', 0) != 0:
                raise ResponseError('invalid_response', '预期单条回答。')
            message = choice.get('delta' if streaming else 'message', {})
            if not isinstance(message, dict):
                raise ResponseError('invalid_response', '消息结构不正确。')
            content = message.get('content')
            if content is not None:
                if not isinstance(content, str):
                    raise ResponseError('invalid_response', '本实验要求文本回答。')
                self.content.append(content)
            calls = message.get('tool_calls')
            if calls:
                if not isinstance(calls, list):
                    raise ResponseError('invalid_response', '工具请求结构不正确。')
                self.tools.extend(calls)
            reason = choice.get('finish_reason')
            if reason is not None:
                self.finish_reason = reason

    def dispatch(self):
        if not self.event:
            return
        raw = b'\n'.join(self.event)
        self.event.clear()
        if raw.strip() == b'[DONE]':
            self.done = True
            return
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError):
            raise ResponseError('invalid_response', 'SSE 事件不是有效的 JSON。') from None
        self.events += 1
        self.consume(value, True)

    def feed(self, chunk):
        self.bytes += len(chunk)
        if self.bytes > 4 * 1024 * 1024:
            raise ResponseError('response_too_large', '响应超过 4 MiB 上限。')
        self.buffer += chunk
        if self.protocol != 'sse':
            return
        while b'\n' in self.buffer and not self.done:
            line, self.buffer = self.buffer.split(b'\n', 1)
            line = line.rstrip(b'\r')
            if not line:
                self.dispatch()
            elif line.startswith(b'data:'):
                self.event.append(line[5:].lstrip(b' '))
            # SSE comments/heartbeats carry no answer; the transport still enforces its deadline.

    def finish(self):
        if self.protocol == 'json':
            try:
                value = json.loads(self.buffer)
            except (ValueError, UnicodeError):
                raise ResponseError('invalid_response', '服务未返回有效 JSON；请检查响应协议。') from None
            self.consume(value, False)
        elif not self.done:
            raise ResponseError('incomplete_response', '流式连接结束，但没有收到 [DONE]。')
        if not ''.join(self.content).strip() and not self.tools:
            raise ResponseError('empty_response', '服务没有返回答案；只有用量记录也不算完成。')
        if self.finish_reason != 'stop' or self.tools:
            raise ResponseError('incomplete_response', '未收到完整的文本回答和 stop 完成标记。')
        return self.public()
