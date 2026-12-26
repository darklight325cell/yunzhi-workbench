#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Build a zero-Java desktop release for Windows, macOS, or Linux.

Uses pure-Python gmssl crypto by default (no JDK/JRE, no assets/jars bundled).
Pass `--with-java-runtime` only when building a legacy bundle with a trimmed JRE.

Usage: python scripts/build_release.py [--with-java-runtime] [--skip-runtime]
"""
from __future__ import annotations

import argparse
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / 'build' / 'release'
DIST = BUILD / 'dist'
RUNTIME = BUILD / 'runtime'
APP = 'YunzhiWorkbench'
HIDDEN = [
    'yunzhi_workbench.server.server',
    'yunzhi_workbench.server.capture',
    'yunzhi_workbench.core.crypto',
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
    ns: dict = {}
    exec((ROOT / 'src' / 'yunzhi_workbench' / '__init__.py').read_text(encoding='utf-8'), ns)
    return ns['__version__']


def platform_slug() -> tuple[str, str]:
    sys_name = platform.system().lower()
    machine = platform.machine().lower()
    if machine in ('amd64', 'x86_64', 'x64'):
        arch = 'x64'
    elif machine in ('arm64', 'aarch64'):
        arch = 'arm64'
    else:
        arch = machine or 'unknown'
    if sys_name == 'windows':
        return 'windows', f'Windows-{arch}'
    if sys_name == 'darwin':
        return 'macos', f'macOS-{arch}'
    return 'linux', f'Linux-{arch}'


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


def build_runtime() -> None:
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


def run_pyinstaller(with_java: bool) -> None:
    if DIST.exists():
        shutil.rmtree(DIST)
    sep = os.pathsep
    pkg_root = ROOT / 'src' / 'yunzhi_workbench'
    args = [sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean',
            '--onedir', '--console', '--name', APP,
            '--distpath', str(DIST), '--workpath', str(BUILD / 'work'), '--specpath', str(BUILD / 'spec'),
            '--paths', str(ROOT / 'src'),
            '--add-data', str(pkg_root / 'webui') + sep + 'yunzhi_workbench/webui',
            '--add-data', str(pkg_root / 'assets' / 'osm_big.xml') + sep + 'yunzhi_workbench/assets',
            '--add-data', str(pkg_root / 'assets' / 'data') + sep + 'yunzhi_workbench/assets/data']
    if with_java:
        args += ['--add-data', str(pkg_root / 'assets' / 'jars') + sep + 'yunzhi_workbench/assets/jars']
    for h in HIDDEN:
        args += ['--hidden-import', h]
    for e in EXCLUDES:
        args += ['--exclude-module', e]
    args.append(str(ROOT / 'packaging' / 'launcher.py'))
    print('[pyinstaller]', ' '.join(args[:8]), '...')
    subprocess.run(args, check=True)


def _write_posix_launcher(path: Path) -> None:
    path.write_text(
        '#!/bin/sh\n'
        'cd "$(dirname "$0")"\n'
        f'exec "./{APP}" "$@"\n',
        encoding='utf-8',
        newline='\n',
    )
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _add_zip_with_modes(out_dir: Path, zip_path: Path) -> None:
    with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(out_dir.rglob('*')):
            if not f.is_file():
                continue
            rel = f.relative_to(DIST).as_posix()
            st = f.stat()
            zi = zipfile.ZipInfo(rel)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = (stat.S_IMODE(st.st_mode) & 0xFFFF) << 16
            with f.open('rb') as fh:
                z.writestr(zi, fh.read())


def package(ver: str, with_java: bool) -> Path:
    os_kind, label = platform_slug()
    out_dir = DIST / APP
    if with_java:
        runtime_dst = out_dir / 'runtime'
        if runtime_dst.exists():
            shutil.rmtree(runtime_dst)
        shutil.copytree(RUNTIME, runtime_dst)

    shutil.copyfile(ROOT / 'packaging' / 'README-使用说明.txt', out_dir / 'README-使用说明.txt')
    if os_kind == 'windows':
        start_bat = out_dir / 'start.bat'
        start_bat.write_text(
            '@echo off\r\ncd /d "%~dp0"\r\nstart "" "%CD%\\\\' + APP + '.exe"\r\n',
            encoding='ascii',
        )
        archive = BUILD / f'YunzhiWorkbench-v{ver}-{label}.zip'
        if archive.exists():
            archive.unlink()
        _add_zip_with_modes(out_dir, archive)
    elif os_kind == 'macos':
        _write_posix_launcher(out_dir / 'start.command')
        archive = BUILD / f'YunzhiWorkbench-v{ver}-{label}.zip'
        if archive.exists():
            archive.unlink()
        _add_zip_with_modes(out_dir, archive)
    else:
        _write_posix_launcher(out_dir / 'start.sh')
        archive = BUILD / f'YunzhiWorkbench-v{ver}-{label}.tar.gz'
        if archive.exists():
            archive.unlink()
        with tarfile.open(archive, 'w:gz') as tf:
            tf.add(out_dir, arcname=APP)

    print('[archive]', archive, '%.1f MB' % (archive.stat().st_size / 1024 / 1024))
    return archive


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--with-java-runtime', action='store_true',
                    help='bundle legacy trimmed JRE + assets/jars (disabled by default)')
    ap.add_argument('--skip-runtime', action='store_true',
                    help='reuse build/release/runtime when --with-java-runtime is set')
    args = ap.parse_args(argv)
    if args.with_java_runtime and not args.skip_runtime:
        build_runtime()
    run_pyinstaller(with_java=args.with_java_runtime)
    ver = version()
    archive = package(ver, with_java=args.with_java_runtime)
    print('[done] version', ver, '->', archive)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
