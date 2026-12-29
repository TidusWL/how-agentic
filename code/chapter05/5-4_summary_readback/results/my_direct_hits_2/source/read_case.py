"""对照摘要、查询与原文；--run 为当前一题生成新查询和新回答。"""
import argparse
import json
from pathlib import Path
import sys

import qa
from reading import coverage
from protocol import INPUT_CAP, answer_request, input_tokens
from summary import read, sha

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from materials import ROOT as RESOURCE_ROOT, resource_path

DEFAULT_BUNDLE = RESOURCE_ROOT / 'chapter05/5-4_summary_readback/recorded_cases'


def live_records(history, question, summary, plan, model, neighbors):
    from protocol import readback
    from reading import select
    if neighbors == 1:
        return readback(history, question, summary, plan, model)
    if input_tokens(answer_request(question, summary, model, plan=plan)) > INPUT_CAP:
        raise ValueError('摘要与草稿已经超过输入上限。')
    by_id = {r['id']: r for r in history}
    positions = {r['id']: i for i, r in enumerate(history)}
    candidates, searches = [], []
    for query in plan['queries']:
        _, ranking = select(history, query, 'retrieved', k=3)
        hits = [r for r in ranking if r['score'] > 0]
        searches.append({'query': query, 'hits': hits})
        candidates.extend(r['id'] for r in hits)
    selected, excluded = [], None
    for ident in dict.fromkeys(candidates):
        trial = sorted(selected+[by_id[ident]], key=lambda r: positions[r['id']])
        if input_tokens(answer_request(question, summary, model, plan=plan, records=trial)) > INPUT_CAP:
            excluded = ident
            break
        selected = trial
    return selected, {'searches': searches, 'selected_ids': [r['id'] for r in selected],
                      'neighbor_radius': 0, 'first_excluded': excluded}


def live_case(bundle, question_id, neighbors, output):
    sys.path.insert(0, str(HERE.parent/'shared'))
    from lesson_api import LessonAPI
    from protocol import plan_request, parse_plan, paired_requests
    from reading import score_answer
    metadata = verify_bundle(bundle)
    original = bundle/metadata['original']
    data = read(original/'inputs/data.json')
    summaries = read(original/'inputs/summaries.json')
    question = next((q for q in data['questions'] if q['id'] == question_id), None)
    if question is None:
        raise ValueError('题目不在本次材料中。')
    history, summary = data['histories'][question['conversation']], summaries[question['conversation']]
    with LessonAPI(output, HERE, 4, '摘要与回查：本次查询和回答',
                   [Path(__file__), HERE/'protocol.py', HERE/'reading.py']) as api:
        api.write(api.output/'materials.json', {'history': history, 'summary': summary, 'question': question})
        api.report['details'] = {'question': question, 'neighbor_radius': neighbors,
                                'bundle_sha256': sha(bundle/'bundle.json'),
                                'note': '摘要固定为已有材料，本次重新生成查询与回答；未重新生成摘要，不含标注原文组。'}
        initial = answer_request(question['question'], summary, api.model)
        if input_tokens(initial) > INPUT_CAP:
            raise ValueError('摘要输入超过当前上限。')
        text = api.call('仅摘要', initial)
        api.observe({'assessment': score_answer(text, qa.available_ids(initial), question['answer'])})
        request = plan_request(question['question'], summary, api.model)
        text = api.call('生成草稿与查询', request)
        plan = parse_plan(text, qa.available_ids(request))
        records, trace = live_records(history, question['question'], summary, plan, api.model, neighbors)
        api.write(api.output/'retrieval.json', {'plan': plan, 'trace': trace, 'records': records})
        requests = paired_requests(question['question'], summary, plan, records, api.model)
        for label, stage in [('检查草稿，不补材料', 'self_check'), ('查回原文后回答', 'readback')]:
            request = requests[stage]
            text = api.call(label, request, {'input_token_estimate': input_tokens(request),
                                            'selected_ids': trace['selected_ids'] if stage == 'readback' else []})
            api.observe({'assessment': score_answer(text, qa.available_ids(request), question['answer'])})


