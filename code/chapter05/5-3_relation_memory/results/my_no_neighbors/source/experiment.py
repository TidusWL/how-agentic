"""Frozen two-stage experiments with bounded calls and no quality retries."""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import hashlib
import json
import os
from pathlib import Path
import shutil

import tiktoken
from dataset import load_source
from linking import batches, parse_links, strict_json
from protocol import environment, read, write, sha
from retrieval import CONDITIONS, interventions, select, token_estimate, terms
from transport import call

HERE = Path(__file__).resolve().parent
SOURCES = ("dataset.py", "retrieval.py", "linking.py", "experiment.py", "protocol.py", "transport.py", "run.py",
           "pyproject.toml", "uv.lock", "requirements.txt")


def initialize(folder, data):
    folder.mkdir(parents=True, exist_ok=False)
    for name in ("source", "inputs", "attempts"):
        (folder / name).mkdir()
    for name in SOURCES:
        shutil.copy2(HERE / name, folder / "source" / name)
    write(folder / "dataset.json", data)


def seal(folder, plan):
    write(folder / "plan.json", {**plan, "environment": environment(), "max_workers": 2, "automatic_retries": 0})
    write(folder / "manifest.json", {p.relative_to(folder).as_posix(): sha(p) for p in folder.rglob("*") if p.is_file()})
    return {"stage": plan["stage"], "planned_requests": len(plan["tasks"]), "api_calls": 0}


def prepare_links(folder, model, output_cap=8192):
    if not model:
        raise ValueError("Choose a model explicitly")
    data = load_source()
    jobs = list(batches(data["history"], model, output_cap=output_cap))
    encoder = tiktoken.get_encoding("cl100k_base")
    for job in jobs:
        job["input_estimate"] = token_estimate(job["request"], encoder)
        if job["input_estimate"] > 12000:
            raise ValueError("Link input exceeds frozen safety cap; change design before running")
    initialize(folder, data)
    for job in jobs:
        write(folder / "inputs" / (job["id"] + ".json"), job)
    return seal(folder, {"stage": "links", "model": model, "tasks": [{"id": j["id"], "input": j["id"]} for j in jobs],
        "protocol": {"batch_size": 8, "lexical_candidates": 6, "previous_turn_candidates": 2,
                     "maximum_output_tokens": output_cap,
                     "maximum_links_per_record": 2, "maximum_input_estimate": 12000,
                     "labels_in_build_requests": False,
                     "scope": "Offline index construction; each edge must target an older candidate, but a batch sees up to eight new records together."}})


def verify(folder):
    if (folder / ".running").exists():
        raise ValueError("Run is locked; inspect the original process before changing anything")
    for path, expected in read(folder / "manifest.json").items():
        if sha(folder / path) != expected:
            raise ValueError("Frozen artifact changed: " + path)
    for name in SOURCES:
        if sha(HERE / name) != sha(folder / "source" / name):
            raise ValueError("Current source differs; use the archived source and environment for this run")
    plan = read(folder / "plan.json")
    expected = {t["id"] for t in plan["tasks"]}
    for attempt in (folder / "attempts").iterdir():
        if not attempt.is_dir() or attempt.name not in expected or not (attempt / "transport_result.json").exists():
            raise ValueError("Uncertain or unplanned attempt; do not resubmit")
    return plan


def execute(folder, values, live=False, limit=None):
    plan = verify(folder)
    pending = [t for t in plan["tasks"] if not (folder / "attempts" / t["id"]).exists()]
    if limit is not None:
        if limit < 1:
            raise ValueError("Limit must be positive")
        pending = pending[:limit]
    if not live:
        return {"pending_to_dispatch": len(pending), "maximum_new_calls": len(pending), "automatic_retries": 0}
    if environment() != plan["environment"]:
        raise ValueError("Execution environment differs from frozen plan")
    if not all(values.get(k) for k in ("LLM_MODEL_ID", "LLM_BASE_URL", "LLM_API_KEY")):
        raise ValueError("Configure the three LLM environment variables")
    if values["LLM_MODEL_ID"] != plan["model"]:
        raise ValueError("Model differs from frozen plan")
    connection = {"endpoint_sha256": hashlib.sha256(values["LLM_BASE_URL"].rstrip("/").encode()).hexdigest()}
    if (folder / "connection.json").exists() and read(folder / "connection.json") != connection:
        raise ValueError("Endpoint differs from first request")
    with (folder / ".running").open("x", encoding="utf8") as handle:
        handle.write(str(os.getpid()))
    try:
        if not (folder / "connection.json").exists():
            write(folder / "connection.json", connection)
        remaining, failures, stopped = iter(pending), 0, False
        with ThreadPoolExecutor(max_workers=2) as pool:
            active = {}
            while True:
                while not stopped and len(active) < 2:
                    task = next(remaining, None)
                    if task is None:
                        break
                    request = read(folder / "inputs" / (task["input"] + ".json"))["request"]
                    active[pool.submit(call, request, values, folder / "attempts" / task["id"])] = task
                if not active:
                    break
                done, _ = wait(active, return_when=FIRST_COMPLETED)
                for future in done:
                    task, result = active.pop(future), future.result()
                    failures = failures + 1 if result["status"] != "completed" else 0
                    stopped = stopped or failures >= 2
                    print(json.dumps({"task": task["id"], "status": result["status"]}), flush=True)
    finally:
        (folder / ".running").unlink()
    return {"attempts": len(list((folder / "attempts").iterdir())), "planned": len(plan["tasks"])}


