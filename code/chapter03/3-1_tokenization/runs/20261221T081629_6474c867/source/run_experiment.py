"""Compare real tokenizer representations; never load weights or call a model API."""
from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sys
import sys
import unicodedata
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"
FILES = {"config.json", "tokenizer.json", "tokenizer_config.json",
         "special_tokens_map.json", "added_tokens.json", "vocab.json", "vocab.txt",
         "merges.txt", "tokenizer.model", "chat_template.jinja", "README.md", "LICENSE"}


def utc():
    return datetime.now(timezone.utc).isoformat()


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def fetch(url, limit=50_000_000):
    # Public repositories only. No implicit HF token or credential file is read.
    request = urllib.request.Request(url, headers={"User-Agent": "agent-handbook-tokenizer-lab/1"})
    context = None
    if os.environ.get("HF_NO_VERIFY") == "1":
        import ssl
        context = ssl._create_unverified_context()
    with urllib.request.urlopen(request, timeout=60, context=context) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Download exceeds the per-file size limit: " + url)
    return data


HF_BASE = os.environ.get("HF_ENDPOINT", "https://huggingface.co").rstrip("/")


def model_info(repo, revision):
    url = HF_BASE + "/api/models/" + urllib.parse.quote(repo, safe="/")
    url += "/revision/" + urllib.parse.quote(revision, safe="")
    return json.loads(fetch(url))


def catalog(path):
    profiles = read_json(path)["profiles"]
    if not profiles:
        raise ValueError("No tokenizer profiles configured")
    for name, spec in profiles.items():
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise ValueError("Profile names must be safe directory names")
        if not re.fullmatch(r"[^/\\]+/[^/\\]+", spec["repo_id"]):
            raise ValueError("Expected a public owner/repository identifier")
        if not re.fullmatch(r"[0-9a-f]{40}", spec["revision"]):
            raise ValueError("Pin a 40-character commit SHA; use list --online to discover the current revision")
        if set(spec.get("chat_kwargs", {})) & {"tokenize", "add_generation_prompt", "conversation", "return_dict"}:
            raise ValueError("chat_kwargs cannot override the experiment's controlled arguments")
    return profiles


def choose(profiles, selected):
    if not selected:
        for name, spec in profiles.items():
            print(name, spec["repo_id"], spec["revision"])
        if not sys.stdin.isatty():
            raise ValueError("Choose explicitly with --tokenizers NAME NAME; there is no default fallback")
        selected = input("选择至少两套分词器（空格分隔名称）：").split()
    if len(selected) < 2 or len(set(selected)) != len(selected):
        raise ValueError("Select at least two distinct profiles")
    unknown = set(selected) - set(profiles)
    if unknown:
        raise ValueError("Unknown tokenizer profiles: " + ", ".join(sorted(unknown)))
    return selected


def asset_folder(name, spec):
    return ASSETS / name / spec["revision"]


def check_assets(folder, spec):
    manifest = read_json(folder / "asset_manifest.json")
    if manifest["repo_id"] != spec["repo_id"] or manifest["revision"] != spec["revision"]:
        raise ValueError("Asset identity mismatch")
    if not manifest["files"]:
        raise ValueError("Empty asset manifest")
    for name, checksum in manifest["files"].items():
        if name not in FILES or digest(folder / name) != checksum:
            raise ValueError("Missing or changed asset: " + name)
    return manifest


def prepare(name, spec):
    folder = asset_folder(name, spec)
    if folder.exists():
        check_assets(folder, spec)
        print(name, "verified existing assets", spec["revision"])
        return
    info = model_info(spec["repo_id"], spec["revision"])
    if info["sha"] != spec["revision"]:
        raise ValueError("Repository did not resolve to the requested commit")
    available = {x["rfilename"] for x in info["siblings"]}
    if not {"tokenizer.json", "tokenizer_config.json"} <= available:
        raise ValueError("This lab requires a standard fast tokenizer with tokenizer.json and tokenizer_config.json")
    folder.parent.mkdir(parents=True, exist_ok=True)
    staging = folder.parent / ("pending_" + uuid.uuid4().hex[:12])
    staging.mkdir()
    hashes = {}
    for filename in sorted(FILES & available):
        url = f"{HF_BASE}/{spec['repo_id']}/resolve/{spec['revision']}/{filename}"
        (staging / filename).write_bytes(fetch(url))
        hashes[filename] = digest(staging / filename)
    save_json(staging / "asset_manifest.json", {
        "repo_id": spec["repo_id"], "revision": spec["revision"], "retrieved_at": utc(),
        "license_metadata": (info.get("cardData") or {}).get("license"),
        "files": hashes, "weights_downloaded": False, "remote_code_allowed": False,
    })
    staging.rename(folder)
    print(name, "prepared", len(hashes), "files", spec["revision"])


