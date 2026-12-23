# -*- coding: utf-8 -*-
"""Unified command line interface for Yunzhi Workbench.

Usage::

    yunzhi-workbench <command> [options]

Commands
--------
    web       Start the local web workbench (127.0.0.1:8765)
    mock      Start the local cryptographic sandbox server (127.0.0.1:8766)
    run       Generate a trajectory / session bundle offline
    push      Push a session bundle to a target (sandbox by default)
    adaptive  Adaptive calibration loop (fetch -> stats -> plan -> loop)
    validate  Run the four-tier validator
    cleanup   Delete generated records (dry-run by default)
    doctor    Environment self-check (read-only)
"""
from __future__ import annotations

import importlib
import sys

from . import __version__

COMMANDS = {
    'web': ('yunzhi_workbench.server.server', 'Start the local web workbench (127.0.0.1:8765)'),
    'mock': ('yunzhi_workbench.core.mock_server', 'Start the local cryptographic sandbox server (127.0.0.1:8766)'),
    'run': ('yunzhi_workbench.core.session', 'Generate a trajectory / session bundle offline'),
    'push': ('yunzhi_workbench.core.push', 'Push a session bundle to a target (sandbox by default)'),
    'adaptive': ('yunzhi_workbench.core.adaptive', 'Adaptive calibration loop'),
    'validate': ('yunzhi_workbench.core.validator', 'Run the four-tier validator'),
    'cleanup': ('yunzhi_workbench.core.cleanup', 'Delete generated records (dry-run by default)'),
    'doctor': ('yunzhi_workbench.doctor', 'Environment self-check (read-only)'),
}


def _print_help():
    print('yunzhi-workbench %s — local running-trajectory simulation & validation toolkit' % __version__)
    print()
    print('Usage: yunzhi-workbench <command> [options]')
    print()
    print('Commands:')
    for name, (_, desc) in COMMANDS.items():
        print('  %-9s %s' % (name, desc))
    print()
    print('Run "yunzhi-workbench <command> --help" for command-specific options.')
    print('Default network scope: loopback only (127.0.0.1). No automatic uploads.')


def _ensure_utf8_streams():
    """Make redirected stdout/stderr UTF-8 safe (Windows CI runners default to cp1252)."""
    for stream in (sys.stdout, sys.stderr):
        if stream is None:
            continue
        try:
            if not stream.isatty():
                stream.reconfigure(encoding='utf-8', errors='replace')
        except Exception:  # noqa: BLE001
            pass


def main(argv=None):
    _ensure_utf8_streams()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ('-h', '--help'):
        _print_help()
        return 0
    if argv[0] in ('-V', '--version'):
        print(__version__)
        return 0
    cmd, rest = argv[0], argv[1:]
    if cmd not in COMMANDS:
        print('yunzhi-workbench: unknown command %r (try --help)' % cmd, file=sys.stderr)
        return 2
    module_name, _ = COMMANDS[cmd]
    module = importlib.import_module(module_name)
    rc = module.main(rest)
    return rc if isinstance(rc, int) else 0


if __name__ == '__main__':
    raise SystemExit(main())
