"""查看材料、调整读取，再用 --run 对当前一题生成新回答。"""
import argparse
import json
from pathlib import Path
import sys

from budget import select_budget
from explain_budget import explain
from inspect_case import describe
import reading
from run import HERE, read, sha

sys.path.insert(0, str(HERE.parents[1]))
from materials import ROOT as RESOURCE_ROOT, resource_path

DEFAULT_BUNDLE = RESOURCE_ROOT / 'chapter05/5-1_history_reading/recorded_cases'


def live_case(report, question_id, ceiling, output):
    sys.path.insert(0, str(HERE.parent/'shared'))
    from lesson_api import LessonAPI
    from budget import estimate
    question = next(q for q in report['data']['questions'] if q['id'] == question_id)
    history = report['data']['histories'][question['conversation']]
    conditions = ('recent', 'retrieved') if ceiling is not None else reading.CONDITIONS
    # Build and check every input before the first paid request.
    inputs = []
    for condition in conditions:
        if ceiling is None:
            records, ranking = reading.select(history, question['question'], condition)
            trace = {'ranking': ranking}
        else:
            records, trace = select_budget(history, question['question'], condition, ceiling)
        messages = reading.messages(question['question'], records)
        size = estimate(messages)
        if size > 60000:
            raise ValueError('当前输入超过 60,000 个估算 token，请设置较小预算。')
        inputs.append((condition, records, messages, trace, size))
    with LessonAPI(output, HERE, len(inputs), '历史读取：同一问题的本次回答',
                   [Path(__file__), HERE/'reading.py', HERE/'budget.py']) as api:
        api.write(api.output/'materials.json', {'question': question, 'history': history})
        api.report['details'] = {'question': question['question'], 'reference_answer': question['answer'],
                                 'reference_sources': question['evidence'], 'input_budget': ceiling,
                                 'note': '参考答案只用于检查，不进入模型请求；同次数不等于同 token。'}
        for condition, records, messages, trace, size in inputs:
            ids = [r['id'] for r in records]
            text = api.call(condition, {'messages': messages, 'temperature': 0, 'max_tokens': 4096},
                            {'selected_ids': ids, 'input_token_estimate': size, 'selection': trace})
            api.observe({'coverage': reading.coverage(ids, question['evidence']),
                         'assessment': reading.score_answer(text, ids, question['answer'])})


def verify_bundle(bundle):
    if bundle.resolve() == DEFAULT_BUNDLE.resolve():
        resource_path('chapter05/5-1_history_reading/recorded_cases')
    metadata = read(bundle / "bundle.json")
    actual = {p.relative_to(bundle).as_posix(): sha(p) for p in bundle.rglob("*")
              if p.is_file() and p != bundle / "bundle.json" and "__pycache__" not in p.parts}
    if actual != metadata["files_sha256"]:
        raise ValueError("案例材料缺失或内容变化，请重新准备对应版本的资源包")
    return metadata


def audit(bundle=DEFAULT_BUNDLE):
    """Read verified historical data, without importing archived programs."""
    metadata = verify_bundle(bundle)
    report = read(bundle / metadata["reference_report"])
    report["bundle_sha256"] = sha(bundle / "bundle.json")
    return report


def assemble(report, question_id, repeat, ceiling, bundle=DEFAULT_BUNDLE):
    """Change only the input ceiling; keep the question, model and template fixed."""
    data = report["data"]
    question = next((q for q in data["questions"] if q["id"] == question_id), None)
    if question is None:
        raise ValueError("Unknown question ID")
    history = data["histories"][question["conversation"]]
    budget_report = report["reports"]["budget"]
    metadata = read(bundle / "bundle.json")
    batch = bundle / metadata["budget_batch"]
    variants = []
    for policy in ("recent", "retrieved"):
        records, details = select_budget(history, question["question"], policy, ceiling)
        ids = [r["id"] for r in records]
        request = {"model": budget_report["config"]["model"], "temperature": 0,
                   "max_tokens": 4096, "tool_choice": "none",
                   "messages": reading.messages(question["question"], records)}
        matching = []
        for row in budget_report["results"]:
            if row["question_id"] != question_id or row["repeat"] != repeat or row["policy"] != policy:
                continue
            wire = batch / row["id"] / "wire_request.json"
            if wire.exists() and read(wire) == request:
                matching.append({"record_id": row["id"], "status": row["status"],
                                 "public_answer": row.get("answer"), "assessment": row.get("assessment")})
        variants.append({"policy": policy, "budget": ceiling, "selected_ids": ids, **details,
                         "coverage": reading.coverage(ids, question["evidence"]), "request": request,
                         "answer_status": "recorded_same_input" if matching else "not_run_for_this_input",
                         "matching_recorded_results": matching, "new_model_requests": 0})
    return {"question_id": question_id, "repeat": repeat, "variants": variants,
            "source_ranks": explain(data, question_id, ceiling)}


