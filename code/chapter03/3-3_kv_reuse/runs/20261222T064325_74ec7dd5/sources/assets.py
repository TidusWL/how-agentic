"""List pinned local profiles; download only explicitly selected safetensors assets."""
import argparse
import hashlib
import json
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def read(path): return json.loads(Path(path).read_text(encoding='utf-8'))
def save(path, obj):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def sha(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''): digest.update(block)
    return digest.hexdigest()


def profile(name):
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', name): raise ValueError('Invalid profile name')
    value = read(ROOT/'models.json')['profiles'][name]
    if not re.fullmatch(r'[0-9a-f]{40}', value['revision']): raise ValueError('Pin a complete revision SHA')
    return value


def folder(name):
    return ROOT/'assets'/name/profile(name)['revision']


def remote_meta(p, revision):
    with urllib.request.urlopen(f"https://huggingface.co/api/models/{p['repo_id']}/revision/{revision}?blobs=true", timeout=60) as r:
        return json.load(r)


def validate(name):
    p, out = profile(name), folder(name)
    manifest = read(out/'asset_manifest.json')
    assert manifest['repo_id'] == p['repo_id'] and manifest['revision'] == p['revision']
    assert set(manifest['files']) == set(p['files'])
    for name_, details in manifest['files'].items():
        assert sha(out/name_) == details['sha256'], 'Asset mismatch: '+name_
    assert manifest['files']['model.safetensors']['sha256'] == p['weight_sha256']
    return manifest


def prepare(name):
    p = profile(name)
    out = folder(name)
    if (out/'asset_manifest.json').exists():
        try:
            validate(name)
            print('ASSETS='+str(out), flush=True)
            return
        except (AssertionError, FileNotFoundError, KeyError):
            pass
    meta = remote_meta(p, p['revision'])
    assert meta['sha'] == p['revision']
    available = {entry['rfilename']: entry for entry in meta['siblings']}
    out = folder(name); out.mkdir(parents=True, exist_ok=True)
    manifest = {'repo_id': p['repo_id'], 'revision': p['revision'], 'prepared_at': datetime.now(timezone.utc).isoformat(), 'files': {}}
    for filename in p['files']:
        if '/' in filename or '\\' in filename or filename.endswith(('.bin', '.py')): raise ValueError('Only named root data assets allowed')
        expected = available[filename]
        path = out/filename
        def matches(candidate):
            if not candidate.exists() or candidate.stat().st_size != expected['size']: return False
            if expected.get('lfs'): return sha(candidate) == expected['lfs']['sha256']
            data = candidate.read_bytes()
            return hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest() == expected['blobId']
        if not matches(path):
            url = f"https://huggingface.co/{p['repo_id']}/resolve/{p['revision']}/{filename}"
            temporary = path.with_suffix(path.suffix+'.partial')
            with urllib.request.urlopen(url, timeout=90) as response, temporary.open('wb') as dest:
                while block := response.read(1024*1024): dest.write(block)
            if not matches(temporary): raise ValueError('Downloaded asset hash mismatch: '+filename)
            temporary.replace(path)
        manifest['files'][filename] = {'sha256': sha(path), 'size': path.stat().st_size, 'git_blob': expected['blobId']}
        print('Verified '+filename, flush=True)
    save(out/'asset_manifest.json', manifest)
    validate(name)
    print('ASSETS='+str(out), flush=True)


def main():
    parser = argparse.ArgumentParser(__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    listing = sub.add_parser('list'); listing.add_argument('--online', action='store_true')
    prep = sub.add_parser('prepare'); prep.add_argument('--model', required=True)
    args = parser.parse_args()
    if args.command == 'prepare': prepare(args.model)
    else:
        for name, p in read(ROOT/'models.json')['profiles'].items():
            row = {'profile': name, **p, 'assets_present': (folder(name)/'asset_manifest.json').exists()}
            if args.online: row['current_repository_head'] = remote_meta(p, 'main')['sha']
            print(json.dumps(row, ensure_ascii=False))
        print('当前仓库提交与本实验固定版本分别显示；不会自动升级或替换模型。')


if __name__ == '__main__': main()
