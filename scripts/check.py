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
    files = sorted(PKG.rglob('*.py')) + sorted((ROOT / 'tests').glob('*.py'))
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
    scan_suffixes = {'.py', '.js', '.html', '.json', '.md', '.txt', '.yml', '.yaml'}
    for f in PKG.rglob('*'):
        if f.is_file() and f.suffix.lower() in scan_suffixes:
            text = f.read_text(encoding='utf-8', errors='ignore')
            if re.search(r'HONOR\((?!XXX-AN10\))[A-Z0-9-]+\)', text):
                _fail('non-placeholder HONOR device model left in %s' % f.relative_to(PKG))
            for tok in re.findall(r'\b[0-9a-f]{64}\b', text):
                if set(tok) != {'0'}:
                    _fail('non-placeholder device fingerprint left in %s' % f.relative_to(PKG))
    print('[ok] quick page + HFUT presets present; no personal device identifiers')


if __name__ == '__main__':
    check_python()
    check_js()
    check_quick_page_and_privacy()
    if failures:
        print('\n%d check(s) failed' % len(failures))
        sys.exit(1)
    print('\nall static checks passed')