def load_tokenizer(folder):
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["USE_TORCH"] = "0"
    os.environ["USE_TF"] = "0"
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(str(folder), local_files_only=True, trust_remote_code=False,
                                               use_fast=True)
    if not tokenizer.is_fast or not tokenizer.chat_template:
        raise ValueError("A fast tokenizer and an explicit repository chat template are required")
    return tokenizer


def relation_check(left, right, relation):
    if relation == "json_value_equal":
        return json.loads(left) == json.loads(right)
    if relation == "python_ast_equal":
        return ast.dump(ast.parse(left), include_attributes=False) == ast.dump(ast.parse(right), include_attributes=False)
    if relation == "unicode_nfc_equal":
        return unicodedata.normalize("NFC", left) == unicodedata.normalize("NFC", right)
    if relation == "author_intended_paraphrase":
        return None  # Natural-language equivalence is not mechanically established here.
    raise ValueError("Unknown comparison relation")


def validate_samples(data):
    rows = data["samples"]
    index = {row["id"]: row for row in rows}
    if not rows or len(rows) != len(index):
        raise ValueError("Sample IDs must be nonempty and unique")
    for row in rows:
        if not isinstance(row["text"], str) or not re.fullmatch(r"[A-Za-z0-9_-]+", row["id"]):
            raise ValueError("Invalid sample")
    for pair in data["pairs"]:
        ok = relation_check(index[pair["left"]]["text"], index[pair["right"]]["text"], pair["relation"])
        if ok is False:
            raise ValueError("Declared structural equivalence does not hold: " + str(pair))


def common_prefix(left, right):
    n = 0
    for a, b in zip(left, right):
        if a != b:
            break
        n += 1
    return n


def encode_text(tokenizer, text):
    encoded = tokenizer(text, add_special_tokens=False, truncation=False, padding=False,
                        return_offsets_mapping=True)
    ids = encoded["input_ids"]
    pieces = tokenizer.convert_ids_to_tokens(ids)
    positions = [{"index": i, "id": token_id, "vocabulary_piece": piece,
                  "char_start": start, "char_end": end, "source_span": text[start:end]}
                 for i, (token_id, piece, (start, end)) in enumerate(zip(ids, pieces, encoded["offset_mapping"]))]
    return {"count": len(ids), "ids": ids, "tokens": positions,
            "decoded": tokenizer.decode(ids, skip_special_tokens=False, clean_up_tokenization_spaces=False)}


def measure(tokenizer, text, chat_kwargs):
    body = encode_text(tokenizer, text)
    automatic = tokenizer.encode(text, add_special_tokens=True, truncation=False)
    messages = [{"role": "user", "content": text}]
    rendered = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True, **chat_kwargs)
    direct = tokenizer.apply_chat_template(messages, tokenize=True, return_dict=False, add_generation_prompt=True, **chat_kwargs)
    chat = encode_text(tokenizer, rendered)
    if direct != chat["ids"]:
        raise ValueError("Chat template tokenization differs from encoding its rendered text without extra special tokens")
    return {
        "text": text, "unicode_codepoints": len(text), "utf8_bytes": len(text.encode("utf-8")),
        "body_no_special_tokens": body,
        "body_with_tokenizer_special_tokens": {"count": len(automatic), "ids": automatic},
        "messages": messages, "rendered_chat": rendered, "chat_template": chat,
        "chat_minus_body_tokens": chat["count"] - body["count"],
        "body_roundtrip_equal": body["decoded"] == text,
        "chat_roundtrip_equal": chat["decoded"] == rendered,
        "hosted_api_usage": None,
    }


def package_versions():
    return {d.metadata["Name"]: d.version for d in importlib.metadata.distributions()}


