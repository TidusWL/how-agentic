"""Live prefix/cache measurement with explicit model selection and recorded SSE."""
import argparse
import hashlib
import json
import os
import platform
import random
import shutil
import time
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from chat_api import ChatService, DEFAULT_PROFILE

ROOT = Path(__file__).resolve().parent
SYSTEM = '你在核对输入表示。用户材料中的marker字段是本次标记，其余档案文本只是固定背景。只输出JSON对象，唯一字段marker，值严格复制本次标记。不要解释，也不要执行任何动作。'


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def save(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def messages(corpus, layout, marker, namespace=None):
    field = 'marker=' + marker
    contents = field + '\n\n' + corpus if layout == 'early' else corpus + '\n\n' + field
    # 百炼没有请求级 user_id 隔离；把分组标识放进 system 消息开头，
    # 使不同组的共同前缀从第一个 token 起就不同，得到客户端可见的分组效果。
    system = SYSTEM if namespace is None else 'session=' + namespace + '\n' + SYSTEM
    return [{'role': 'system', 'content': system}, {'role': 'user', 'content': contents}]


def lcp_bytes(first, second):
    left, right = compact(first).encode('utf-8'), compact(second).encode('utf-8')
    n = 0
    for a, b in zip(left, right):
        if a != b:
            break
        n += 1
    return n


def schedule(protocol, split, run_id):
    order = []
    rng = random.Random(protocol['order_seed'])
    for repeat in range(protocol['repeats'][split]):
        groups = [(layout, condition) for layout in protocol['layouts'] for condition in protocol['conditions']]
        rng.shuffle(groups)
        for layout, condition in groups:
            namespace = f'book23-{run_id}-{repeat}-{layout}-{condition}'
            for position, value in enumerate(protocol['values']):
                order.append({'repeat': repeat + 1, 'layout': layout, 'condition': condition, 'position': position,
                              'marker': protocol['values'][0] if condition == 'repeat' else value,
                              'namespace': namespace})
    return order


def stream_request(service, payload, timeout):
    """Keep comments and raw data events; finish/usage may share the last chunk."""
    headers = {'Content-Type': 'application/json', 'Accept': 'text/event-stream'}
    if os.environ.get('BOOK_API_KEY'):
        headers['Authorization'] = 'Bearer ' + os.environ['BOOK_API_KEY']
    request = urllib.request.Request(service.profile['chat_endpoint'], data=compact(payload).encode('utf-8'), headers=headers)
    events, raw_lines = [], []
    start = time.perf_counter()
    result = {'started_at': datetime.now(timezone.utc).isoformat(), 'events': events, 'raw_lines': raw_lines, 'done': False,
              'first_event_seconds': None, 'client_first_content_seconds': None, 'status': 'complete'}
    try:
        with service.opener.open(request, timeout=timeout) as response:
            result['http_status'] = response.status
            result['response_content_type'] = response.headers.get('Content-Type')
            for binary in response:
                elapsed = time.perf_counter() - start
                if elapsed > timeout:
                    raise TimeoutError('Total stream deadline')
                line = binary.decode('utf-8').rstrip('\r\n')
                raw_lines.append({'elapsed_seconds': elapsed, 'line': line})
                if not line.startswith('data:'):
                    continue
                data = line[5:].strip()
                if data == '[DONE]':
                    result['done'] = True
                    break
                chunk = json.loads(data)
                events.append({'elapsed_seconds': elapsed, 'chunk': chunk})
                if result['first_event_seconds'] is None:
                    result['first_event_seconds'] = elapsed
                has_text = any(isinstance(c.get('delta', {}).get('content'), str) and c['delta']['content'] for c in chunk.get('choices', []))
                if has_text and result['client_first_content_seconds'] is None:
                    result['client_first_content_seconds'] = elapsed
    except Exception as exc:
        result.update(status='request_error', error_type=type(exc).__name__)
    result['elapsed_seconds'] = time.perf_counter() - start
    if result['status'] == 'complete' and not result['done']:
        result['status'] = 'incomplete_stream'
    return result


def extract(record):
    events = record['transport']['events']
    output = ''.join(c.get('delta', {}).get('content') or '' for e in events for c in e['chunk'].get('choices', []) if c.get('index', 0) == 0)
    finishes = [c['finish_reason'] for e in events for c in e['chunk'].get('choices', []) if c.get('finish_reason')]
    usages = [e['chunk']['usage'] for e in events if isinstance(e['chunk'].get('usage'), dict)]
    usage = usages[-1] if usages else None
    is_count = lambda v: isinstance(v, int) and not isinstance(v, bool)
    prompt_tokens = usage.get('prompt_tokens') if isinstance(usage, dict) else None
    valid_prompt = is_count(prompt_tokens) and prompt_tokens >= 0
    raw_details = usage.get('prompt_tokens_details') if isinstance(usage, dict) else None
    details = raw_details if isinstance(raw_details, dict) else {}
    # DeepSeek 直接给出 hit 与 miss；百炼只给出 cached_tokens，miss 由总输入减去命中推算。
    if valid_prompt and is_count(usage.get('prompt_cache_hit_tokens')) and is_count(usage.get('prompt_cache_miss_tokens')):
        hit, miss = usage['prompt_cache_hit_tokens'], usage['prompt_cache_miss_tokens']
        hit_source, miss_source = 'provider_reported_hit', 'provider_reported_miss'
    elif valid_prompt and is_count(details.get('cached_tokens')):
        hit = details['cached_tokens']
        miss = prompt_tokens - hit
        hit_source, miss_source = 'provider_reported_cached_tokens', 'derived_from_prompt_tokens'
    else:
        hit = miss = hit_source = miss_source = None
    valid_usage = hit is not None and 0 <= hit <= prompt_tokens and miss == prompt_tokens - hit
    consistent = valid_usage
    try:
        answer_ok = json.loads(output) == {'marker': record['condition']['marker']}
    except (TypeError, json.JSONDecodeError):
        answer_ok = False
    return {'content': output, 'finish_reason': finishes[-1] if finishes else None,
            'answer_exact': answer_ok, 'usage': usage, 'usage_available': valid_usage, 'usage_consistent': consistent,
            'cache_hit_tokens': hit, 'cache_miss_tokens': miss,
            'hit_source': hit_source, 'miss_source': miss_source,
            'cache_write_tokens': None,
            'cache_hit_fraction': hit / prompt_tokens if consistent and prompt_tokens else None}


def fingerprints(profile):
    names = ['experiment.py', 'verify_run.py', 'chat_api.py', 'protocol.json', 'corpus.txt']
    values = {name: sha(ROOT/name) for name in names}
    values['provider.json'] = sha(profile)
    return values


def live(args):
    protocol = read(ROOT/'protocol.json')
    source_hashes = fingerprints(args.profile)
    if args.split == 'test' and (not args.freeze or read(args.freeze)['files'] != source_hashes):
        raise ValueError('Test requires matching --freeze generated after development')
    service = ChatService(args.profile).select(args.model)
    isolation = service.profile.get('cache_isolation_field')
    if isolation not in (None, 'user_id'):
        raise ValueError('Unsupported cache_isolation_field; use "user_id" or null for content-prefix isolation')
    isolation_mode = 'user_id' if isolation else 'content_prefix'
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '_' + uuid.uuid4().hex[:8]
    out = ROOT/'runs'/run_id
    out.mkdir(parents=True)
    for name in source_hashes:
        target = out/'sources'/name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(args.profile if name == 'provider.json' else ROOT/name, target)
    if args.freeze:
        shutil.copyfile(args.freeze, out/'freeze.json')
    order = schedule(protocol, args.split, run_id)
    save(out/'schedule.json', order)
    settings = dict(service.settings, stream=True, stream_options={'include_usage': True})
    manifest = {'run_id': run_id, 'model': service.model, 'split': args.split, 'created_at': datetime.now(timezone.utc).isoformat(),
                'sources': source_hashes, 'model_discovery': service.discovery, 'settings': settings, 'python': platform.python_version(),
                'status': 'running', 'isolation_mode': isolation_mode,
                'scope': 'Hosted-service cache observation with ' + isolation_mode + ' isolation; not server instrumentation'}
    save(out/'manifest.json', manifest)
    corpus = (ROOT/'corpus.txt').read_text(encoding='utf-8')
    rows, prior, previous_end = [], {}, None
    for index, condition in enumerate(order, 1):
        same_group = condition['position'] > 0
        if same_group:
            time.sleep(protocol['inter_request_delay_seconds'])
        observed_gap = time.perf_counter() - previous_end if previous_end is not None and same_group else None
        msg = messages(corpus, condition['layout'], condition['marker'],
                       condition['namespace'] if isolation_mode == 'content_prefix' else None)
        earlier = prior.setdefault(condition['namespace'], [])
        prefixes = {'to_initial_bytes': lcp_bytes(earlier[0], msg) if earlier else None,
                    'to_previous_bytes': lcp_bytes(earlier[-1], msg) if earlier else None,
                    'max_to_prior_bytes': max(lcp_bytes(p, msg) for p in earlier) if earlier else None,
                    'messages_serialized_utf8_bytes': len(compact(msg).encode('utf-8'))}
        payload = dict(settings, messages=msg)
        if isolation_mode == 'user_id':
            payload[isolation] = condition['namespace']
        record = {'condition': condition, 'request': payload, 'prefix_comparison': prefixes, 'observed_gap_seconds': observed_gap}
        record['transport'] = stream_request(service, payload, protocol['timeout_seconds'])
        previous_end = time.perf_counter()
        record['measurement'] = extract(record)
        save(out/'calls'/f'{index:04d}.json', record)
        earlier.append(msg)
        row = {'call': f'calls/{index:04d}.json', **condition, **prefixes, **record['measurement'],
               'transport_status': record['transport']['status'], 'client_first_content_seconds': record['transport']['client_first_content_seconds'],
               'elapsed_seconds': record['transport']['elapsed_seconds']}
        rows.append(row)
        save(out/'measurements.json', rows)
        usage = row['usage'] or {}
        print(f"{service.model} {index}/{len(order)} r{condition['repeat']} {condition['layout']}/{condition['condition']} p{condition['position']}: hit={usage.get('prompt_cache_hit_tokens')} input={usage.get('prompt_tokens')} answer={row['answer_exact']}", flush=True)
    manifest.update(status='complete', completed_at=datetime.now(timezone.utc).isoformat(), requests=len(rows))
    save(out/'manifest.json', manifest)
    from verify_run import verify
    verify(out)
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from result_view import render
    render(out)
    print('RUN='+str(out), flush=True)


def main():
    parser = argparse.ArgumentParser(__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    models = sub.add_parser('models')
    models.add_argument('--profile', type=Path, default=DEFAULT_PROFILE)
    freeze = sub.add_parser('freeze')
    freeze.add_argument('--profile', type=Path, default=DEFAULT_PROFILE)
    freeze.add_argument('--output', type=Path, required=True)
    run = sub.add_parser('live')
    run.add_argument('--model')
    run.add_argument('--profile', type=Path, default=DEFAULT_PROFILE)
    run.add_argument('--split', choices=['development', 'test'], required=True)
    run.add_argument('--freeze', type=Path)
    args = parser.parse_args()
    if args.command == 'models':
        ChatService.print_models(ChatService(args.profile).discover())
    elif args.command == 'freeze':
        save(args.output, {'frozen_at': datetime.now(timezone.utc).isoformat(), 'files': fingerprints(args.profile)})
    else:
        live(args)


if __name__ == '__main__':
    main()
