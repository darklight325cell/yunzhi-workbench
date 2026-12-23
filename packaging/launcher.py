# -*- coding: utf-8 -*-
"""PyInstaller entrypoint: start the local web workbench (opens browser)."""
from __future__ import annotations

import sys
import traceback


def main() -> int:
    argv = sys.argv[1:]
    try:
        from yunzhi_workbench.cli import main as cli_main
        rc = cli_main(['web'] + argv)
    except SystemExit as exc:
        rc = exc.code if isinstance(exc.code, int) else 1
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        rc = 1
    if rc not in (0, None) and '--no-pause' not in argv:
        try:
            input('按回车键退出...')
        except (EOFError, OSError, KeyboardInterrupt):
            pass
    return rc if isinstance(rc, int) else 0


if __name__ == '__main__':
    raise SystemExit(main())
