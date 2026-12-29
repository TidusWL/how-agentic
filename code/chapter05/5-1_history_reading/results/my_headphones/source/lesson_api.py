"""Small real-API lessons: new inputs, bounded requests, inspectable answers.

No retries or silent reuse of old answers. The experiment owns selection and
evaluation; this module only handles configuration, calls and presentation.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import time
import sys
from urllib.parse import urlsplit

from dotenv import load_dotenv
import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from chat_response import TextResponse, ResponseError


def fenced(value):
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2)
    fence = '`' * max(3, 1 + max((len(m[0]) for m in re.finditer(r'`+', text)), default=0))
    return fence+'text\n'+text+'\n'+fence


def render_report(output, report, key=''):
    """Readable view; report.json and request files retain the complete evidence."""
    names = {'recent': '近期消息', 'full': '完整历史', 'retrieved': '按问题检索',
             'content': '内容检索', 'automatic': '自动关联扩展'}
    states = {'running': '进行中', 'completed': '已完成', 'failed': '已停止',
              'started': '结果尚未确认', 'http_error': '服务返回错误',
              'transport_error': '连接未完成', 'invalid_response': '响应无法解析',
              'incomplete_response': '回答未完整结束', 'empty_response': '服务未返回答案',
              'upstream_error': '服务在正文中报告错误', 'response_too_large': '响应超过上限'}
    details = report.get('details', {})
    question = details.get('question', '')
    if isinstance(question, dict):
        question = question.get('question', '')
    usage = report['usage']
    lines = ['# '+report['title'], '', question, '',
             f"状态：{states.get(report['status'], report['status'])}。已开始 {usage['requests_started']}/{report['request_cap']} 次请求，"
             f"已报告 {usage['reported_total_tokens']} token，{usage['requests_with_unknown_usage']} 次用量未知。", '',
             '先核对选入的材料，再读本次回答。来源覆盖与词项匹配帮助定位问题，不能代替内容检查。', '']
    for index, row in enumerate(report['calls'], 1):
        observation = row.get('observation', {})
        lines += ['## '+names.get(row['label'], row['label']), '',
                  '请求状态：'+states.get(row['status'], row['status'])+'。', '']
        if 'selected_ids' in observation:
            ids = observation['selected_ids']
            shown = ids if len(ids) <= 24 else ids[:12]
            lines += [f"选入原文：{len(ids)} 条。"+('编号：'+', '.join(shown)+'。' if shown else '')
                      +('这里只列前十二条，完整内容见本组实际请求。' if len(ids) > 24 else ''), '']
        if 'input_token_estimate' in observation:
            lines += [f"输入长度：{observation['input_token_estimate']} 个估算 token。", '']
        coverage = observation.get('coverage', {})
        if coverage:
            wanted = coverage.get('annotated_evidence_ids', [])
            found = coverage.get('covered_ids', [])
            lines += [f"标注来源进入输入：{len(found)}/{len(wanted)}。未选入："
                      +(', '.join(x for x in wanted if x not in found) or '无')+'。', '']
        if row.get('content') is not None:
            lines += ['本次公开回答：', '', fenced(row['content']), '']
        elif row['status'] == 'started':
            lines += ['结果尚未确认，请先检查原请求是否结束，避免重复调用。', '']
        else:
            lines += ['本组没有完整可用的回答，已有输入与失败状态保留。', '']
        assessment = observation.get('assessment', {})
        if 'format_valid' in assessment:
            lines += ['回答格式：'+('可解析' if assessment['format_valid'] else '未满足格式要求')+'。', '']
        if assessment.get('unavailable_citations'):
            lines += ['回答引用了输入中不存在的编号：'+', '.join(assessment['unavailable_citations'])+'。', '']
        lines += [f'[查看本组实际请求]({index:02d}/request.json) · [查看响应与检查]({index:02d}/response.json)', '']
    if details.get('note'):
        lines += [details['note'], '']
    lines += ['完整读取轨迹和判据保存在 [report.json](report.json)。这些是本次运行的结果，不代表总体效果。', '']
    text = '\n'.join(lines)
    if key:
        text = text.replace(key, '[REDACTED]')
    (Path(output)/'RESULTS.md').write_text(text, encoding='utf-8')


class LessonAPI:
    def __init__(self, output, config_dir, cap, title, sources=()):
        load_dotenv(Path(config_dir)/'.env', override=False)
        self.key = os.getenv('LLM_API_KEY', '')
        self.model = os.getenv('LLM_MODEL_ID', '')
        base = os.getenv('LLM_BASE_URL', '').rstrip('/')
        url = urlsplit(base)
        if not (self.key and self.model and url.hostname):
            raise ValueError('请配置 LLM_BASE_URL、LLM_MODEL_ID、LLM_API_KEY，再运行 --run。')
        if url.username or url.password or url.query or url.fragment:
            raise ValueError('API 地址不能包含凭据、查询参数或片段。')
        if url.scheme != 'https' and not (url.scheme == 'http' and url.hostname in ('127.0.0.1', 'localhost', '::1')):
            raise ValueError('远端 API 应使用 HTTPS；本机测试服务可以使用 HTTP。')
        if base.endswith('/chat/completions'):
            raise ValueError('请填写 API 前缀，程序会追加 /chat/completions。')
        if type(cap) is not int or not 1 <= cap <= 6:
            raise ValueError('单案例调用上限必须在 1–6 之间。')
        self.endpoint = base+'/chat/completions'
        self.output = Path(output).resolve()
        self.output.mkdir(parents=True, exist_ok=False)
        self.cap = cap
        self.report = {'title': title, 'mode': 'fresh_api_case', 'status': 'running',
                       'model': self.model, 'endpoint': self.endpoint,
                       'request_cap': cap, 'automatic_retries': 0, 'calls': [], 'details': {}}
        directory = self.output/'source'
        directory.mkdir()
        fingerprints = {}
        for source in (Path(__file__), Path(__file__).resolve().parents[2]/"chat_response.py", *map(Path, sources)):
            content = source.read_bytes()
            (directory/source.name).write_bytes(content)
            fingerprints[source.name] = hashlib.sha256(content).hexdigest()
        self.report['source_sha256'] = fingerprints
        self.save()

    def write(self, path, value):
        text = json.dumps(value, ensure_ascii=False, indent=2).replace(self.key, '[REDACTED]')
        tmp = path.with_suffix(path.suffix+'.tmp')
        tmp.write_text(text, encoding='utf-8')
        tmp.replace(path)

    def save(self):
        calls = self.report['calls']
        known = [r['usage']['total_tokens'] for r in calls
                 if type(r.get('usage', {}).get('total_tokens')) is int]
        self.report['usage'] = {'requests_started': len(calls), 'reported_total_tokens': sum(known),
                                'requests_with_unknown_usage': len(calls)-len(known)}
        self.write(self.output/'report.json', self.report)
        render_report(self.output, self.report, self.key)

    def call(self, label, request, observation=None):
        if len(self.report['calls']) >= self.cap:
            raise ValueError('本案例的调用额度已用完。')
        body = json.loads(json.dumps(request))
        body['model'] = self.model
        row = {'label': label, 'status': 'started', 'usage': {},
               'observation': observation or {}}
        self.report['calls'].append(row)
        number = len(self.report['calls'])
        folder = self.output/f'{number:02d}'
        folder.mkdir()
        self.write(folder/'request.json', body)
        self.save()  # Persist the attempt before HTTP; crashes remain visibly unknown.
        start = time.perf_counter()
        decoder = None
        try:
            with httpx.Client(timeout=httpx.Timeout(120, connect=15), follow_redirects=False) as client:
                response = client.post(self.endpoint, headers={'Authorization': 'Bearer '+self.key}, json=body)
            row['http_status'] = response.status_code
            if response.status_code != 200:
                row['status'] = 'http_error'
                raise ValueError('模型服务返回 HTTP '+str(response.status_code)+'，未自动重试。')
            row['content_type'] = response.headers.get('content-type', '')
            decoder = TextResponse(row['content_type'])
            row['protocol'] = decoder.protocol
            decoder.feed(response.content)
            raw = decoder.finish()
            usage = raw.get('usage') or {}
            row['usage'] = {k: v for k, v in usage.items() if type(v) in (int, float)}
            choice = raw['choices'][0]
            row['finish_reason'] = choice.get('finish_reason')
            content = choice['message'].get('content')
            # Public completion only; provider error bodies/headers/reasoning are not persisted.
            if isinstance(content, str):
                row['content'] = content.replace(self.key, '[REDACTED]')
            if choice.get('finish_reason') != 'stop' or not isinstance(content, str) or not content.strip():
                row['status'] = 'incomplete_response'
                raise ValueError('回复没有完整结束，已保留公开内容与用量。')
            row['status'] = 'completed'
            return row['content']
        except Exception as error:
            if decoder is not None:
                row['usage'] = decoder.usage
                row['content'] = ''.join(decoder.content).replace(self.key, '[REDACTED]')
            if isinstance(error, ResponseError):
                row['status'] = error.code
            if row['status'] == 'started':
                row['status'] = 'transport_error' if isinstance(error, httpx.HTTPError) else 'invalid_response'
            row['error_type'] = type(error).__name__
            raise ValueError('本次请求未完成：'+row['status']+'；未自动重试，请查看 RESULTS.md。') from None
        finally:
            row['elapsed_seconds'] = round(time.perf_counter()-start, 3)
            self.write(folder/'response.json', row)
            self.save()

    def observe(self, value):
        self.report['calls'][-1]['observation'].update(value)
        # Keep the per-call view consistent with the assessed report.
        folder = self.output/f"{len(self.report['calls']):02d}"
        self.write(folder/'response.json', self.report['calls'][-1])
        self.save()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        self.report['status'] = 'failed' if kind else 'completed'
        if kind:
            self.report['error_type'] = kind.__name__
        self.save()
        print('本次结果：'+str(self.output/'RESULTS.md'))
        return False