def run(args, profiles, selected):
    data = read_json(args.samples)
    validate_samples(data)
    assets = {name: check_assets(asset_folder(name, profiles[name]), profiles[name]) for name in selected}
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:8]
    output = Path(args.output_root).resolve() / run_id
    output.mkdir(parents=True)
    (output / "source").mkdir()
    for filename in ["run_experiment.py", "verify_run.py", "requirements.txt", "requirements-lock.txt"]:
        shutil.copy2(ROOT / filename, output / "source" / filename)
    save_json(output / "catalog.json", {"profiles": {name: profiles[name] for name in selected}})
    save_json(output / "samples.json", data)
    manifest = {
        "run_id": run_id, "status": "running", "started_at": utc(), "python": sys.version,
        "platform": platform.platform(), "packages": package_versions(), "selected": selected,
        "assets": assets, "model_inference_used": False, "hosted_api_used": False,
        "character_rule": "Python len(str): Unicode code points including whitespace; experiment does not pre-normalize; tokenizer may normalize internally",
        "controlled": {"padding": False, "truncation": False, "add_generation_prompt": True},
        "source_sha256": {p.name: digest(p) for p in (output / "source").iterdir()},
    }
    save_json(output / "manifest.json", manifest)
    try:
        rows, measurements, pairs, metadata = [], {}, [], {}
        for name in selected:
            spec = profiles[name]
            tokenizer = load_tokenizer(asset_folder(name, spec))
            metadata[name] = {"class": type(tokenizer).__name__, "length_with_added_tokens": len(tokenizer),
                              "vocab_size": tokenizer.vocab_size, "special_tokens_map": tokenizer.special_tokens_map,
                              "chat_kwargs": spec.get("chat_kwargs", {}), "chat_template": tokenizer.chat_template,
                              "backend_normalizer": json.loads(tokenizer.backend_tokenizer.to_str())["normalizer"]}
            measurements[name] = {}
            for sample in data["samples"]:
                result = measure(tokenizer, sample["text"], spec.get("chat_kwargs", {}))
                measurements[name][sample["id"]] = result
                rows.append({"tokenizer": name, "sample": sample["id"], "category": sample["category"],
                             "codepoints": result["unicode_codepoints"], "utf8_bytes": result["utf8_bytes"],
                             "body_tokens": result["body_no_special_tokens"]["count"],
                             "body_auto_special_tokens": result["body_with_tokenizer_special_tokens"]["count"],
                             "chat_tokens": result["chat_template"]["count"],
                             "chat_minus_body": result["chat_minus_body_tokens"]})
            for pair in data["pairs"]:
                left, right = (measurements[name][pair[key]] for key in ["left", "right"])
                pair_result = {"tokenizer": name, **pair, "equivalence_check": relation_check(left["text"], right["text"], pair["relation"])}
                for mode in ["body_no_special_tokens", "chat_template"]:
                    a, b = left[mode]["ids"], right[mode]["ids"]
                    pair_result[mode] = {"identical": a == b, "left_count": len(a), "right_count": len(b),
                                         "common_prefix_tokens": common_prefix(a, b)}
                pairs.append(pair_result)
        save_json(output / "measurements.json", measurements)
        save_json(output / "tokenizer_metadata.json", metadata)
        save_json(output / "pairs.json", pairs)
        with (output / "summary.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader(); writer.writerows(rows)
        manifest.update(status="completed", completed_at=utc(), measurements=len(rows))
        manifest["artifact_sha256"] = {p.name: digest(p) for p in output.iterdir() if p.is_file() and p.name != "manifest.json"}
        save_json(output / "manifest.json", manifest)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from result_view import render
        render(output)
        print(json.dumps({"run": str(output), "measurements": len(rows), "model_inference_used": False}, ensure_ascii=False))
    except Exception as error:
        manifest.update(status="failed", completed_at=utc(), error_type=type(error).__name__, error=str(error))
        save_json(output / "manifest.json", manifest)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["list", "prepare", "run"])
    parser.add_argument("--catalog", type=Path, default=ROOT / "tokenizers.json")
    parser.add_argument("--tokenizers", nargs="+")
    parser.add_argument("--online", action="store_true", help="For list: query current repository revisions; never update the catalog")
    parser.add_argument("--samples", type=Path, default=ROOT / "samples.json")
    parser.add_argument("--output-root", type=Path, default=ROOT / "runs")
    args = parser.parse_args()
    profiles = catalog(args.catalog)
    if args.command == "list":
        for name, spec in profiles.items():
            result = {"name": name, **spec, "local_assets": asset_folder(name, spec).exists()}
            if args.online:
                try:
                    result["current_repository_revision"] = model_info(spec["repo_id"], "main")["sha"]
                except Exception as error:
                    result["online_status"] = type(error).__name__ + ": " + str(error)
            print(json.dumps(result, ensure_ascii=False))
        return
    selected = choose(profiles, args.tokenizers)
    if args.command == "prepare":
        for name in selected:
            prepare(name, profiles[name])
    else:
        run(args, profiles, selected)


if __name__ == "__main__":
    main()