def text_case(case):
    lines = [f'### {case["question_id"]} / 第 {case["repeat"]} 次', case["question"]]
    for row in case["conditions"]:
        lines += [f'\n{row["condition"]}: {row["status"]}；读取 {row["selected_message_count"]} 条；'
                  f'估算输入 {row["input_estimate"]} token；标注来源覆盖 {row["coverage"]["recall"]:.3f}。',
                  "公开回答：" + str(row["public_answer"]),
                  f'本次返回总 token：{(row["usage"] or {}).get("total_tokens", "未知")}。']
        for source in row["sources"]:
            message = source["message"]
            lines.append(f'> {message["id"]} / 入实际输入={source["present_in_actual_input"]} / '
                         f'标注来源={source["annotated_source"]} / 回答引用={source["cited_by_answer"]}: '
                         f'{message["text"]}')
    lines.append("参考答案及标注原文在输入选择后才用于核对；这里展示来源不等于模型当时看到了它。")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=DEFAULT_BUNDLE)
    parser.add_argument("--question", default="conv-47-q45", help="题目编号；填写 all 查看全部题目")
    parser.add_argument("--repeat", type=int, choices=(1, 2), default=2)
    parser.add_argument("--budget", type=int, help="设置输入估算上限；--run 时比较同预算的近期与检索读取")
    parser.add_argument("--run", action="store_true", help="对当前一题实际调用模型，须指定新的 --output 目录")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error("Preserve earlier output; choose a new directory")
    if args.run and (not args.output or args.question == 'all'):
        parser.error('--run 只运行一道题，并需要新的 --output 目录')
    report = audit(args.bundle)
    ids = [q["id"] for q in report["data"]["questions"]]
    if args.question != "all" and args.question not in ids:
        parser.error("Question is not in the frozen plan")
    if args.run:
        live_case(report, args.question, args.budget, args.output)
        return
    chosen = ids if args.question == "all" else [args.question]
    cases = []
    for question_id in chosen:
        for key in ("history", "budget"):
            case = describe(report["data"], report["reports"][key], question_id, args.repeat)
            cases.append({"experiment": key, **case})
    text = "\n\n".join(f'## {c["experiment"]}\n' + text_case(c) for c in cases)
    if args.budget is not None:
        try:
            changes = [assemble(report, q, args.repeat, args.budget, args.bundle) for q in chosen]
        except ValueError as exc:
            parser.error(str(exc))
        report["budget_interventions"] = changes
        for change in changes:
            text += f'\n\n## 改变预算：{change["question_id"]}\n'
            for variant in change["variants"]:
                text += (f'\n{variant["policy"]}: 选入 {len(variant["selected_ids"])} 条；'
                         f'覆盖 {variant["coverage"]}；答案状态 {variant["answer_status"]}。\n')
            text += "\n标注来源的全局排名与是否入选：\n" + json.dumps(change["source_ranks"]["annotated_sources"], ensure_ascii=False, indent=2)
        text += "\n新输入没有完全相同的历史请求时，不显示旧答案。\n"
    report["displayed_cases"] = cases
    if args.output:
        args.output.mkdir(parents=True, exist_ok=False)
        (args.output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", "utf8")
        (args.output / "cases.md").write_text(text + "\n", "utf8")
    print(json.dumps(report["statistics"], ensure_ascii=False))
    print(text)


if __name__ == "__main__":
    main()