def verify_bundle(bundle):
    if bundle.resolve() == DEFAULT_BUNDLE.resolve():
        resource_path('chapter05/5-4_summary_readback/recorded_cases')
    metadata = read(bundle / "bundle.json")
    expected = metadata["files_sha256"]
    actual = {p.relative_to(bundle).as_posix(): sha(p) for p in bundle.rglob("*")
              if p.is_file() and p != bundle / "bundle.json" and "__pycache__" not in p.parts}
    if actual != expected:
        raise ValueError("案例材料缺失或内容变化，请重新准备对应版本的资源包")
    return metadata


def payload(request):
    return json.loads(request["messages"][1]["content"]) if request else None


def audit(bundle=DEFAULT_BUNDLE):
    """Read verified historical inputs and answers; execute only current code."""
    metadata = verify_bundle(bundle)
    report = read(bundle / metadata["reference_report"])
    report["bundle_sha256"] = sha(bundle / "bundle.json")
    return report


def remove_neighbors(case, bundle=DEFAULT_BUNDLE):
    """Keep the same recorded queries; assemble direct hits without neighbor expansion."""
    metadata = read(bundle / "bundle.json")
    original = bundle / metadata["original"]
    data = read(original / "inputs/data.json")
    summaries = read(original / "inputs/summaries.json")
    question = case["question"]
    history = data["histories"][question["conversation"]]
    summary = summaries[question["conversation"]]
    positions = {r["id"]: i for i, r in enumerate(history)}
    by_id = {r["id"]: r for r in history}
    row = case["branches"]["readback"]
    plan = case["branches"]["planner"]["parsed_plan"]
    model = row["actual_request"]["model"]
    ids = list(dict.fromkeys(h["id"] for search in row["trace"]["searches"] for h in search["hits"]))
    records, excluded = [], None
    for source_id in ids:
        trial = sorted(records + [by_id[source_id]], key=lambda r: positions[r["id"]])
        request = answer_request(question["question"], summary, model, plan=plan, records=trial)
        if input_tokens(request) > INPUT_CAP:
            excluded = source_id
            break
        records = trial
    request = answer_request(question["question"], summary, model, plan=plan, records=records)
    same = request == row["actual_request"]
    return {"question_id": question["id"], "repeat": case["repeat"], "neighbor_radius": 0,
            "queries": plan["queries"], "selected_ids": [r["id"] for r in records],
            "original_evidence_coverage": coverage([r["id"] for r in records], question["evidence"]),
            "estimated_input_tokens": input_tokens(request), "first_excluded_id": excluded,
            "actual_request": request, "matches_historical_request": same,
            "answer_status": "recorded_same_input" if same else "not_run_for_this_input",
            "historical_answer": row.get("score", {}).get("parsed") if same else None,
            "new_model_requests": 0}