def receipt(folder, task):
    inp = read(folder / "inputs" / (task["input"] + ".json"))
    attempt = folder / "attempts" / task["id"]
    if not attempt.exists():
        return inp, {"status": "pending"}, None
    for name in ("request.json", "wire_request.json"):
        if (attempt / name).exists() and read(attempt / name) != inp["request"]:
            raise ValueError("Sent request differs from frozen request")
    result = read(attempt / "transport_result.json")
    content = read(attempt / "response.json")["choices"][0]["content"] if result["status"] == "completed" else None
    return inp, result, content


def graph_report(folder, allow_partial=False):
    plan = verify(folder)
    if plan["stage"] != "links":
        raise ValueError("Expected a link run")
    data = read(folder / "dataset.json")
    rebuilt = {j["id"]: j for j in batches(data["history"], plan["model"], output_cap=plan['protocol']['maximum_output_tokens'])}
    decisions, rows, usage, unknown = [], [], {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}, 0
    candidate_edges = set()
    for task in plan["tasks"]:
        inp, result, content = receipt(folder, task)
        if inp["request"] != rebuilt[task["id"]]["request"] or inp["tasks"] != rebuilt[task["id"]]["tasks"]:
            raise ValueError("Cannot reconstruct link input")
        candidate_edges.update(tuple(sorted((t["source"], c))) for t in inp["tasks"] for c in t["candidates"])
        row = {"id": task["id"], **result, "sources": [t["source"] for t in inp["tasks"]], "valid_links": False}
        if result["status"] == "completed":
            try:
                parsed = parse_links(content, inp["tasks"])
                decisions.extend({**d, "batch": task["id"]} for d in parsed)
                row.update(valid_links=True, accepted_edges=len(parsed))
            except (ValueError, TypeError) as error:
                row["parse_error"] = str(error)
        unknown += account_usage(result, usage)
        rows.append(row)
    pending = sum(r["status"] == "pending" for r in rows)
    if pending and not allow_partial:
        raise ValueError("Unattempted link batches remain; use --allow-partial only for inspection")
    return {"stage": "links", "partial": bool(pending), "source_run": str(folder.resolve()),
            "dataset_sha256": sha(folder / "dataset.json"), "rows": rows,
            "decisions": decisions, "edges": sorted({tuple(sorted((d["source"], d["target"]))) for d in decisions}),
            "candidate_edges": sorted(candidate_edges),
            "pending": pending, "attempts": len(rows) - pending,
            "completed_batches": sum(r["status"] == "completed" for r in rows),
            "valid_batches": sum(r["valid_links"] for r in rows),
            "valid_source_records": sum(len(r["sources"]) for r in rows if r["valid_links"]),
            "unresolved_source_records": [s for r in rows if not r["valid_links"] for s in r["sources"]],
            "returned_usage": usage, "attempts_with_unknown_usage": unknown,
            "evidence_sha256": {p.relative_to(folder).as_posix(): sha(p) for p in folder.rglob("*.json")}}


def prepare_answers(folder, link_folder, model, budget=1024, repeats=2):
    if not model or repeats < 1:
        raise ValueError("Explicit model and positive repeats required")
    graph = graph_report(link_folder)
    if not graph["edges"]:
        raise ValueError("No valid automatic edges; diagnose link building before answer comparison")
    data = read(link_folder / "dataset.json")
    graphs, intervention = interventions(data["history"], graph["edges"], data["questions"])
    encoder = tiktoken.get_encoding("cl100k_base")
    inputs = {}
    for q in data["questions"]:
        for condition in CONDITIONS:
            key = q["id"] + "-" + condition
            inp = select(data["history"], q["question"], graphs[condition], model, encoder, budget)
            gold = set(q["evidence"])
            inputs[key] = {**inp, "id": key, "question_id": q["id"], "condition": condition, "group": q["group"],
                           "annotated_recall": len(gold & set(inp["selected_ids"])) / len(gold),
                           "annotated_complete": gold <= set(inp["selected_ids"])}
    initialize(folder, data)
    write(folder / "graph_build.json", graph)
    write(folder / "graphs.json", graphs)
    write(folder / "intervention.json", intervention)
    for key, inp in inputs.items():
        write(folder / "inputs" / (key + ".json"), inp)
    tasks = []
    for repeat in range(1, repeats + 1):
        for index, q in enumerate(data["questions"]):
            shift = (index + repeat - 1) % len(CONDITIONS)
            for c in CONDITIONS[shift:] + CONDITIONS[:shift]:
                key = q["id"] + "-" + c
                tasks.append({"id": key + f"-r{repeat}", "input": key, "repeat": repeat})
    return seal(folder, {"stage": "answers", "model": model, "tasks": tasks,
        "budget": budget, "seeds": 2, "neighbors_per_seed": 2, "repeats": repeats,
        "protocol": {"same_cap_not_equal_length": True, "primary": "Complete annotated evidence coverage by question group",
                     "answer_measure": "Raw answers and source review; lexical F1 is not semantic accuracy",
                     "paired_answers": "Only all-five-condition complete responses of the same question and repeat",
                     "scope": "One development conversation; diagnostic oracle uses question labels; graph build cost separate"}})


