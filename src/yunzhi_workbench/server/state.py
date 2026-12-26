# -*- coding: utf-8 -*-
"""Process-wide state & configuration constants."""
from __future__ import annotations

import os
import threading
import time
from collections import OrderedDict

from ..core import mock_server
from ..paths import OSM_XML_PATH
from .capture import CaptureProxyManager

MOCK_ENGINE = mock_server.MockMapiEngine()
CAPTURE_MANAGER = CaptureProxyManager()

_SERVER_STARTED = time.time()

CAMPUS_FENCE = [
    (117.2065, 31.7720),
    (117.2145, 31.7720),
    (117.2145, 31.7775),
    (117.2065, 31.7775),
]

CAMPUS_POINTS = [
    (117.209729, 31.772317),
    (117.211008, 31.772021),
    (117.212034, 31.774222),
    (117.211321, 31.774904),
]

PROFILE_DEVICES = {
    'honor_kirin': ('HONOR(XXX-AN10)', '17'),
    'xiaomi_snapdragon': ('Xiaomi(2211133C)', '14'),
    'huawei_harmony': ('HUAWEI(ALN-AL00)', '12'),
    'bbk_dimensity': ('vivo(V2324A)', '14'),
}

_OSM_LOCK = threading.Lock()

_OSM_GRAPH_CACHE = OrderedDict()

MAX_OSM_CACHE = 8

MAX_BODY_BYTES = 5 * 1024 * 1024

ALLOWED_STATIC_FILES = frozenset({
    '/theme.css',
    '/shared.js',
    '/quick.html',
    '/quick.css',
    '/quick.js',
    '/studio.html',
    '/studio.css',
    '/studio_fallback.js',
    '/studio_canvas.js',
    '/studio_api.js',
    '/studio.js',
    '/index.html',
    '/map_adapter.js',
    '/mapdata.js',
    '/presets.js',
})

PROD_CONFIRM_PHRASE = os.environ.get('YZ_PROD_CONFIRM', 'PRODUCTION_WRITE_CONFIRMED')

_PROD_JOBS = {}

_PROD_JOBS_LOCK = threading.Lock()

_PROD_JOB_TTL_S = 3600

ONECLICK_LOCK = threading.Lock()

