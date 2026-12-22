"""Discover and select a model before starting a Chat Completions run."""
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_PROFILE = Path(__file__).with_name('provider.deepseek.json')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_endpoint(endpoint):
    parsed = urllib.parse.urlsplit(endpoint)
    if not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Endpoint must have a host and no embedded credentials, query or fragment')
    if parsed.scheme != 'https' and not (parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1', '::1')):
        raise ValueError('Use HTTPS, or HTTP on loopback')


class ChatService:
    def __init__(self, profile=DEFAULT_PROFILE):
        self.profile = json.loads(Path(profile).read_text(encoding='utf-8'))
        for field in ('chat_endpoint', 'models_endpoint'):
            validate_endpoint(self.profile[field])
        options = self.profile['request_options']
        if not isinstance(options, dict) or set(options) & {'model', 'messages', 'stream'}:
            raise ValueError('request_options must not override model, messages or stream')
        self.opener = urllib.request.build_opener(NoRedirect)

    def request(self, endpoint, payload=None):
        headers = {'Content-Type': 'application/json'}
        if os.environ.get('BOOK_API_KEY'):
            headers['Authorization'] = 'Bearer ' + os.environ['BOOK_API_KEY']
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None
        request = urllib.request.Request(endpoint, data=data, headers=headers)
        with self.opener.open(request, timeout=60) as response:
            return json.load(response)

    def discover(self):
        raw = self.request(self.profile['models_endpoint'])
        entries = raw.get('data', [])
        if not isinstance(entries, list) or not entries:
            raise ValueError('The models endpoint did not return a nonempty data list')
        if any(not isinstance(m, dict) or not isinstance(m.get('id'), str) or not m['id'] for m in entries):
            raise ValueError('Each model needs a nonempty id')
        self.discovery = {'queried_at': datetime.now(timezone.utc).isoformat(), 'response': raw}
        return entries

    @staticmethod
    def print_models(entries):
        for i, entry in enumerate(entries, 1):
            print(f"{i}. {entry['id']}  {entry.get('name', '')}")
        print('接口返回的可用模型不等于本教材已经验证过的模型。')

    def select(self, requested=None):
        entries = self.discover()
        self.print_models(entries)
        requested = requested or os.environ.get('BOOK_MODEL')
        if not requested:
            if not sys.stdin.isatty():
                raise ValueError('Choose a listed model explicitly with --model; no automatic fallback')
            choice = input('请输入模型编号或完整模型ID：').strip()
            if choice.isdigit() and 1 <= int(choice) <= len(entries):
                requested = entries[int(choice)-1]['id']
            else:
                requested = choice
        if requested not in {m['id'] for m in entries}:
            raise ValueError('Selected model is absent from the current list; query models and select again')
        self.model = requested
        self.settings = dict(self.profile['request_options'], model=requested, stream=False)
        return self

    def __call__(self, model_input):
        return self.request(self.profile['chat_endpoint'], dict(self.settings, messages=model_input))