def account_usage(result, total):
    if result["status"] == "pending":
        return 0
    usage = result.get("usage")
    if not isinstance(usage, dict) or not all(type(usage.get(k)) is int for k in total):
        return 1
    for key in total:
        total[key] += usage[key]
    return 0


def grade(content, q, ids):
    from collections import Counter
    try:
        value = strict_json(content)
    except (ValueError, TypeError):
        return {"format_valid": False}
    valid = (isinstance(value, dict) and set(value) == {"answer", "evidence"}
             and (value["answer"] is None or isinstance(value["answer"], str))
             and isinstance(value["evidence"], list) and all(isinstance(i, str) for i in value["evidence"]))
    if not valid:
        return {"format_valid": False, "parsed": value}
    predicted, expected = Counter(terms(value["answer"] or "")), Counter(terms(str(q["answer"])))
    denom = sum(predicted.values()) + sum(expected.values())
    return {"format_valid": True, "parsed": value, "abstained": value["answer"] is None,
            "unavailable_citations": sorted(set(value["evidence"]) - set(ids)),
            "lexical_f1": 2 * sum((predicted & expected).values()) / denom if denom else 0.0}


def answer_report(folder):
    plan = verify(folder)
    if plan["stage"] != "answers":
        raise ValueError("Expected answers run")
    data, graphs = read(folder / "dataset.json"), read(folder / "graphs.json")
    questions = {q["id"]: q for q in data["questions"]}
    encoder = tiktoken.get_encoding("cl100k_base")
    checked, rows, total, unknown = set(), [], {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}, 0
    for task in plan["tasks"]:
        inp, result, content = receipt(folder, task)
        q = questions[inp["question_id"]]
        if task["input"] not in checked:
            rebuilt = select(data["history"], q["question"], graphs[inp["condition"]], plan["model"], encoder,
                             plan["budget"], plan["seeds"], plan["neighbors_per_seed"])
            if any(inp[k] != v for k, v in rebuilt.items()):
                raise ValueError("Cannot reconstruct selected input")
            checked.add(task["input"])
        row = {"id": task["id"], "question_id": q["id"], "repeat": task["repeat"], "group": q["group"],
               "condition": inp["condition"], "input_estimate": inp["input_estimate"],
               "selected_ids": inp["selected_ids"], "annotated_complete": inp["annotated_complete"],
               "annotated_recall": inp["annotated_recall"], **result}
        if content is not None:
            row["grade"] = grade(content, q, inp["selected_ids"])
        unknown += account_usage(result, total)
        rows.append(row)
    pairs = {}
    for row in rows:
        pairs.setdefault((row["question_id"], row["repeat"]), {})[row["condition"]] = row
    complete = [p for p in pairs.values() if set(p) == set(CONDITIONS) and all(r["status"] == "completed" for r in p.values())]
    coverage = {}
    for group in ("single", "multi"):
        for condition in CONDITIONS:
            selected = [r for r in rows if r["group"] == group and r["condition"] == condition and r["repeat"] == 1]
            coverage[group + "-" + condition] = {"questions": len(selected),
                "complete_evidence": sum(r["annotated_complete"] for r in selected),
                "mean_records": sum(len(r["selected_ids"]) for r in selected) / len(selected) if selected else None}
    return {"stage": "answers", "attempts": sum(r["status"] != "pending" for r in rows),
            "completed": sum(r["status"] == "completed" for r in rows), "pending": sum(r["status"] == "pending" for r in rows),
            "paired_question_repeats": [{"question": p["content"]["question_id"], "repeat": p["content"]["repeat"]} for p in complete],
            "coverage_before_generation": coverage, "rows": rows, "returned_usage": total,
            "attempts_with_unknown_usage": unknown,
            "evidence_sha256": {p.relative_to(folder).as_posix(): sha(p) for p in folder.rglob("*.json")}}
