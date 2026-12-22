"""Compare full-prefix recomputation and DynamicCache on a prescribed token path."""
import argparse
import gc
import hashlib
import importlib.metadata
import json
import os
import platform
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

os.environ['HF_HUB_OFFLINE'] = '1'
os.environ['TRANSFORMERS_OFFLINE'] = '1'
os.environ['USE_TF'] = '0'
os.environ['USE_TORCH'] = '1'
import numpy as np
import psutil
import torch
import transformers
from transformers import AutoModelForCausalLM, AutoTokenizer, DynamicCache
from transformers.models.llama import modeling_llama
from transformers import cache_utils
from assets import ROOT, folder, profile, read, save, sha, validate


def sources(model_name):
    names = ['experiment.py', 'verify_run.py', 'assets.py', 'models.json', 'protocol.json', 'cases.json']
    result = {name: sha(ROOT/name) for name in names}
    result['asset_manifest.json'] = sha(folder(model_name)/'asset_manifest.json')
    result['modeling_llama.py'] = sha(modeling_llama.__file__)
    result['cache_utils.py'] = sha(cache_utils.__file__)
    return result


def configure(protocol):
    if (protocol['device'], protocol['dtype'], protocol['attention_implementation']) != ('cpu', 'float32', 'eager'):
        raise ValueError('This verified adapter supports CPU float32 eager; use a separate protocol for other backends')
    torch.set_num_threads(protocol['intraop_threads'])
    torch.set_num_interop_threads(protocol['interop_threads'])
    torch.manual_seed(protocol['seed'])
    torch.use_deterministic_algorithms(True)


def load_model(model_name):
    validate(model_name)
    path = folder(model_name)
    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, trust_remote_code=False)
    model = AutoModelForCausalLM.from_pretrained(path, local_files_only=True, trust_remote_code=False,
                                              use_safetensors=True, dtype=torch.float32, attn_implementation='eager')
    if model.config.model_type != 'llama':
        raise ValueError('This adapter has been implemented for the Llama-family cache layout only')
    model.eval().requires_grad_(False)
    return model, tokenizer


