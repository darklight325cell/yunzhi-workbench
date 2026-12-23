# -*- coding: utf-8 -*-
"""Package resource paths (single source of truth for bundled assets)."""
from __future__ import annotations

from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
ASSETS_DIR = PACKAGE_DIR / 'assets'
WEBUI_DIR = PACKAGE_DIR / 'webui'
DATA_DIR = ASSETS_DIR / 'data'
JARS_DIR = ASSETS_DIR / 'jars'
OSM_XML_PATH = ASSETS_DIR / 'osm_big.xml'
REAL_RUNS_JSON = DATA_DIR / 'real_runs.json'
REPO_ROOT = PACKAGE_DIR.parents[1]
