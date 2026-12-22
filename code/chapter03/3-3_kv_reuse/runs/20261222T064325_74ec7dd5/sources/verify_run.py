"""Offline audit of all saved logit vectors, token paths, cache shapes and byte counts."""
import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
from tokenizers import Tokenizer


def read(path): return json.loads(Path(path).read_text(encoding='utf-8'))
def sha(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as file:
        for data in iter(lambda:file.read(1024*1024),b''):digest.update(data)
    return digest.hexdigest()


def audit(out):
    out=Path(out); manifest=read(out/'manifest.json'); source=out/'sources'
    assert manifest['status']=='complete','Incomplete run'
    for name,digest in manifest['sources'].items():assert sha(source/name)==digest,'Source changed: '+name
    for name,digest in manifest['artifacts'].items():assert sha(out/name)==digest,'Artifact changed: '+name
    assets=read(source/'asset_manifest.json')
    assert assets['repo_id']==manifest['model']['repo_id'] and assets['revision']==manifest['model']['revision']
    assert assets['files']['model.safetensors']['sha256']==manifest['model']['weight_sha256']
    for name in ['config.json','tokenizer.json','tokenizer_config.json','special_tokens_map.json']:
        assert sha(source/name)==assets['files'][name]['sha256'], 'Source asset changed'
    if manifest['split']=='test':
        freeze=read(out/'freeze.json')
        assert freeze['files']==manifest['sources'] and freeze['frozen_at']<=manifest['created_at']
    protocol=read(source/'protocol.json'); cases=read(source/'cases.json')[manifest['split']]
    assert not manifest['model_training'] and manifest['actual_attention_implementation']=='eager'
    assert manifest['actual_parameter_devices']==['cpu'] and manifest['actual_parameter_dtypes']==['torch.float32']
    assert manifest['environment']['threads']==protocol['intraop_threads'] and manifest['environment']['deterministic_algorithms']
    tokenizer=Tokenizer.from_file(str(source/'tokenizer.json'))
    tokenizer_config=read(source/'tokenizer_config.json')
    bos=tokenizer_config.get('bos_token')
    if isinstance(bos,dict):bos=bos['content']
    bos_id=tokenizer.token_to_id(bos) if bos else None
    assert manifest['tokenizer_bos_token_id']==bos_id
    inputs=read(out/'inputs.json')
    for case in cases:
        body=tokenizer.encode(case['text'],add_special_tokens=False).ids
        n=case['prefix_tokens']+protocol['continuation_steps']
        expected=(([bos_id] if bos_id is not None else [])+body*(n//len(body)+2))[:n]
        assert inputs[case['id']]['token_ids']==expected and inputs[case['id']]['prefix_tokens']==case['prefix_tokens'],'Prescribed path changed'
    rows=read(out/'measurements.json')
    order=[(case['id'],rep,step) for case in cases for rep in range(1,protocol['repeats'][manifest['split']]+1) for step in range(protocol['continuation_steps']+1)]
    assert [(r['case_id'],r['repeat'],r['step']) for r in rows]==order,'Missing/duplicate positions'
    config=manifest['model_config']; count_passed=0; count_top=0; max_error=0; prefixes={}
    with np.load(out/'logits.npz',allow_pickle=False) as vectors:
        assert set(vectors.files)=={r['key']+'_'+method for r in rows for method in ['full','cached']}
        for row in rows:
            ids=inputs[row['case_id']]['token_ids']; initial=inputs[row['case_id']]['prefix_tokens']; n=initial+row['step']
            assert row['processed_tokens']==n and row['prediction_position_zero_based']==n
            assert row['full_input_ids']==ids[:n]
            assert row['cached_input_ids']==(ids[:n] if row['step']==0 else [ids[n-1]])
            assert row['attention_mask_length']==n
            assert row['cached_positions']==(list(range(n)) if row['step']==0 else [n-1])
            assert row['next_prescribed_token']==(ids[n] if n<len(ids) else None)
            case_index=next(i for i,c in enumerate(cases) if c['id']==row['case_id'])
            assert row['order']==(['full','cached'] if (case_index+row['repeat']-1+row['step'])%2==0 else ['cached','full'])
            full=vectors[row['key']+'_full']; cached=vectors[row['key']+'_cached']
            assert full.dtype==cached.dtype==np.float32 and full.shape==cached.shape==(config['vocab_size'],)
            a,b=full.astype(np.float64),cached.astype(np.float64)
            error=np.abs(a-b); bound=protocol['atol']+protocol['rtol']*np.abs(a)
            finite=bool(np.isfinite(a).all() and np.isfinite(b).all())
            expected={'allclose':finite and bool(np.all(error<=bound)),'finite':finite,'max_absolute_error':float(error.max()),
                      'root_mean_square_error':float(np.sqrt(np.mean((a-b)**2))),'max_tolerance_ratio':float(np.max(error/bound)),
                      'violations':int(np.sum(error>bound)),'full_top1':int(a.argmax()),'cached_top1':int(b.argmax()),'top1_equal':bool(a.argmax()==b.argmax())}
            assert all(row[k]==v for k,v in expected.items()),'Logit metric mismatch'
            count_passed+=expected['allclose'];count_top+=expected['top1_equal'];max_error=max(max_error,expected['max_absolute_error'])
            snapshot=row['cache']; head_dim=config['hidden_size']//config['num_attention_heads']
            expected_shape=[1,config['num_key_value_heads'],n,head_dim]
            expected_bytes=2*config['num_hidden_layers']*np.prod(expected_shape)*4
            assert snapshot['sequence_length']==n and len(snapshot['layers'])==config['num_hidden_layers']
            assert snapshot['logical_bytes']==snapshot['unique_storage_bytes']==expected_bytes
            for index,layer in enumerate(snapshot['layers']):
                assert layer['layer']==index
                for kind in ['key','value']:
                    assert layer[kind]=={'shape':expected_shape,'dtype':'torch.float32','elements':int(np.prod(expected_shape)),'logical_bytes':int(np.prod(expected_shape))*4}
            key=(row['case_id'],row['repeat'])
            if row['step']==0:prefixes[key]=snapshot['initial_prefix_sha256']
            assert row['historical_prefix_preserved']==(snapshot['initial_prefix_sha256']==prefixes[key])
            assert all(t>0 for t in row['seconds'].values())
            assert all(value>0 for value in row['rss_after_forward_bytes'].values())
    return {'status':'passed','positions':len(rows),'vocabulary_logits_per_position':config['vocab_size'],
            'within_tolerance':count_passed,'top1_equal':count_top,'maximum_absolute_error':max_error,
            'historical_prefix_preserved':sum(r['historical_prefix_preserved'] for r in rows),
            'checks':['frozen_sources','asset_hashes','all_saved_logits','prescribed_token_path','positions_and_masks','cache_dimensions','cache_logical_bytes','reported_prefix_hashes','complete_condition_coverage'],
            'scope':'Saved-vector and record audit; model weights checked at execution, hardware timing not independently reproduced'}


def verify(out):
    out=Path(out)
    try: result=audit(out)
    except Exception as exc:
        result={'status':'failed','error_type':type(exc).__name__,'message':str(exc)}
        (out/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        raise
    (out/'verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    return result


if __name__=='__main__':
    parser=argparse.ArgumentParser(__doc__);parser.add_argument('run',type=Path);args=parser.parse_args()
    print(json.dumps(verify(args.run),ensure_ascii=False,indent=2))
