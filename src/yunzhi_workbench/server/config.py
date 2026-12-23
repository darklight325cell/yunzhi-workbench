# -*- coding: utf-8 -*-
"""Backward-compatible path aliases (canonical definition lives in ``yunzhi_workbench.paths``)."""
from ..paths import ASSETS_DIR, DATA_DIR, JARS_DIR, OSM_XML_PATH, PACKAGE_DIR, REAL_RUNS_JSON, REPO_ROOT, WEBUI_DIR

HERE = PACKAGE_DIR
ROOT = REPO_ROOT
VAL_DIR = DATA_DIR
WEB_DIR = WEBUI_DIR

__all__ = ['HERE', 'ROOT', 'VAL_DIR', 'WEB_DIR', 'PACKAGE_DIR', 'ASSETS_DIR', 'DATA_DIR',
           'JARS_DIR', 'OSM_XML_PATH', 'REAL_RUNS_JSON', 'REPO_ROOT', 'WEBUI_DIR']
