#!/usr/bin/env python3
"""Offline package self-check for the literature-retrieval Skill.

No network, no attempt creation. Checks the package contract and obvious
secret/leak patterns; prints a machine-readable report.
"""
from __future__ import annotations
import argparse, json, re, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REQUIRED = [
    'SKILL.md', 'README.md', 'examples/case.json',
    'scripts/run_case.py', 'scripts/audit_result.py', 'scripts/contract.py',
    'scripts/rank.py', 'scripts/records.py', 'scripts/case_input.py', 'scripts/review_report.py',
]
SECRET = re.compile(r'(cpk_[A-Za-z0-9]{8,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|Bearer\s+[A-Za-z0-9._-]{20,})')

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--run-tests', action='store_true')
    a = ap.parse_args()
    checks = []
    for rel in REQUIRED:
        checks.append({'check': 'exists:' + rel, 'ok': (ROOT / rel).is_file()})
    skill = (ROOT / 'SKILL.md').read_text() if (ROOT / 'SKILL.md').exists() else ''
    checks.append({'check': 'frontmatter:name', 'ok': bool(re.search(r'^name:\s*\S+', skill, re.M))})
    checks.append({'check': 'frontmatter:description', 'ok': bool(re.search(r'^description:\s*\S+', skill, re.M))})
    for p in sorted((ROOT / 'scripts').glob('*.py')):
        try:
            compile(p.read_text(), str(p), 'exec')
            checks.append({'check': 'compile:' + p.name, 'ok': True})
        except Exception as e:
            checks.append({'check': 'compile:' + p.name, 'ok': False, 'error': str(e)})
    leaks = []
    for p in ROOT.rglob('*'):
        if p.is_file() and p.suffix in {'.md', '.txt', '.py', '.json'}:
            if SECRET.search(p.read_text(errors='ignore')):
                leaks.append(str(p.relative_to(ROOT)))
    checks.append({'check': 'no_secret_like', 'ok': not leaks, 'leaks': leaks})
    checks.append({'check': 'no_trace_in_package', 'ok': not list(ROOT.rglob('trace.jsonl'))})
    checks.append({'check': 'no_pycache', 'ok': not list(ROOT.rglob('__pycache__')) and not list(ROOT.rglob('*.pyc'))})
    if a.run_tests:
        tests = ROOT / 'tests'
        if tests.is_dir():
            p = subprocess.run([sys.executable, '-B', '-m', 'unittest', 'discover', '-s', 'tests', '-q'], cwd=ROOT, capture_output=True, text=True)
            checks.append({'check': 'tests:package', 'ok': p.returncode == 0, 'stderr': p.stderr[-400:] if p.returncode else ''})
        else:
            checks.append({'check': 'tests:package', 'ok': False, 'error': 'tests/ missing'})
    ok = all(c['ok'] for c in checks)
    report = {'ok': ok, 'root': str(ROOT), 'checks': checks}
    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        for c in checks:
            print(('[PASS]' if c['ok'] else '[FAIL]'), c['check'])
        print(json.dumps({'ok': ok, 'checks': len(checks)}, ensure_ascii=False))
    return 0 if ok else 1

if __name__ == '__main__':
    raise SystemExit(main())
