#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Static checks: compile Python, node --check JS, scan for stale hard-coded hosts.

Usage: python scripts/check.py
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / 'src' / 'yunzhi_workbench'
failures = []


def _fail(msg):
    failures.append(msg)
    print('[FAIL]', msg)


def check_python():
    import py_compile
    files = (
        sorted(PKG.rglob('*.py'))
        + sorted((ROOT / 'tests').rglob('*.py'))
        + sorted((ROOT / 'scripts').glob('*.py'))
        + sorted((ROOT / 'packaging').glob('*.py'))
    )
    for f in files:
        try:
            py_compile.compile(str(f), doraise=True)
        except Exception as e:  # noqa: BLE001
            _fail('python compile %s: %s' % (f.relative_to(ROOT), e))
    print('[ok] python compile: %d files' % len(files))


def check_js():
    node = shutil.which('node')
    files = [PKG / 'webui' / n for n in (
        'shared.js', 'quick.js', 'studio_fallback.js', 'studio_canvas.js',
        'studio_api.js', 'studio.js', 'map_adapter.js', 'mapdata.js', 'presets.js',
    )]
    if not node:
        print('[skip] node not found; JS syntax check skipped')
        return
    for f in files:
        r = subprocess.run([node, '--check', str(f)], capture_output=True, text=True)
        if r.returncode != 0:
            _fail('node --check %s: %s' % (f.name, r.stderr[:200]))
    print('[ok] node --check: %d files' % len(files))


def check_quick_page_and_privacy():
    webui = PKG / 'webui'
    for name in ('theme.css', 'shared.js', 'quick.html', 'quick.css', 'quick.js'):
        if not (webui / name).is_file():
            _fail('missing quick-start asset: ' + name)
    html = (webui / 'studio.html').read_text(encoding='utf-8')
    for host in ('http://210.45.246.53:8088/m-api/', 'https://sports.aiyyd.com:9011/api/'):
        if host not in html:
            _fail('studio.html missing target preset: ' + host)
    quick = (webui / 'quick.html').read_text(encoding='utf-8')
    if '210.45.246.53:8088' not in quick:
        _fail('quick.html does not default to the HFUT endpoint')
    scan_suffixes = {
        '.py', '.js', '.css', '.html', '.json', '.md', '.txt', '.yml', '.yaml',
        '.toml', '.kt', '.java', '.xml', '.pro', '.kts', '.properties', '.gradle',
        '.sh', '.bat', '.ps1',
    }
    skip_dirs = {'.git', '.gradle', 'build', '__pycache__', '.pytest_cache', '.ruff_cache', 'node_modules'}
    self_path = Path(__file__).resolve()
    secret_patterns = (
        ('local user path', re.compile(r'(?i)(?:[a-z]:[\\/]+(?:users|admin)[\\/]+[^\\/\s]+|/(?:Users|home)/[^/\s]+)')),
        ('ADB serial', re.compile(r'\bAMRF[0-9A-Za-z]{6,}\b')),
        ('PEM/PGP private key', re.compile(r'-----BEGIN (?:[A-Z ]*PRIVATE KEY|PGP PRIVATE KEY BLOCK)-----')),
        ('GitHub token', re.compile(r'\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b')),
        ('JWT token', re.compile(r'\beyJ[A-Za-z0-9_-]{15,}\.eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}\b')),
    )
    before_fail_count = len(failures)

    def _is_skipped(p: Path) -> bool:
        return any(part in skip_dirs for part in p.relative_to(ROOT).parts)

    def _scan_file(f: Path):
        if f.resolve() == self_path or not f.is_file():
            return
        if f.suffix.lower() not in scan_suffixes and f.name != '.gitignore':
            return
        if _is_skipped(f):
            return
        text = f.read_text(encoding='utf-8', errors='ignore')
        rel = f.relative_to(ROOT)
        if re.search(r'(?i)HONOR\((?!XXX-AN10\))[A-Z0-9-]+\)', text):
            _fail('non-placeholder HONOR device model left in %s' % rel)
        is_test_file = rel.parts[0] == 'tests'
        for tok in re.findall(r'\b[0-9a-fA-F]{64}\b', text):
            chars = set(tok.lower())
            if chars == {'0'} or (is_test_file and chars == {'b'}):
                continue
            _fail('non-placeholder device fingerprint left in %s' % rel)
        for pat_name, rx in secret_patterns:
            if rx.search(text):
                _fail('%s found in %s' % (pat_name, rel))

    for sub in ('src', 'android', 'docs', 'examples', 'tests', 'scripts', 'packaging', '.github'):
        base = ROOT / sub
        if base.is_dir():
            for f in base.rglob('*'):
                _scan_file(f)
    for top in ROOT.iterdir():
        if top.is_file():
            _scan_file(top)

    import json
    rr_path = PKG / 'assets' / 'data' / 'real_runs.json'
    rr_text = rr_path.read_text(encoding='utf-8')
    if re.search(r'202[5-9]-\d{2}-\d{2}', rr_text):
        _fail('real_runs.json still contains recent (2025+) timestamps')
    rr_data = json.loads(rr_text)
    if rr_data.get('school') != 'STADIUM_400M':
        _fail('real_runs.json school should be STADIUM_400M, got %r' % rr_data.get('school'))
    rr_runs = rr_data.get('runs') or []
    for r in rr_runs:
        if not str(r.get('id', '')).startswith('RUN_'):
            _fail('real_runs.json non-anonymized id: %r' % r.get('id'))
        if r.get('deviceName') != 'HONOR(XXX-AN10)':
            _fail('real_runs.json non-placeholder deviceName: %r' % r.get('deviceName'))
        if r.get('appEdition') != '3.6.8' or r.get('sysEdition') != 'Android_15':
            _fail('real_runs.json non-unified app/sys edition in %s' % r.get('id'))
        if r.get('remake') != '0|{}' or str(r.get('isQualified')) != '1':
            _fail('real_runs.json unexpected remake/isQualified in %s' % r.get('id'))
        for pt in r.get('pointsList') or []:
            if int(float(pt.get('ts', 0))) >= 1735689600:
                _fail('real_runs.json point ts >= 2025-01-01 in %s' % r.get('id'))
                break
    if len(failures) == before_fail_count:
        print('[ok] quick page + HFUT presets + real_runs anonymization; no secrets or device identifiers')


if __name__ == '__main__':
    check_python()
    check_js()
    check_quick_page_and_privacy()
    if failures:
        print('\n%d check(s) failed' % len(failures))
        sys.exit(1)
    print('\nall static checks passed')
