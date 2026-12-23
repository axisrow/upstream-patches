#!/usr/bin/env python3
"""Offline synthetic patch-queue proof of concept; never an official release builder."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse

ENV = {'PATH': os.defpath, 'LANG': 'C.UTF-8', 'GIT_CONFIG_NOSYSTEM': '1',
       'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_TERMINAL_PROMPT': '0',
       'GIT_ALLOW_PROTOCOL': 'file', 'GIT_AUTHOR_NAME': 'Synthetic QA',
       'GIT_AUTHOR_EMAIL': 'qa@example.invalid', 'GIT_COMMITTER_NAME': 'Synthetic QA',
       'GIT_COMMITTER_EMAIL': 'qa@example.invalid', 'PYTHONDONTWRITEBYTECODE': '1'}

class Blocked(Exception):
    pass

def run(argv, cwd, timeout=15):
    return subprocess.run(argv, cwd=cwd, env=ENV, text=True, capture_output=True, timeout=timeout)

def git(args, cwd):
    p = run(['git', '-c', 'core.hooksPath=/dev/null', *args], cwd)
    if p.returncode:
        raise Blocked(f'git {args[0]} failed: {p.stderr.strip()[:500]}')
    return p.stdout.strip()

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def resource(root, value):
    path = (root / value).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise Blocked(f'missing/outside fixture resource: {value}')
    return path

def validate(manifest_path):
    m = json.loads(manifest_path.read_text())
    if m.get('synthetic') is not True or not m.get('patches'):
        raise Blocked('pilot accepts explicitly synthetic manifests only')
    patches = []
    ids = set()
    for p in m['patches']:
        url = urlparse(p.get('upstream_repro', ''))
        if url.scheme != 'https' or url.hostname != 'example.invalid' or not url.fragment:
            raise Blocked('synthetic upstream repro link required; no real issue is fabricated')
        if p['id'] in ids or not p.get('fail_marker') or not p.get('pass_marker'):
            raise Blocked('duplicate or incomplete patch identity')
        ids.add(p['id'])
        patches.append((p, resource(manifest_path.parent, p['patch']), resource(manifest_path.parent, p['test'])))
    return patches

def probe(test, p, checkout):
    try:
        proc = run([sys.executable, str(test)], checkout)
    except (subprocess.TimeoutExpired, OSError) as exc:
        raise Blocked(f'{p["id"]}: probe infrastructure failed: {exc}') from exc
    lines = proc.stdout.splitlines()
    if proc.returncode == 0 and p['pass_marker'] in lines and p['fail_marker'] not in lines:
        return 'PASS'
    if proc.returncode == 1 and p['fail_marker'] in lines and p['pass_marker'] not in lines:
        return 'KNOWN_FAIL'
    raise Blocked(f'{p["id"]}: unexpected probe exit {proc.returncode}; no recognized result')

def evaluate(base, ref, manifest_path, state):
    start = time.monotonic()
    events = []
    base, manifest_path, state = map(lambda x: Path(x).resolve(), (base, manifest_path, state))
    try:
        patches = validate(manifest_path)
        sha = git(['rev-parse', '--verify', ref + '^{commit}'], base)
        key = hashlib.sha256(json.dumps({'base': sha, 'manifest': digest(manifest_path),
              'runner': digest(Path(__file__)), 'files': [(p['id'], digest(patch), digest(test))
              for p, patch, test in patches]}, sort_keys=True).encode()).hexdigest()
        dest = state / key
        receipt = dest / 'receipt.json'
        artifact = dest / 'synthetic-release.tar'
        if receipt.is_file():
            previous = json.loads(receipt.read_text())
            if previous.get('fingerprint') != key or not artifact.is_file() or digest(artifact) != previous.get('artifact_sha256'):
                raise Blocked('existing release receipt/artifact mismatch')
            return {'status': 'NO_OP', 'base_sha': sha, 'fingerprint': key,
                    'artifact_sha256': previous['artifact_sha256'], 'builds': 0, 'probes': 0,
                    'elapsed_seconds': round(time.monotonic() - start, 3)}
        with tempfile.TemporaryDirectory(prefix='synthetic-checkout-') as tmp:
            checkout = Path(tmp) / 'checkout'
            git(['clone', '--local', '--no-hardlinks', '--no-checkout', str(base), str(checkout)], Path(tmp))
            git(['checkout', '--detach', sha], checkout)
            # Measure every patch against the same CLEAN upstream before applying any.
            needed = []
            for p, patch, test in patches:
                result = probe(test, p, checkout)
                events.append({'patch': p['id'], 'probe': 'clean_upstream', 'result': result})
                if result == 'KNOWN_FAIL':
                    needed.append((p, patch, test))
                else:
                    events.append({'patch': p['id'], 'action': 'RETIRE'})
            for p, patch, test in needed:
                try:
                    git(['am', '--3way', str(patch)], checkout)
                except Blocked as exc:
                    run(['git', 'am', '--abort'], checkout)
                    raise Blocked(f'{p["id"]}: patch conflict or apply failure') from exc
                result = probe(test, p, checkout)
                events.append({'patch': p['id'], 'probe': 'after_apply', 'result': result})
                if result != 'PASS':
                    raise Blocked(f'{p["id"]}: patch did not fix known defect')
            for p, _, test in patches:
                result = probe(test, p, checkout)
                events.append({'patch': p['id'], 'probe': 'final_tree', 'result': result})
                if result != 'PASS':
                    raise Blocked(f'{p["id"]}: final regression failed')
            # Synthetic artifact only. Stage first; do not make a release directory on failure.
            state.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix='artifact-', dir=state) as stage:
                stage = Path(stage)
                tar = stage / artifact.name
                git(['archive', '--format=tar', '--output', str(tar), 'HEAD'], checkout)
                report = {'status': 'PASS', 'synthetic': True, 'base_sha': sha,
                          'head_sha': git(['rev-parse', 'HEAD'], checkout), 'fingerprint': key,
                          'artifact_sha256': digest(tar), 'events': events, 'builds': 1,
                          'probes': sum('probe' in e for e in events),
                          'elapsed_seconds': round(time.monotonic() - start, 3)}
                (stage / receipt.name).write_text(json.dumps(report, indent=2) + '\n')
                # Atomically publish the complete synthetic receipt+artifact together.
                os.rename(stage, dest)
                return report
    except (Blocked, KeyError, ValueError, TypeError, OSError, subprocess.TimeoutExpired) as exc:
        return {'status': 'BLOCKED', 'reason': str(exc), 'events': events, 'builds': 0,
                'elapsed_seconds': round(time.monotonic() - start, 3)}

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--repo', required=True)
    ap.add_argument('--ref', required=True)
    ap.add_argument('--manifest', required=True)
    ap.add_argument('--state', required=True)
    args = ap.parse_args()
    report = evaluate(args.repo, args.ref, args.manifest, args.state)
    print(json.dumps(report, indent=2))
    return 0 if report['status'] in {'PASS', 'NO_OP'} else 2

if __name__ == '__main__':
    raise SystemExit(main())
