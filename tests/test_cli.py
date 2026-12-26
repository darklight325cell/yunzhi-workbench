# -*- coding: utf-8 -*-
"""Unified CLI smoke tests (no network, no upload)."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(*args, timeout=90):
    return subprocess.run([sys.executable, '-m', 'yunzhi_workbench', *args],
                          cwd=str(ROOT), capture_output=True, text=True, encoding='utf-8',
                          errors='replace', timeout=timeout)


def test_top_level_help_lists_commands():
    r = _run('--help')
    assert r.returncode == 0
    for cmd in ('web', 'mock', 'run', 'push', 'adaptive', 'validate', 'cleanup', 'doctor'):
        assert cmd in r.stdout


def test_version_flag():
    from yunzhi_workbench import __version__
    r = _run('--version')
    assert r.returncode == 0
    assert r.stdout.strip() == __version__


def test_unknown_command_returns_2():
    r = _run('not-a-command')
    assert r.returncode == 2


def test_doctor_is_clean_readonly():
    r = _run('doctor')
    assert r.returncode == 0, r.stdout + r.stderr
    assert 'Yunzhi Workbench environment check' in r.stdout
    assert 'Crypto :' in r.stdout
    assert 'jars   : ok' in r.stdout
    assert 'no upload' in r.stdout.lower() or 'no network' in r.stdout.lower()


def test_doctor_json():
    import json
    r = _run('doctor', '--json')
    assert r.returncode == 0, r.stdout + r.stderr
    d = json.loads(r.stdout)
    assert d['ok_python'] is True and d['webui'] is True
    assert d['crypto_backend'] == 'python' and d['crypto_ok'] is True


def test_web_help():
    r = _run('web', '--help')
    assert r.returncode == 0
    assert '--port' in r.stdout and '--no-browser' in r.stdout


def test_all_subcommand_help_smoke():
    for cmd in ('mock', 'run', 'push', 'adaptive', 'validate', 'cleanup'):
        r = _run(cmd, '--help')
        assert r.returncode == 0, (cmd, r.stderr[:300])
        assert 'usage' in r.stdout.lower(), cmd
