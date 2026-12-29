"""比较关联读取的已有输入和回答，也可调整邻居数量与输入预算。

默认查看已有回答；--run 用当前读取条件生成新回答，不代表总体效果。
"""
import argparse
import json
from pathlib import Path
import sys

import tiktoken

from protocol import read, sha
from retrieval import CONDITIONS, select

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from materials import ROOT as RESOURCE_ROOT, resource_path

BUNDLE = RESOURCE_ROOT / 'chapter05/5-3_relation_memory/recorded_cases'


def live_case(report, output):
    sys.path.insert(0, str(HERE.parent/'shared'))
    from lesson_api import LessonAPI
    from experiment import grade
    question = report['question']
    rows = [r for r in report['rows'] if r['condition'] in ('content', 'automatic')]
    with LessonAPI(output, HERE, 2, '关联读取：本次选入的依据与回答',
                   [Path(__file__), HERE/'retrieval.py', HERE/'experiment.py']) as api:
        api.report['details'] = {'question': question, 'neighbors': report['neighbors_per_seed'],
                                'input_budget': report['budget'], 'evidence_manifest_sha256': report['evidence_manifest_sha256'],
                                'note': '图连接来自已有模型建连，回答是本次生成；标注只参与检查。'}
        for row in rows:
            text = api.call(row['condition'], row['request'],
                           {'selected_ids': row['selected_ids'], 'input_token_estimate': row['input_estimate'],
                            'selection_trace': row['selection_trace']})
            api.observe({'assessment': grade(text, question, row['selected_ids'])})


def verify_bundle():
    resource_path('chapter05/5-3_relation_memory/recorded_cases')
    manifest = read(BUNDLE / 'manifest.json')
    for name, digest in manifest['files'].items():
        path = (BUNDLE / name).resolve()
        if not path.is_relative_to(BUNDLE.resolve()) or sha(path) != digest:
            raise ValueError('Recorded teaching evidence changed: '+name)
    for name, digest in manifest['selector_sha256'].items():
        if sha(HERE / name) != digest:
            raise ValueError('Selection algorithm changed; use the recorded version')
    return manifest


def compare(case='antecedent', neighbors=2, budget=1024):
    manifest = verify_bundle()
    if case not in manifest['cases'] or type(neighbors) is not int or neighbors < 0:
        raise ValueError('Choose a listed case and a nonnegative neighbor count')
    config = manifest['cases'][case]
    data, graphs, plan = (read(BUNDLE / name) for name in ('dataset.json', 'graphs.json', 'plan.json'))
    question = next(q for q in data['questions'] if q['id'] == config['question'])
    encoder = tiktoken.get_encoding('cl100k_base')
    rows = []
    for condition in CONDITIONS:
        selected = select(data['history'], question['question'], graphs[condition], plan['model'],
                          encoder, budget, plan['seeds'], neighbors)
        frozen = read(BUNDLE / 'inputs' / f"{question['id']}-{condition}.json")
        if neighbors == plan['neighbors_per_seed'] and budget == plan['budget']:
            if any(selected[k] != frozen[k] for k in selected):
                raise ValueError('Default assembly differs from the recorded input')
        attempt = BUNDLE / 'attempts' / f"{question['id']}-{condition}-r1"
        original_request = read(attempt / 'request.json')
        same = selected['request'] == original_request
        result = read(attempt / 'transport_result.json')
        answer = None
        if same and result['status'] == 'completed':
            answer = read(attempt / 'response.json')['choices'][0]['content']
        rows.append({'condition': condition, 'selected_ids': selected['selected_ids'],
            'records': selected['records'], 'input_estimate': selected['input_estimate'],
            'selection_trace': selected['selection_trace'], 'request': selected['request'],
            'matches_recorded_request': same,
            'recorded_status': result['status'] if same else 'not_run_for_this_input',
            'recorded_answer': answer})
    groups = []
    for row in rows:
        for group in groups:
            if row['request'] == group['request']:
                group['conditions'].append(row['condition'])
                break
        else:
            groups.append({'request': row['request'], 'conditions': [row['condition']]})
    focus = set(config['focus_records'])
    if case == 'incomplete_answer':
        focus.update(question['evidence'])
        focus.add('D19:12')
    return {'case': case, 'question': question, 'new_api_calls': 0, 'neighbors_per_seed': neighbors,
        'budget': budget, 'focus_records': [r for r in data['history'] if r['id'] in focus],
        'conditions_with_identical_requests': [g['conditions'] for g in groups],
        'rows': rows, 'evidence_manifest_sha256': sha(BUNDLE / 'manifest.json'),
        'scope': 'Historical answers are attached only to exact original requests; changed inputs have no new answer.'}


def display(report):
    print('问题：'+report['question']['question'])
    print(f"每个起点的邻居名额：{report['neighbors_per_seed']}；输入估算上限：{report['budget']}；新增 API 调用：0")
    print('\n对照原文（各组未必全部选入）：')
    for record in report['focus_records']:
        print(f"{record['id']} {record['speaker']}：{record['text']}")
    for row in report['rows']:
        print(f"\n{row['condition']}：{len(row['selected_ids'])} 条记录，估算 {row['input_estimate']} token")
        if row['recorded_status'] == 'not_run_for_this_input':
            print('输入已改变：未调用模型，不能沿用旧答案。')
        elif row['recorded_answer'] is not None:
            print('历史模型回答：'+row['recorded_answer'])
        else:
            print('历史请求状态：'+row['recorded_status']+'；没有可用答案。')
        present = [r['id'] for r in report['focus_records'] if r['id'] in row['selected_ids']]
        absent = [r['id'] for r in report['focus_records'] if r['id'] not in row['selected_ids']]
        print('关键原文已选入：'+', '.join(present)+'；未选入：'+(', '.join(absent) or '无'))
    print('\n请求完全相同的分组：'+json.dumps(report['conditions_with_identical_requests'], ensure_ascii=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', choices=('antecedent', 'same_input', 'incomplete_answer'), default='antecedent')
    parser.add_argument('--neighbors', type=int, default=2)
    parser.add_argument('--budget', type=int, default=1024)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--run', action='store_true', help='使用当前读取条件调用模型，--output 为新的结果目录')
    args = parser.parse_args()
    if args.run and not args.output:
        parser.error('--run 需要新的 --output 目录')
    if args.output and (args.output.exists() or args.output.resolve().is_relative_to(BUNDLE.resolve())):
        parser.error('Use a fresh output outside the recorded evidence bundle')
    report = compare(args.case, args.neighbors, args.budget)
    if args.run:
        live_case(report, args.output)
        raise SystemExit(0)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open('x', encoding='utf8') as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write('\n')
    display(report)