def token_path(case, tokenizer, steps):
    body = tokenizer.encode(case['text'], add_special_tokens=False)
    if not body: raise ValueError('Empty tokenized input')
    start = [tokenizer.bos_token_id] if tokenizer.bos_token_id is not None else []
    needed = case['prefix_tokens'] + steps
    ids = (start + body * (needed // len(body) + 2))[:needed]
    return ids


def compare(full, cached, protocol):
    a, b = full.astype(np.float64), cached.astype(np.float64)
    difference = np.abs(a-b)
    bound = protocol['atol'] + protocol['rtol']*np.abs(a)
    finite = bool(np.isfinite(a).all() and np.isfinite(b).all())
    return {'allclose': finite and bool((difference <= bound).all()), 'finite': finite,
            'max_absolute_error': float(difference.max()), 'root_mean_square_error': float(np.sqrt(((a-b)**2).mean())),
            'max_tolerance_ratio': float((difference/bound).max()), 'violations': int((difference > bound).sum()),
            'full_top1': int(a.argmax()), 'cached_top1': int(b.argmax()), 'top1_equal': bool(a.argmax() == b.argmax())}


def cache_snapshot(cache, initial_length):
    layers, digest, seen_storage = [], hashlib.sha256(), {}
    logical_bytes = 0
    for index, layer in enumerate(cache.layers):
        entry = {'layer': index}
        for kind, tensor in [('key', layer.keys), ('value', layer.values)]:
            size = tensor.numel()*tensor.element_size()
            logical_bytes += size
            storage = tensor.untyped_storage()
            seen_storage[storage.data_ptr()] = storage.nbytes()
            digest.update(tensor[:, :, :initial_length, :].contiguous().numpy().tobytes())
            entry[kind] = {'shape': list(tensor.shape), 'dtype': str(tensor.dtype), 'elements': tensor.numel(), 'logical_bytes': size}
        layers.append(entry)
    return {'sequence_length': int(cache.get_seq_length()), 'layers': layers, 'logical_bytes': logical_bytes,
            'unique_storage_bytes': sum(seen_storage.values()), 'initial_prefix_sha256': digest.hexdigest()}


def forward(model, ids, total_length, cache, cached):
    positions = torch.arange(total_length-len(ids), total_length, dtype=torch.long)
    kwargs = {'input_ids': torch.tensor([ids], dtype=torch.long),
              'attention_mask': torch.ones((1, total_length), dtype=torch.long),
              'position_ids': positions.unsqueeze(0), 'cache_position': positions,
              'use_cache': cached, 'logits_to_keep': 1, 'return_dict': True}
    if cached: kwargs['past_key_values'] = cache
    start = time.perf_counter()
    output = model(**kwargs)
    elapsed = time.perf_counter()-start
    logits = output.logits[0, -1].detach().numpy().copy()
    if not cached and output.past_key_values is not None: raise AssertionError('Reference unexpectedly returned a cache')
    return logits, elapsed


def run(args):
    protocol = read(ROOT/'protocol.json')
    fingerprints = sources(args.model)
    if args.split == 'test' and (not args.freeze or read(args.freeze)['files'] != fingerprints):
        raise ValueError('Test requires a matching frozen protocol')
    configure(protocol)
    model, tokenizer = load_model(args.model)
    cases = read(ROOT/'cases.json')[args.split]
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'_'+uuid.uuid4().hex[:8]
    out = ROOT/'runs'/run_id; out.mkdir(parents=True)
    for name in fingerprints:
        path = folder(args.model)/name if name == 'asset_manifest.json' else Path(modeling_llama.__file__) if name == 'modeling_llama.py' else Path(cache_utils.__file__) if name == 'cache_utils.py' else ROOT/name
        dest = out/'sources'/name; dest.parent.mkdir(parents=True, exist_ok=True); shutil.copyfile(path,dest)
    for name in ['config.json', 'tokenizer.json', 'tokenizer_config.json', 'special_tokens_map.json']:
        shutil.copyfile(folder(args.model)/name, out/'sources'/name)
    if args.freeze: shutil.copyfile(args.freeze, out/'freeze.json')
    manifest = {'run_id': run_id, 'created_at': datetime.now(timezone.utc).isoformat(), 'model_profile': args.model,
                'model': profile(args.model), 'split': args.split, 'sources': fingerprints, 'status': 'running',
                'environment': {'python': platform.python_version(), 'platform': platform.platform(), 'processor': platform.processor(),
                                'packages': {name: importlib.metadata.version(name) for name in ['torch','transformers','numpy','tokenizers','safetensors','psutil']},
                                'threads': torch.get_num_threads(), 'interop_threads': torch.get_num_interop_threads(), 'device': 'cpu', 'dtype': 'torch.float32',
                                'deterministic_algorithms': torch.are_deterministic_algorithms_enabled()},
                'model_config': model.config.to_dict(), 'model_training': model.training,
                'actual_attention_implementation': model.config._attn_implementation,
                'actual_parameter_dtypes': sorted({str(p.dtype) for p in model.parameters()}),
                'actual_parameter_devices': sorted({str(p.device) for p in model.parameters()}),
                'tokenizer_bos_token_id': tokenizer.bos_token_id,
                'parameter_logical_bytes': sum(p.numel()*p.element_size() for p in model.parameters()),
                'scope': 'One pinned pretrained model; prescribed token path; local compute consistency, not model quality or production latency'}
    save(out/'manifest.json', manifest)
    paths = {case['id']: token_path(case, tokenizer, protocol['continuation_steps']) for case in cases}
    save(out/'inputs.json', {case['id']: {'token_ids': paths[case['id']], 'decoded': tokenizer.decode(paths[case['id']]), 'prefix_tokens': case['prefix_tokens']} for case in cases})
    arrays, rows, process = {}, [], psutil.Process()
    try:
        with torch.inference_mode():
            warm_ids = next(iter(paths.values()))[:8]
            for _ in range(2):
                forward(model, warm_ids, len(warm_ids), None, False)
                warm_cache = DynamicCache(config=model.config)
                forward(model, warm_ids, len(warm_ids), warm_cache, True)
                forward(model, [warm_ids[-1]], len(warm_ids)+1, warm_cache, True)
                del warm_cache
            for case_index, case in enumerate(cases):
                ids = paths[case['id']]; initial = case['prefix_tokens']
                for repeat in range(protocol['repeats'][args.split]):
                    gc.collect()
                    cache = DynamicCache(config=model.config)
                    initial_digest = None
                    for step in range(protocol['continuation_steps']+1):
                        n = initial + step
                        order = ['full','cached'] if (case_index+repeat+step)%2 == 0 else ['cached','full']
                        outputs, times, rss = {}, {}, {}
                        for method in order:
                            feed = ids[:n] if method == 'full' or step == 0 else [ids[n-1]]
                            outputs[method], times[method] = forward(model, feed, n, cache, method == 'cached')
                            rss[method] = process.memory_info().rss
                        snapshot = cache_snapshot(cache, initial)
                        if initial_digest is None: initial_digest = snapshot['initial_prefix_sha256']
                        key = f"{case['id']}_r{repeat+1}_s{step}"
                        for method in ['full','cached']: arrays[key+'_'+method] = outputs[method]
                        row = {'key': key, 'case_id': case['id'], 'repeat': repeat+1, 'step': step, 'stage': 'prefill' if step == 0 else 'continuation',
                               'order': order, 'processed_tokens': n, 'prediction_position_zero_based': n,
                               'full_input_ids': ids[:n], 'cached_input_ids': ids[:n] if step == 0 else [ids[n-1]],
                               'attention_mask_length': n, 'cached_positions': list(range(n)) if step == 0 else [n-1],
                               'next_prescribed_token': ids[n] if n < len(ids) else None, 'seconds': times, 'rss_after_forward_bytes': rss,
                               'cache': snapshot, 'historical_prefix_preserved': snapshot['initial_prefix_sha256'] == initial_digest,
                               **compare(outputs['full'],outputs['cached'],protocol)}
                        rows.append(row)
                    del cache
                    print(f"{case['id']} repeat={repeat+1}: {sum(r['allclose'] for r in rows if r['case_id']==case['id'] and r['repeat']==repeat+1)}/{protocol['continuation_steps']+1} positions within tolerance",flush=True)
        np.savez_compressed(out/'logits.npz', **arrays)
        save(out/'measurements.json', rows)
        manifest.update(status='complete', completed_at=datetime.now(timezone.utc).isoformat(),
                        artifacts={name: sha(out/name) for name in ['inputs.json','measurements.json','logits.npz']})
        save(out/'manifest.json',manifest)
        from verify_run import verify
        verify(out)
    except Exception as exc:
        manifest.update(status='failed',error_type=type(exc).__name__)
        save(out/'manifest.json',manifest)
        raise
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from result_view import render
    render(out)
    print('RUN='+str(out),flush=True)


def main():
    parser=argparse.ArgumentParser(__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    freeze=sub.add_parser('freeze');freeze.add_argument('--model',required=True);freeze.add_argument('--output',type=Path,required=True)
    execute=sub.add_parser('run');execute.add_argument('--model',required=True);execute.add_argument('--split',choices=['development','test'],required=True);execute.add_argument('--freeze',type=Path)
    args=parser.parse_args()
    if args.command=='freeze':
        validate(args.model)
        save(args.output,{'frozen_at':datetime.now(timezone.utc).isoformat(),'files':sources(args.model),'model_profile':args.model})
    else: run(args)


if __name__=='__main__': main()