def describe(case, attempts, *, show_records=False):
    question, repeat, branches = case["question"], case["repeat"], case["branches"]
    lines = [f'## {question["id"]} / 第 {repeat} 次', question["question"],
             f'回答前分组：{branches["planner"]["group"]}。完整四条件：{case["all_four_completed"]}。']
    for stage in qa.STAGES:
        row = branches[stage]
        lines += [f'\n### {stage}：{row["status"]}（采用 {row["source"]} 记录）']
        if "parsed_plan" in row:
            lines.append("草稿与查询：" + json.dumps(row["parsed_plan"], ensure_ascii=False))
        if row.get("score"):
            lines.append("公开回答：" + json.dumps(row["score"].get("parsed"), ensure_ascii=False))
            lines.append(f'词项 F1：{row["score"].get("lexical_f1")}，不代表语义正确率。')
        previous = [a for a in attempts if a["id"] == row["id"]]
        for attempt in previous:
            result = attempt["result"]
            lines.append(f'尝试 {attempt["source"]}：{result["status"]}；实际请求 {attempt["http_attempted"]}；'
                         f'返回总 token {(result.get("usage") or {}).get("total_tokens", "未知")}。')
        if stage == "readback" and row["actual_request"]:
            trace = row["trace"]
            lines.append("查询命中：" + json.dumps(trace["searches"], ensure_ascii=False))
            direct = {h["id"] for search in trace["searches"] for h in search["hits"]}
            lines.append("相邻扩展带入：" + ", ".join(i for i in trace["selected_ids"] if i not in direct))
            lines.append("实际装入：" + ", ".join(trace["selected_ids"]))
            lines.append("首次预算排除：" + json.dumps(trace["first_excluded"], ensure_ascii=False))
            lines.append("标注来源覆盖（评价侧）：" + json.dumps(row["original_evidence_coverage"], ensure_ascii=False))
            if show_records:
                for record in payload(row["actual_request"])["original_records"]:
                    lines.append(f'\n> {record["id"]} / {record["date"]} / {record["speaker"]}: {record["text"]}')
                    if record.get("caption"):
                        lines.append("> Image caption: " + record["caption"])
    selected = [a for a in attempts if a["question_id"] == question["id"] and a["repeat"] == repeat
                and a["http_attempted"]]
    known = [(a["result"].get("usage") or {}).get("total_tokens") for a in selected]
    lines.append(f'\n本题次实际请求 {len(selected)} 次；已返回总 token '
                 f'{sum(v for v in known if isinstance(v, (int, float)))}；'
                 f'{sum(not isinstance(v, (int, float)) for v in known)} 次用量未知。共享草稿只计一次。')
    lines.append("参考答案与标注来源只用于分析；实际输入以 report.json 中 actual_request 为准。")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=DEFAULT_BUNDLE)
    parser.add_argument("--question", default="conv-47-q45", help="题目编号；填写 all 查看全部题目")
    parser.add_argument("--repeat", type=int, choices=(1, 2), default=1)
    parser.add_argument("--show-records", action="store_true")
    parser.add_argument("--neighbors", type=int, choices=(0, 1), default=1,
                        help="设为 0 时只取直接命中的消息；--run 时使用本次生成的查询")
    parser.add_argument('--run', action='store_true', help='当前一题最多4次新请求，--output 为新结果目录')
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output is not None and args.output.exists():
        parser.error("Preserve earlier output; choose a new directory")
    if args.run:
        if not args.output or args.question == 'all':
            parser.error('--run 只处理一道题，并需要新的 --output 目录')
        live_case(args.bundle, args.question, args.neighbors, args.output)
        return
    report = audit(args.bundle)
    cases = [c for c in report["cases"] if args.question == "all" or
             (c["question"]["id"] == args.question and c["repeat"] == args.repeat)]
    if not cases:
        parser.error("Question is not in the frozen plan")
    text = "\n\n".join(describe(c, report["attempts"], show_records=args.show_records) for c in cases)
    if args.neighbors == 0:
        interventions = [remove_neighbors(c, args.bundle) for c in cases]
        report["neighbor_interventions"] = interventions
        text += "\n\n## 关闭相邻扩展后的新输入\n"
        for result in interventions:
            text += (f'\n{result["question_id"]} / {result["repeat"]}：'
                     f'选入 {result["selected_ids"]}；覆盖 {result["original_evidence_coverage"]}；'
                     f'答案状态 {result["answer_status"]}。\n')
        text += "上述四条件回答属于原输入。新输入不同，就没有对应实测答案；不能把旧回答移过来。\n"
    if args.output is not None:
        args.output.mkdir(parents=True, exist_ok=False)
        (args.output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf8")
        (args.output / "cases.md").write_text(text + "\n", "utf8")
    print(json.dumps(report["statistics"], ensure_ascii=False))
    print(text)


if __name__ == "__main__":
    main()
