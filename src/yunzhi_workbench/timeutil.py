# -*- coding: utf-8 -*-
"""Fixed China Standard Time (UTC+8) helpers.

The original app/server timestamps are expressed in Beijing local time.  Formatting and
parsing through the host timezone makes tests and generated bundles differ between
machines (e.g. UTC GitHub runners vs. an Asia/Shanghai desktop), so all persisted and
server-visible time strings go through these helpers instead.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

CN_TZ = timezone(timedelta(hours=8))
_FORMATS = ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M')


def parse_epoch_cn(dt_str) -> int:
    """Parse a Beijing-local datetime string into a UTC epoch (seconds)."""
    s = str(dt_str or '').strip().replace('T', ' ')
    for fmt in _FORMATS:
        try:
            return int(datetime.strptime(s, fmt).replace(tzinfo=CN_TZ).timestamp())
        except ValueError:
            continue
    raise ValueError('无法解析北京时间（期望 YYYY-MM-DD HH:MM[:SS]）: %r' % (dt_str,))


def format_epoch_cn(epoch) -> str:
    """Format a UTC epoch as a Beijing-local ``YYYY-MM-DD HH:MM:SS`` string."""
    return datetime.fromtimestamp(int(epoch), CN_TZ).strftime('%Y-%m-%d %H:%M:%S')


def now_epoch_cn() -> int:
    return int(datetime.now(CN_TZ).timestamp())
