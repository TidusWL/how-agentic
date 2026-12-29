"""Compare whole-message selection under the same estimated input ceilings."""
import argparse
from functools import lru_cache
import json
from pathlib import Path
from statistics import mean
import tiktoken
import reading as default_reading
from run import HERE, read, sha, write

BUDGETS = (512, 1024, 2048)
POLICIES = ("recent", "retrieved")


@lru_cache(maxsize=1)
def encoder():
    return tiktoken.get_encoding("cl100k_base")


def estimate(messages):
    # Counts this declared representation, not a provider's hidden chat template.
    return len(encoder().encode(json.dumps(messages, ensure_ascii=False), disallowed_special=()))


def select_budget(history, question, policy, ceiling, *, reading=default_reading):
    if policy not in POLICIES:
        raise ValueError("Unknown policy")
    if not isinstance(ceiling, int) or ceiling < 1:
        raise ValueError("A positive integer input ceiling is required")
    order = {row["id"]: i for i, row in enumerate(history)}
    if len(order) != len(history):
        raise ValueError("Source IDs must be unique")
    overhead = estimate(reading.messages(question, []))
    if overhead > ceiling:
        raise ValueError("The system instruction and question already exceed this ceiling")
    if policy == "recent":
        candidates = [{"id": row["id"], "score": None} for row in reversed(history)]
    elif history:
        _, candidates = reading.select(history, question, "retrieved", k=len(history))
    else:
        candidates = []
    chosen, selected, ranking = [], [], []
    used = overhead
    blocked = None
    for candidate in candidates:
        trial_indices = sorted(chosen + [order[candidate["id"]]])
        trial = [history[i] for i in trial_indices]
        trial_tokens = estimate(reading.messages(question, trial))
        if trial_tokens > ceiling:
            blocked = {"id": candidate["id"], "estimated_tokens_if_added": trial_tokens}
            break
        chosen, selected, used = trial_indices, trial, trial_tokens
        ranking.append(candidate)
    return selected, {"ranking": ranking, "input_token_estimate": used,
        "instruction_question_tokens": overhead, "unused_estimated_tokens": ceiling - used,
        "first_excluded": blocked, "all_messages_fit": len(chosen) == len(history)}


def jobs(data, model, *, reading=default_reading):
    # Select once per question/ceiling. Repeats receive exactly the same input.
    selections = []
    for q in data["questions"]:
        for ceiling in BUDGETS:
            for policy in POLICIES:
                selected, diagnostics = select_budget(data["histories"][q["conversation"]],
                    q["question"], policy, ceiling, reading=reading)
                ids = [row["id"] for row in selected]
                selections.append({"question_id": q["id"], "condition": f"{policy}_{ceiling}",
                    "policy": policy, "budget": ceiling, "selected_ids": ids, **diagnostics,
                    "coverage": reading.coverage(ids, q["evidence"]), "reference": q["answer"],
                    "request": {"model": model, "temperature": 0, "max_tokens": 4096,
                        "tool_choice": "none", "messages": reading.messages(q["question"], selected)}})
    for repeat in (1, 2):
        for selected in selections:
            yield {**selected, "repeat": repeat,
                   "id": f'{selected["question_id"]}_{selected["condition"]}_{repeat}'}


def inspect(data):
    records = [{k: v for k, v in j.items() if k not in ("request", "reference", "repeat", "id")}
               for j in jobs(data, "not-called") if j["repeat"] == 1]
    summaries = {}
    for ceiling in BUDGETS:
        for policy in POLICIES:
            condition = f"{policy}_{ceiling}"
            rows = [r for r in records if r["condition"] == condition]
            summaries[condition] = {"questions": len(rows), "budget": ceiling,
                "complete_evidence_questions": sum(r["coverage"]["complete"] for r in rows),
                "mean_evidence_recall": mean(r["coverage"]["recall"] for r in rows),
                "mean_selected_messages": mean(len(r["selected_ids"]) for r in rows),
                "mean_estimated_input_tokens": mean(r["input_token_estimate"] for r in rows),
                "maximum_estimated_input_tokens": max(r["input_token_estimate"] for r in rows),
                "mean_unused_estimated_tokens": mean(r["unused_estimated_tokens"] for r in rows)}
    return {"kind": "deterministic_input_audit", "model_calls": 0,
        "budgets": list(BUDGETS), "token_estimator": "cl100k_base over JSON-serialized messages; not provider tokens",
        "selection_rule": "whole-message priority prefix; stop at the first non-fitting message; present chronologically",
        "source_sha256": {name: sha(HERE / name) for name in ("budget.py", "reading.py")},
        "data_sha256": sha(HERE / "data/dev.json"), "summaries": summaries, "records": records}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error("Preserve earlier audit; choose a new output")
    result = inspect(read(HERE / "data/dev.json"))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        write(args.output, result)
    print(json.dumps(result["summaries"], ensure_ascii=False, indent=2))
