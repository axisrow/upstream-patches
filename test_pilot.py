#!/usr/bin/env python3
"""Run actual git patch/rebase operations on disposable synthetic source only."""
import json
from pathlib import Path
import tempfile
import time
from patch_queue import git, evaluate, digest

HERE = Path(__file__).resolve().parent
start = time.monotonic()
with tempfile.TemporaryDirectory(prefix='patchqueue-pilot-') as tmp:
    root = Path(tmp)
    base = root / 'upstream-fixture'; base.mkdir()
    meta = root / 'manifest'; meta.mkdir()
    state = root / 'state'
    git(['init', '-b', 'main'], base)
    source = base / 'calculator.py'
    def commit(text, message):
        source.write_text(text)
        git(['add', 'calculator.py'], base)
        git(['commit', '-m', message], base)
        return git(['rev-parse', 'HEAD'], base)
    original = commit('def total(qty, price):\n    return qty + price\n', 'synthetic upstream bug')
    git(['tag', 'fake-0.181.0-bug'], base)
    git(['switch', '-c', 'own-fix'], base)
    commit('def total(qty, price):\n    return qty * price\n', 'fix synthetic calculation defect')
    (meta / 'bug.patch').write_text(git(['format-patch', '-1', '--stdout'], base) + '\n')
    git(['checkout', '--detach', original], base)
    commit('def total(qty, price):\n    return price * qty\n', 'synthetic upstream fixed independently')
    git(['tag', 'fake-0.181.0-fixed'], base)
    git(['checkout', '--detach', original], base)
    commit('def total(qty, price):\n    return qty - price\n', 'synthetic divergent conflicting change')
    git(['tag', 'fake-0.181.0-conflict'], base)
    (meta / 'repro.py').write_text('''import sys, os\nsys.path.insert(0, os.getcwd())\nfrom calculator import total\nif total(3, 5) != 15:\n    print("KNOWN_BUG:TOTAL")\n    sys.exit(1)\nprint("PASS:TOTAL")\n''')
    m = {'synthetic': True, 'patches': [{'id': 'synthetic-calculator-bug',
         'upstream_repro': 'https://example.invalid/synthetic/issue/1#repro',
         'patch': 'bug.patch', 'test': 'repro.py', 'fail_marker': 'KNOWN_BUG:TOTAL',
         'pass_marker': 'PASS:TOTAL'}]}
    manifest = meta / 'manifest.json'; manifest.write_text(json.dumps(m, sort_keys=True))
    results = {}
    def check(name, ref, expected, entry=manifest):
        start_case = time.monotonic()
        report = evaluate(base, ref, entry, state)
        report['case_elapsed_seconds'] = round(time.monotonic() - start_case, 3)
        results[name] = report
        assert report['status'] == expected, (name, report)
        print(name, expected, report['case_elapsed_seconds'], 's', flush=True)
        return report
    a = check('A_known_bug_patch', 'fake-0.181.0-bug', 'PASS')
    assert [e['result'] for e in a['events'] if 'result' in e] == ['KNOWN_FAIL', 'PASS', 'PASS']
    b = check('B_official_fix_simulated_retire', 'fake-0.181.0-fixed', 'PASS')
    assert any(e.get('action') == 'RETIRE' for e in b['events']) and b['base_sha'] == b['head_sha']
    before = len(list(state.glob('*/receipt.json')))
    c = check('C_conflict_no_release', 'fake-0.181.0-conflict', 'BLOCKED')
    assert 'conflict' in c['reason'] and len(list(state.glob('*/receipt.json'))) == before
    (meta/'infra.py').write_text('raise RuntimeError("synthetic test infrastructure broke")\n')
    m['patches'][0]['test'] = 'infra.py'; infra = meta/'infra.json'; infra.write_text(json.dumps(m))
    d = check('D_infra_failure_no_release', 'fake-0.181.0-bug', 'BLOCKED', infra)
    assert 'unexpected probe exit' in d['reason'] and len(list(state.glob('*/receipt.json'))) == before
    e = check('E_identical_input_no_build', 'fake-0.181.0-bug', 'NO_OP')
    assert e['builds'] == e['probes'] == 0 and e['artifact_sha256'] == a['artifact_sha256']
    del m['patches'][0]['upstream_repro']; missing = meta/'missing-repro.json'; missing.write_text(json.dumps(m))
    f = check('F_reject_missing_repro', 'fake-0.181.0-bug', 'BLOCKED', missing)
    assert 'repro link required' in f['reason'] and len(list(state.glob('*/receipt.json'))) == before
    # Retain exact fixture inputs for independent replay; no user or production data.
    (HERE/'fixture-manifest.json').write_text(manifest.read_text()+'\n')
    (HERE/'fixture.patch').write_text((meta/'bug.patch').read_text())
    (HERE/'fixture-repro.py').write_text((meta/'repro.py').read_text())
    report = {'synthetic': True, 'official_release': False, 'cases_passed': len(results),
          'inference_requests': 0, 'synthetic_artifacts_created': before,
          'elapsed_seconds': round(time.monotonic()-start,3), 'results': results}
    (HERE/'report.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps({k:v for k,v in report.items() if k != 'results'}, indent=2))
