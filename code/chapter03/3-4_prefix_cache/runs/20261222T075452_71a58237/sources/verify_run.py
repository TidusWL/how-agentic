"""Reconstruct frozen requests, raw SSE events, prefix measurements and usage."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def audit(out):
    out = Path(out)
    manifest = read(out/'manifest.json')
    assert manifest['status'] == 'complete'
    for name, digest in manifest['sources'].items():
        assert hashlib.sha256((out/'sources'/name).read_bytes()).hexdigest() == digest, 'Source changed: '+name
    if manifest['split'] == 'test':
        frozen = read(out/'freeze.json')
        assert frozen['files'] == manifest['sources'] and frozen['frozen_at'] <= manifest['created_at']
    spec = importlib.util.spec_from_file_location('frozen_experiment23', out/'sources/experiment.py')
    experiment = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(experiment)
    protocol = read(out/'sources/protocol.json')
    profile = read(out/'sources/provider.json')
    isolation_mode = manifest.get('isolation_mode', 'user_id')
    expected_settings = dict(profile['request_options'], model=manifest['model'], stream=True, stream_options={'include_usage': True})
    assert manifest['settings'] == expected_settings
    assert manifest['model'] in {m['id'] for m in manifest['model_discovery']['response']['data']}
    schedule = experiment.schedule(protocol, manifest['split'], manifest['run_id'])
    assert read(out/'schedule.json') == schedule
    rows = read(out/'measurements.json')
    paths = sorted((out/'calls').glob('*.json'))
    assert len(paths) == len(rows) == len(schedule) == manifest['requests']
    corpus = (out/'sources/corpus.txt').read_text(encoding='utf-8')
    prior = {}
    consistent, completed, exact, positive = 0, 0, 0, 0
    for index, (path, row, condition) in enumerate(zip(paths, rows, schedule), 1):
        assert path.name == f'{index:04d}.json'
        record = read(path)
        assert record['condition'] == condition
        msg = experiment.messages(corpus, condition['layout'], condition['marker'],
                                  condition['namespace'] if isolation_mode == 'content_prefix' else None)
        expected_request = dict(expected_settings, messages=msg)
        if profile.get('cache_isolation_field'):
            expected_request[profile['cache_isolation_field']] = condition['namespace']
        assert record['request'] == expected_request, 'Request mismatch / isolation changed'
        past = prior.setdefault(condition['namespace'], [])
        prefixes = {'to_initial_bytes': experiment.lcp_bytes(past[0], msg) if past else None,
                    'to_previous_bytes': experiment.lcp_bytes(past[-1], msg) if past else None,
                    'max_to_prior_bytes': max(experiment.lcp_bytes(p, msg) for p in past) if past else None,
                    'messages_serialized_utf8_bytes': len(experiment.compact(msg).encode('utf-8'))}
        assert record['prefix_comparison'] == prefixes, 'Client prefix mismatch'
        if condition['position']:
            assert record['observed_gap_seconds'] >= protocol['inter_request_delay_seconds'], 'Gap too short'
        else:
            assert record['observed_gap_seconds'] is None
        past.append(msg)
        transport = record['transport']
        events, done = [], False
        timestamps = [r['elapsed_seconds'] for r in transport['raw_lines']]
        assert timestamps == sorted(timestamps) and all(0 <= t <= transport['elapsed_seconds'] for t in timestamps)
        for raw in transport['raw_lines']:
            if raw['line'].startswith('data:'):
                text = raw['line'][5:].strip()
                if text == '[DONE]':
                    done = True
                    break
                try:
                    chunk = json.loads(text)
                except json.JSONDecodeError:
                    assert transport['status'] == 'request_error'
                    break
                events.append({'elapsed_seconds': raw['elapsed_seconds'], 'chunk': chunk})
        assert events == transport['events'] and done == transport['done'], 'Raw SSE disagrees with parsed events'
        first_event = events[0]['elapsed_seconds'] if events else None
        content_times = [e['elapsed_seconds'] for e in events if any(isinstance(c.get('delta', {}).get('content'), str) and c['delta']['content'] for c in e['chunk'].get('choices', []))]
        first_content = content_times[0] if content_times else None
        assert transport['first_event_seconds'] == first_event and transport['client_first_content_seconds'] == first_content, 'Timing origin mismatch'
        measurement = experiment.extract(record)
        assert measurement == record['measurement'], 'Response/usage interpretation changed'
        expected_row = {'call': f'calls/{index:04d}.json', **condition, **prefixes, **measurement,
                        'transport_status': transport['status'], 'client_first_content_seconds': first_content, 'elapsed_seconds': transport['elapsed_seconds']}
        assert row == expected_row, 'Measurements changed'
        consistent += bool(measurement['usage_consistent'])
        completed += transport['status'] == 'complete'
        exact += bool(measurement['answer_exact'])
        positive += bool(measurement['usage_consistent'] and (measurement.get('cache_hit_tokens') or 0) > 0)
    return {'status': 'passed', 'requests': len(rows), 'groups': len(prior), 'transport_completed': completed,
            'usage_consistent': consistent, 'answer_exact': exact, 'positive_hit_requests': positive,
            'isolation_mode': isolation_mode,
            'scope': 'Record consistency; cannot prove backend cache writes, isolation implementation or causality',
            'checks': ['source_freeze', 'live_model_list', 'condition_coverage', 'payload_and_isolation', 'raw_sse', 'first_content_timing', 'local_byte_prefix', 'provider_usage_fields']}


def verify(out):
    out = Path(out)
    try:
        result = audit(out)
    except Exception as exc:
        result = {'status': 'failed', 'error_type': type(exc).__name__, 'message': str(exc)}
        (out/'verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        raise
    (out/'verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument('run', type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.run), ensure_ascii=False, indent=2))
