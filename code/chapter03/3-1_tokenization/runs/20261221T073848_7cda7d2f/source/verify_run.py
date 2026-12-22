"""Audit saved evidence by re-encoding the saved inputs with the pinned local assets."""
from __future__ import annotations

import ast
import csv
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import unicodedata
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify(folder):
    manifest = read(folder / "manifest.json")
    require(manifest["status"] == "completed", "Run did not complete")
    for name, expected in manifest["artifact_sha256"].items():
        require(sha(folder / name) == expected, "Artifact changed: " + name)
    for name, expected in manifest["source_sha256"].items():
        require(sha(folder / "source" / name) == expected, "Source snapshot changed: " + name)
    require(manifest["model_inference_used"] is False and manifest["hosted_api_used"] is False, "Scope mismatch")
    profiles = read(folder / "catalog.json")["profiles"]
    dataset = read(folder / "samples.json")
    saved = read(folder / "measurements.json")
    pair_rows = read(folder / "pairs.json")
    meta = read(folder / "tokenizer_metadata.json")
    with (folder / "summary.csv").open(encoding="utf-8-sig", newline="") as stream:
        summaries = list(csv.DictReader(stream))
    require(set(saved) == set(profiles) == set(manifest["selected"]), "Profile coverage mismatch")
    require(len(summaries) == len(profiles) * len(dataset["samples"]), "Summary coverage mismatch")
    require(len(pair_rows) == len(profiles) * len(dataset["pairs"]), "Pair coverage mismatch")
    sample_index = {s["id"]: s for s in dataset["samples"]}
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", USE_TORCH="0", USE_TF="0")
    from transformers import AutoTokenizer
    checked = 0
    for name, spec in profiles.items():
        assets = ROOT / "assets" / name / spec["revision"]
        am = read(assets / "asset_manifest.json")
        require(am == manifest["assets"][name], "Asset manifest mismatch")
        require(am["repo_id"] == spec["repo_id"] and am["revision"] == spec["revision"], "Asset identity mismatch")
        for filename, checksum in am["files"].items():
            require(sha(assets / filename) == checksum, "Tokenizer file changed: " + filename)
        tokenizer = AutoTokenizer.from_pretrained(str(assets), use_fast=True, local_files_only=True, trust_remote_code=False)
        require(tokenizer.chat_template == meta[name]["chat_template"], "Template changed")
        require(json.loads(tokenizer.backend_tokenizer.to_str())["normalizer"] == meta[name]["backend_normalizer"], "Normalizer changed")
        require(set(saved[name]) == set(sample_index), "Sample coverage mismatch")
        for sample_id, sample in sample_index.items():
            record = saved[name][sample_id]
            text = sample["text"]
            require(record["text"] == text, "Input text mismatch")
            require(record["unicode_codepoints"] == len(text), "Character count mismatch")
            require(record["utf8_bytes"] == len(text.encode("utf-8")), "Byte count mismatch")
            require(record["hosted_api_usage"] is None, "Unexpected service measurement")
            messages = [{"role": "user", "content": text}]
            require(record["messages"] == messages, "Message mismatch")
            rendered = tokenizer.apply_chat_template(messages, tokenize=False, add_generation_prompt=True, **spec.get("chat_kwargs", {}))
            require(rendered == record["rendered_chat"], "Rendered chat mismatch")
            for mode, content in [("body_no_special_tokens", text), ("chat_template", rendered)]:
                encoded = tokenizer(content, add_special_tokens=False, truncation=False, padding=False, return_offsets_mapping=True)
                result = record[mode]
                require(result["ids"] == encoded["input_ids"], "Token IDs differ: " + name + "/" + sample_id + "/" + mode)
                require(result["count"] == len(encoded["input_ids"]) == len(result["tokens"]), "Token count mismatch")
                pieces = tokenizer.convert_ids_to_tokens(result["ids"])
                for i, entry in enumerate(result["tokens"]):
                    start, end = encoded["offset_mapping"][i]
                    require(entry == {"index": i, "id": result["ids"][i], "vocabulary_piece": pieces[i],
                                      "char_start": start, "char_end": end, "source_span": content[start:end]}, "Piece or offset mismatch")
                decoded = tokenizer.decode(result["ids"], skip_special_tokens=False, clean_up_tokenization_spaces=False)
                require(result["decoded"] == decoded, "Decoded evidence mismatch")
                key = "body_roundtrip_equal" if mode == "body_no_special_tokens" else "chat_roundtrip_equal"
                require(record[key] == (decoded == content), "Roundtrip flag mismatch")
            automatic = tokenizer.encode(text, add_special_tokens=True, truncation=False)
            require(record["body_with_tokenizer_special_tokens"] == {"count": len(automatic), "ids": automatic}, "Special-token result mismatch")
            direct = tokenizer.apply_chat_template(messages, tokenize=True, return_dict=False, add_generation_prompt=True, **spec.get("chat_kwargs", {}))
            require(direct == record["chat_template"]["ids"], "Template path mismatch")
            delta = len(direct) - record["body_no_special_tokens"]["count"]
            require(record["chat_minus_body_tokens"] == delta, "Template delta mismatch")
            matches = [row for row in summaries if row["tokenizer"] == name and row["sample"] == sample_id]
            require(len(matches) == 1, "Duplicate or missing summary")
            expected = {"tokenizer": name, "sample": sample_id, "category": sample["category"],
                        "codepoints": len(text), "utf8_bytes": len(text.encode("utf-8")),
                        "body_tokens": record["body_no_special_tokens"]["count"],
                        "body_auto_special_tokens": len(automatic), "chat_tokens": len(direct), "chat_minus_body": delta}
            require(matches[0] == {k: str(v) for k, v in expected.items()}, "Summary differs from raw evidence")
            checked += 1
        for pair in dataset["pairs"]:
            matches = [p for p in pair_rows if p["tokenizer"] == name and all(p[k] == pair[k] for k in pair)]
            require(len(matches) == 1, "Missing or duplicate comparison pair")
            p = matches[0]
            left, right = (sample_index[pair[k]]["text"] for k in ["left", "right"])
            relation = pair["relation"]
            if relation == "json_value_equal":
                equivalent = json.loads(left) == json.loads(right)
            elif relation == "python_ast_equal":
                equivalent = ast.dump(ast.parse(left), include_attributes=False) == ast.dump(ast.parse(right), include_attributes=False)
            elif relation == "unicode_nfc_equal":
                equivalent = unicodedata.normalize("NFC", left) == unicodedata.normalize("NFC", right)
            else:
                require(relation == "author_intended_paraphrase", "Unknown relation")
                equivalent = None
            require(equivalent is not False and p["equivalence_check"] == equivalent, "Equivalence condition failed")
            for mode in ["body_no_special_tokens", "chat_template"]:
                a, b = (saved[name][pair[k]][mode]["ids"] for k in ["left", "right"])
                prefix = next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))
                require(p[mode] == {"identical": a == b, "left_count": len(a), "right_count": len(b), "common_prefix_tokens": prefix}, "Pair measurement mismatch")
    require(checked == manifest["measurements"], "Manifest count mismatch")
    versions = {name: importlib.metadata.version(name) for name in ["transformers", "tokenizers", "Jinja2"]}
    return {"verified_at": datetime.now(timezone.utc).isoformat(), "status": "passed", "checked_measurements": checked,
            "verifier_python": sys.version, "verifier_versions": versions,
            "matches_recorded_core_versions": all(manifest["packages"].get(k) == v for k, v in versions.items()),
            "checked_pairs": len(pair_rows), "checks": ["source and asset hashes", "saved input re-encoding", "template/direct encoding agreement", "per-token pieces and offsets", "CSV raw-evidence agreement", "structural equivalence and common prefixes"],
            "scope": "Local tokenization only; no model quality, service usage, latency or cache hit claims"}


if __name__ == "__main__":
    folder = Path(sys.argv[1]).resolve()
    try:
        result = verify(folder)
    except Exception as error:
        result = {"verified_at": datetime.now(timezone.utc).isoformat(), "status": "failed",
                  "error_type": type(error).__name__, "error": str(error)}
        if folder.is_dir():
            (folder / "verification.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
    else:
        (folder / "verification.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
