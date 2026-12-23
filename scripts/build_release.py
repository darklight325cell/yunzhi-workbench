#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Build a novice-friendly Windows release: PyInstaller onedir exe + trimmed JRE + README, zipped.

Usage: python scripts/build_release.py [--skip-runtime]
Requires: PyInstaller, JDK (jlink), Windows (for the default artifact; works on other OS with adjusted names).
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / 'build' / 'release'
DIST = BUILD / 'dist'
RUNTIME = BUILD / 'runtime'
APP = 'YunzhiWorkbench'
HIDDEN = [
    'yunzhi_workbench.server.server',
    'yunzhi_workbench.core.mock_server',
    'yunzhi_workbench.core.session',
    'yunzhi_workbench.core.push',
    'yunzhi_workbench.core.adaptive',
    'yunzhi_workbench.core.validator',
    'yunzhi_workbench.core.cleanup',
    'yunzhi_workbench.doctor',
]
EXCLUDES = ['scipy', 'sklearn', 'matplotlib', 'pandas', 'IPython', 'notebook', 'pytest',
            'tkinter', 'PyQt5', 'PySide6', 'gi']


def version() -> str:
    ns = {}
    exec((ROOT / 'src' / 'yunzhi_workbench' / '__init__.py').read_text(encoding='utf-8'), ns)
    return ns['__version__']


def find_jlink() -> str:
    env = os.environ.get('JAVA_HOME', '')
    cands = []
    if env:
        cands.append(Path(env) / 'bin' / ('jlink.exe' if os.name == 'nt' else 'jlink'))
    cands.append(Path(shutil.which('jlink') or ''))
    java = shutil.which('java')
    if java:
        jp = Path(java).resolve()
        for parent in (jp.parent, jp.parent.parent):
            cands.append(parent / 'bin' / ('jlink.exe' if os.name == 'nt' else 'jlink'))
    for c in cands:
        if c and c.is_file():
            return str(c)
    raise SystemExit('jlink not found; install a JDK (17+) or set JAVA_HOME')


def build_runtime():
    jlink = find_jlink()
    if RUNTIME.exists():
        shutil.rmtree(RUNTIME)
    RUNTIME.parent.mkdir(parents=True, exist_ok=True)
    cmd = [jlink, '--add-modules', 'java.base,java.logging,java.xml',
           '--strip-debug', '--no-header-files', '--no-man-pages', '--output', str(RUNTIME)]
    print('[runtime]', ' '.join(cmd))
    subprocess.run(cmd, check=True)
    size = sum(f.stat().st_size for f in RUNTIME.rglob('*') if f.is_file())
    print('[runtime] %.1f MB' % (size / 1024 / 1024))


def run_pyinstaller():
    if DIST.exists():
        shutil.rmtree(DIST)
    sep = os.pathsep
    args = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
            '--onedir', '--console', '--name', APP,
            '--distpath', str(DIST), '--workpath', str(BUILD / 'work'), '--specpath', str(BUILD / 'spec'),
            '--paths', str(ROOT / 'src'),
            '--add-data', str(ROOT / 'src' / 'yunzhi_workbench' / 'webui') + sep + 'yunzhi_workbench/webui',
            '--add-data', str(ROOT / 'src' / 'yunzhi_workbench' / 'assets') + sep + 'yunzhi_workbench/assets']
    for h in HIDDEN:
        args += ['--hidden-import', h]
    for e in EXCLUDES:
        args += ['--exclude-module', e]
    args.append(str(ROOT / 'packaging' / 'launcher.py'))
    print('[pyinstaller]', ' '.join(args[:8]), '...')
    subprocess.run(args, check=True)


def package(ver: str) -> Path:
    out_dir = DIST / APP
    runtime_dst = out_dir / 'runtime'
    if runtime_dst.exists():
        shutil.rmtree(runtime_dst)
    shutil.copytree(RUNTIME, runtime_dst)
    shutil.copyfile(ROOT / 'packaging' / 'README-使用说明.txt', out_dir / 'README-使用说明.txt')
    start_bat = out_dir / 'start.bat'
    start_bat.write_text('@echo off\r\ncd /d "%~dp0"\r\nstart "" "%CD%\\\\' + APP + '.exe"\r\n', encoding='ascii')
    zip_path = BUILD / ('YunzhiWorkbench-v%s-Windows-x64.zip' % ver)
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(out_dir.rglob('*')):
            if f.is_file():
                z.write(f, f.relative_to(DIST))
    print('[zip]', zip_path, '%.1f MB' % (zip_path.stat().st_size / 1024 / 1024))
    return zip_path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--skip-runtime', action='store_true', help='reuse build/release/runtime')
    args = ap.parse_args(argv)
    if not args.skip_runtime:
        build_runtime()
    run_pyinstaller()
    ver = version()
    zip_path = package(ver)
    print('[done] version', ver, '->', zip_path)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
