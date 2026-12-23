/* Yunzhi Workbench — Vector Map Canvas & HiDPI Telemetry Charts (window.YZStudio) */
(function (global) {
  'use strict';

  var YZStudio = global.YZStudio = global.YZStudio || {};
  var U = global.YZShared;

  function cssVar(name, fallback) {
    var v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  }

  /* ---------- Interactive Offline Vector Map Controller ---------- */
  function createVectorMapController(opts) {
    var cv = opts.canvasEl;
    var hoverTip = opts.hoverTipEl;
    var getState = opts.getState;
    var onPick = opts.onPick;
    var onRemoveVia = opts.onRemoveVia;

    var view = {
      ox: 0, oy: 0, scale: 1,
      dragging: false, dragStartPin: false,
      dragPinWx: 0, dragPinWy: 0,
      lastX: 0, lastY: 0, pxPts: [],
    };

    function drawBaseVector(ctx) {
      var isLight = document.documentElement.dataset.theme === 'light';
      ctx.fillStyle = isLight ? '#edf2f7' : '#e6ecf2';
      ctx.fillRect(-4000, -4000, 9000, 9000);
      var D = global.MAPDATA || { roads: [], buildings: [], areas: [], lines: [] };

      var poly = function (pts, close) {
        if (!pts.length) return;
        ctx.beginPath();
        ctx.moveTo(pts[0][0], pts[0][1]);
        for (var i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
        if (close) ctx.closePath();
      };

      for (var ai = 0; ai < D.areas.length; ai++) {
        var a = D.areas[ai];
        if (a.k === 'pitch') continue;
        ctx.fillStyle = (a.k === 'water' || a.k === 'reservoir') ? '#a7c9e6'
          : (a.k === 'park' || a.k === 'grass' || a.k === 'meadow' || a.k === 'forest') ? 'rgba(128,198,139,0.44)'
          : 'rgba(198,208,218,0.34)';
        poly(a.p, true);
        ctx.fill();
      }

      ctx.fillStyle = '#dde3ea';
      ctx.strokeStyle = '#cbd4de';
      ctx.lineWidth = 1.4;
      for (var bi = 0; bi < D.buildings.length; bi++) {
        poly(D.buildings[bi].p, true);
        ctx.fill();
        ctx.stroke();
      }

      ctx.lineCap = 'round';
      ctx.lineJoin = 'round';
      for (var pass = 0; pass < 2; pass++) {
        for (var ri = 0; ri < D.roads.length; ri++) {
          var r = D.roads[ri];
          if (r.p.length < 2) continue;
          ctx.lineWidth = pass === 0 ? r.w + 5 : r.w;
          ctx.strokeStyle = pass === 0 ? '#cfd7e0' : '#ffffff';
          poly(r.p, false);
          ctx.stroke();
        }
      }

      // 400m Track & Infield
      var t = { cx: 637, halfW: 232, top: 392, bot: 1212, sTop: 604, sBot: 1000 };
      var drawOval = function (off) {
        var rx = Math.max(8, t.halfW + off);
        var ryT = Math.max(8, t.sTop - t.top + off);
        var ryB = Math.max(8, t.bot - t.sBot + off);
        ctx.beginPath();
        ctx.moveTo(t.cx - rx, t.sBot);
        ctx.lineTo(t.cx - rx, t.sTop);
        ctx.ellipse(t.cx, t.sTop, rx, ryT, 0, Math.PI, Math.PI * 2, false);
        ctx.lineTo(t.cx + rx, t.sBot);
        ctx.ellipse(t.cx, t.sBot, rx, ryB, 0, 0, Math.PI, false);
        ctx.closePath();
      };

      ctx.strokeStyle = '#df9f96';
      ctx.lineWidth = 122;
      drawOval(0);
      ctx.stroke();
      ctx.strokeStyle = 'rgba(255,255,255,0.56)';
      ctx.lineWidth = 1.6;
      for (var l = 1; l <= 7; l++) {
        drawOval((l / 8 - 0.5) * 122);
        ctx.stroke();
      }

      ctx.fillStyle = '#73c686';
      ctx.fillRect(455, 520, 345, 585);
      ctx.strokeStyle = 'rgba(255,255,255,0.92)';
      ctx.lineWidth = 2;
      ctx.strokeRect(461, 526, 333, 573);
      ctx.beginPath();
      ctx.moveTo(461, 812.5);
      ctx.lineTo(794, 812.5);
      ctx.stroke();
      ctx.beginPath();
      ctx.arc(627.5, 812.5, 48, 0, Math.PI * 2);
      ctx.stroke();
    }

    function fit() {
      var wrap = cv.parentElement;
      var w = (wrap && wrap.clientWidth) || 700;
      var h = (wrap && wrap.clientHeight) || 560;
      var st = getState();
      if (!st.currentRes) return;
      var pts = (st.currentRes.points || []).map(function (p) { return YZStudio.geoToPx(p[0], p[1]); });
      var fPts = (st.currentRes.fence || []).map(function (p) { return YZStudio.geoToPx(p[0], p[1]); });
      var all = pts.concat(fPts);
      if (!all.length) return;
      var minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (var i = 0; i < all.length; i++) {
        if (all[i].x < minX) minX = all[i].x;
        if (all[i].y < minY) minY = all[i].y;
        if (all[i].x > maxX) maxX = all[i].x;
        if (all[i].y > maxY) maxY = all[i].y;
      }
      var pad = 44;
      var sc = Math.min((w - 2 * pad) / Math.max(120, maxX - minX), (h - 2 * pad) / Math.max(120, maxY - minY));
      view.scale = sc;
      view.ox = w * 0.5 - ((minX + maxX) * 0.5) * sc;
      view.oy = h * 0.5 - ((minY + maxY) * 0.5) * sc;
      draw();
    }

    function draw() {
      var wrap = cv.parentElement;
      var dpr = global.devicePixelRatio || 1;
      var w = (wrap && wrap.clientWidth) || 700;
      var h = (wrap && wrap.clientHeight) || 560;
      if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
        cv.width = Math.round(w * dpr);
        cv.height = Math.round(h * dpr);
      }
      var ctx = cv.getContext('2d');
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.fillStyle = cssVar('--canvas-bg', '#0a0f18');
      ctx.fillRect(0, 0, w, h);

      var st = getState();
      var res = st.currentRes;
      if (!res) return;

      ctx.save();
      ctx.translate(view.ox, view.oy);
      ctx.scale(view.scale, view.scale);
      drawBaseVector(ctx);

      var invS = 1 / Math.max(0.05, view.scale);
      var showFence = !!st.showFence;
      var showObs = !!st.showObs;

      if (showObs) {
        if (res.obstacles && res.obstacles.length) {
          ctx.fillStyle = 'rgba(239,68,68,0.22)';
          ctx.strokeStyle = 'rgba(239,68,68,0.75)';
          ctx.lineWidth = 1.6 * invS;
          for (var oi = 0; oi < res.obstacles.length; oi++) {
            var rp = res.obstacles[oi].map(function (p) { return YZStudio.geoToPx(p[0], p[1]); });
            ctx.beginPath();
            for (var rj = 0; rj < rp.length; rj++) {
              if (rj) ctx.lineTo(rp[rj].x, rp[rj].y);
              else ctx.moveTo(rp[rj].x, rp[rj].y);
            }
            ctx.closePath();
            ctx.fill();
            ctx.stroke();
          }
        } else {
          ctx.save();
          ctx.strokeStyle = 'rgba(239,68,68,0.55)';
          ctx.setLineDash([8 * invS, 6 * invS]);
          ctx.lineWidth = 2 * invS;
          var rc = 345 * 0.34;
          ctx.beginPath();
          ctx.arc(637, 604, rc, Math.PI, 0);
          ctx.lineTo(637 + rc, 1000);
          ctx.arc(637, 1000, rc, 0, Math.PI);
          ctx.closePath();
          ctx.stroke();
          ctx.restore();
        }
      }

      if (showFence && res.fence && res.fence.length >= 3) {
        ctx.save();
        ctx.strokeStyle = 'rgba(16,185,129,0.88)';
        ctx.setLineDash([10 * invS, 7 * invS]);
        ctx.lineWidth = 2.2 * invS;
        var fp = res.fence.map(function (p) { return YZStudio.geoToPx(p[0], p[1]); });
        ctx.beginPath();
        for (var fi = 0; fi < fp.length; fi++) {
          if (fi) ctx.lineTo(fp[fi].x, fp[fi].y);
          else ctx.moveTo(fp[fi].x, fp[fi].y);
        }
        ctx.closePath();
        ctx.stroke();
        ctx.restore();
      }

      var pxPts = (res.points || []).map(function (p, idx) {
        var gp = YZStudio.geoToPx(p[0], p[1]);
        return { x: gp.x, y: gp.y, raw: p, idx: idx };
      });
      view.pxPts = pxPts;

      if (pxPts.length >= 2) {
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        ctx.lineWidth = Math.min(13, 6.4 * invS);
        ctx.strokeStyle = 'rgba(255,255,255,0.72)';
        ctx.beginPath();
        for (var k = 0; k < pxPts.length; k++) {
          if (k) ctx.lineTo(pxPts[k].x, pxPts[k].y);
          else ctx.moveTo(pxPts[k].x, pxPts[k].y);
        }
        ctx.stroke();

        ctx.lineWidth = Math.min(9.5, 4.2 * invS);
        for (var s = 0; s < pxPts.length - 1; s++) {
          ctx.strokeStyle = YZStudio.paceColor(pxPts[s].raw[3]);
          ctx.beginPath();
          ctx.moveTo(pxPts[s].x, pxPts[s].y);
          ctx.lineTo(pxPts[s + 1].x, pxPts[s + 1].y);
          ctx.stroke();
        }
      }

      if (showFence && res.checkpoints) {
        var rad = (res.card_range_m || 20) * YZStudio.GEO_REF.scale;
        for (var ci = 0; ci < res.checkpoints.length; ci++) {
          var cp = res.checkpoints[ci];
          var cpPx = YZStudio.geoToPx(cp[0], cp[1]);
          ctx.save();
          ctx.strokeStyle = 'rgba(239,68,68,0.58)';
          ctx.setLineDash([5 * invS, 5 * invS]);
          ctx.lineWidth = 1.6 * invS;
          ctx.beginPath();
          ctx.arc(cpPx.x, cpPx.y, rad, 0, Math.PI * 2);
          ctx.stroke();
          ctx.setLineDash([]);
          ctx.fillStyle = '#ffffff';
          ctx.beginPath();
          ctx.arc(cpPx.x, cpPx.y, 9 * invS, 0, Math.PI * 2);
          ctx.fill();
          ctx.fillStyle = '#ef4444';
          ctx.beginPath();
          ctx.arc(cpPx.x, cpPx.y, 5.5 * invS, 0, Math.PI * 2);
          ctx.fill();
          ctx.restore();
        }
      }

      if (pxPts.length >= 2) {
        var badgePin = function (p, bg, lbl) {
          ctx.fillStyle = bg;
          ctx.beginPath();
          ctx.arc(p.x, p.y, 13 * invS, 0, Math.PI * 2);
          ctx.fill();
          ctx.strokeStyle = '#ffffff';
          ctx.lineWidth = 2.4 * invS;
          ctx.stroke();
          ctx.fillStyle = '#ffffff';
          ctx.font = '700 ' + (11 * invS) + 'px sans-serif';
          ctx.textAlign = 'center';
          ctx.textBaseline = 'middle';
          ctx.fillText(lbl, p.x, p.y);
        };
        badgePin(pxPts[pxPts.length - 1], '#ef4444', '终');
        badgePin(pxPts[0], '#10b981', '始');

        if (res.via_points && res.via_points.length) {
          for (var vi = 0; vi < res.via_points.length; vi++) {
            var vp = YZStudio.geoToPx(res.via_points[vi][0], res.via_points[vi][1]);
            badgePin(vp, '#3b82f6', '途' + (vi + 1));
          }
        }
        if (res.end_point && res.end_point.length >= 2) {
          var pe = YZStudio.geoToPx(res.end_point[0], res.end_point[1]);
          ctx.save();
          ctx.strokeStyle = '#ef4444';
          ctx.setLineDash([5 * invS, 4 * invS]);
          ctx.lineWidth = 2 * invS;
          ctx.beginPath();
          ctx.arc(pe.x, pe.y, 18 * invS, 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
        }
        if (view.dragStartPin) {
          ctx.save();
          ctx.strokeStyle = '#34d399';
          ctx.setLineDash([6 * invS, 4 * invS]);
          ctx.lineWidth = 2.2 * invS;
          ctx.beginPath();
          ctx.arc(view.dragPinWx, view.dragPinWy, 17 * invS, 0, Math.PI * 2);
          ctx.stroke();
          ctx.restore();
          badgePin({ x: view.dragPinWx, y: view.dragPinWy }, '#059669', '始');
        }
      }
      ctx.restore();
    }

    function eventToWorld(e) {
      var rect = cv.getBoundingClientRect();
      var sx = e.clientX - rect.left;
      var sy = e.clientY - rect.top;
      return { rect: rect, sx: sx, sy: sy, wx: (sx - view.ox) / view.scale, wy: (sy - view.oy) / view.scale };
    }

    cv.addEventListener('wheel', function (e) {
      e.preventDefault();
      var r = cv.getBoundingClientRect();
      var mx = e.clientX - r.left;
      var my = e.clientY - r.top;
      var fac = e.deltaY < 0 ? 1.15 : 1 / 1.15;
      view.ox = mx - (mx - view.ox) * fac;
      view.oy = my - (my - view.oy) * fac;
      view.scale *= fac;
      draw();
    }, { passive: false });

    cv.addEventListener('mousedown', function (e) {
      var st = getState();
      var w = eventToWorld(e);
      if (view.pxPts.length && Math.hypot(w.wx - view.pxPts[0].x, w.wy - view.pxPts[0].y) <= 18 / view.scale) {
        view.dragStartPin = true;
        view.dragPinWx = w.wx;
        view.dragPinWy = w.wy;
        draw();
        return;
      }
      if (!e.altKey && !e.shiftKey && st.viaPointsList && st.viaPointsList.length) {
        for (var vi = st.viaPointsList.length - 1; vi >= 0; vi--) {
          var pv = YZStudio.geoToPx(st.viaPointsList[vi][0], st.viaPointsList[vi][1]);
          if (Math.hypot(w.wx - pv.x, w.wy - pv.y) <= 14 / view.scale) {
            onRemoveVia(vi);
            return;
          }
        }
      }
      if (st.pickTargetMode || e.shiftKey || e.altKey) {
        var ll = YZStudio.pxToGeo(w.wx, w.wy);
        onPick(ll[0], ll[1], { altKey: e.altKey, shiftKey: e.shiftKey });
        return;
      }
      view.dragging = true;
      view.lastX = e.clientX;
      view.lastY = e.clientY;
    });

    global.addEventListener('mouseup', function () {
      if (view.dragStartPin) {
        view.dragStartPin = false;
        hoverTip.style.display = 'none';
        var ll = YZStudio.pxToGeo(view.dragPinWx, view.dragPinWy);
        onPick(ll[0], ll[1], { forceMode: 'start' });
        return;
      }
      view.dragging = false;
    });

    global.addEventListener('mousemove', function (e) {
      if (view.dragStartPin) {
        var wDrag = eventToWorld(e);
        view.dragPinWx = wDrag.wx;
        view.dragPinWy = wDrag.wy;
        var llDrag = YZStudio.pxToGeo(wDrag.wx, wDrag.wy);
        hoverTip.style.display = 'block';
        hoverTip.style.left = Math.min(wDrag.rect.width - 210, wDrag.sx + 14) + 'px';
        hoverTip.style.top = Math.max(8, wDrag.sy - 42) + 'px';
        hoverTip.innerHTML = '释放以更新起点<br>' + llDrag[0].toFixed(6) + ', ' + llDrag[1].toFixed(6);
        draw();
        return;
      }
      if (view.dragging) {
        view.ox += e.clientX - view.lastX;
        view.oy += e.clientY - view.lastY;
        view.lastX = e.clientX;
        view.lastY = e.clientY;
        draw();
        return;
      }
      if (e.target !== cv || !view.pxPts.length) {
        cv.classList.remove('pin-hover');
        hoverTip.style.display = 'none';
        return;
      }
      var w = eventToWorld(e);
      var nearStart = Math.hypot(w.wx - view.pxPts[0].x, w.wy - view.pxPts[0].y) <= 18 / view.scale;
      cv.classList.toggle('pin-hover', nearStart);
      var best = null;
      var bd = Math.pow(18 / view.scale, 2);
      for (var i = 0; i < view.pxPts.length; i++) {
        var pt = view.pxPts[i];
        var d2 = Math.pow(pt.x - w.wx, 2) + Math.pow(pt.y - w.wy, 2);
        if (d2 < bd) { bd = d2; best = pt; }
      }
      if (best) {
        var r = best.raw;
        hoverTip.style.display = 'block';
        hoverTip.style.left = Math.min(w.rect.width - 205, w.sx + 14) + 'px';
        hoverTip.style.top = Math.max(8, w.sy - 46) + 'px';
        hoverTip.innerHTML =
          (nearStart ? '按住可拖拽起点<br>' : '') +
          '#' + (best.idx + 1) + ' · t=' + U.escHtml(r[2]) + 's · ' + U.escHtml(U.fmtEpLocal(r[6]).slice(11)) +
          '<br>配速 ' + Number(r[3]).toFixed(2) + "' · 步频 " + U.escHtml(r[7] == null ? '--' : r[7]) +
          '<br>里程 ' + Number(r[4]).toFixed(2) + 'm (f32)';
      } else {
        hoverTip.style.display = 'none';
      }
    });

    return { fit: fit, draw: draw };
  }

  /* ---------- HiDPI Interactive Telemetry Chart ---------- */
  function createTelemetryChart(canvasEl, options) {
    var lo = options.lo;
    var hi = options.hi;
    var colorFn = options.colorFn;
    var formatVal = options.formatVal || function (v) { return Number(v).toFixed(1); };
    var readoutEl = options.readoutEl || null;
    var fillColor = options.fillColor || 'rgba(59,130,246,0.12)';
    var defaultLabel = options.defaultLabel || '';

    var values = [];
    var times = [];
    var refLine = null;
    var hoverIdx = -1;

    function padBounds() {
      return { left: 32, right: 8, top: 10, bottom: 16 };
    }

    function render() {
      var rect = canvasEl.getBoundingClientRect();
      var w = Math.max(120, Math.floor(rect.width) || 300);
      var h = Math.max(76, Math.floor(rect.height) || 96);
      var dpr = global.devicePixelRatio || 1;
      if (canvasEl.width !== Math.round(w * dpr) || canvasEl.height !== Math.round(h * dpr)) {
        canvasEl.width = Math.round(w * dpr);
        canvasEl.height = Math.round(h * dpr);
      }

      var ctx = canvasEl.getContext('2d');
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      var bg = cssVar('--surface-inset', '#0a0f18');
      var gridCol = cssVar('--border', 'rgba(148,163,184,0.16)');
      var txtCol = cssVar('--muted', '#7f90a7');
      var strongCol = cssVar('--text', '#eef2f7');

      ctx.fillStyle = bg;
      ctx.fillRect(0, 0, w, h);

      var pad = padBounds();
      var plotW = Math.max(10, w - pad.left - pad.right);
      var plotH = Math.max(10, h - pad.top - pad.bottom);
      var span = (hi - lo) || 1;
      var yOf = function (v) {
        var clamped = Math.max(lo, Math.min(hi, v));
        return pad.top + plotH - ((clamped - lo) / span) * plotH;
      };
      var xOf = function (idx) {
        return values.length > 1 ? pad.left + (idx / (values.length - 1)) * plotW : pad.left;
      };

      // Horizontal gridlines & axis labels
      ctx.font = '500 10px ui-monospace, Consolas, monospace';
      ctx.textAlign = 'right';
      ctx.textBaseline = 'middle';
      var ticks = [lo, (lo + hi) * 0.5, hi];
      for (var ti = 0; ti < ticks.length; ti++) {
        var ty = yOf(ticks[ti]);
        ctx.strokeStyle = gridCol;
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(pad.left, ty);
        ctx.lineTo(w - pad.right, ty);
        ctx.stroke();
        ctx.fillStyle = txtCol;
        ctx.fillText(ticks[ti] % 1 === 0 ? String(ticks[ti]) : ticks[ti].toFixed(1), pad.left - 5, ty);
      }

      if (refLine != null) {
        var ry = yOf(refLine);
        ctx.save();
        ctx.strokeStyle = 'rgba(148,163,184,0.48)';
        ctx.setLineDash([4, 3]);
        ctx.lineWidth = 1;
        ctx.beginPath();
        ctx.moveTo(pad.left, ry);
        ctx.lineTo(w - pad.right, ry);
        ctx.stroke();
        ctx.restore();
      }

      if (!values || values.length < 2) return;

      // Subtle translucent area fill
      ctx.beginPath();
      ctx.moveTo(xOf(0), pad.top + plotH);
      for (var a = 0; a < values.length; a++) ctx.lineTo(xOf(a), yOf(values[a]));
      ctx.lineTo(xOf(values.length - 1), pad.top + plotH);
      ctx.closePath();
      ctx.fillStyle = fillColor;
      ctx.fill();

      // Colored polyline segments
      ctx.lineWidth = 1.9;
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      for (var i = 0; i < values.length - 1; i++) {
        ctx.strokeStyle = colorFn(values[i]);
        ctx.beginPath();
        ctx.moveTo(xOf(i), yOf(values[i]));
        ctx.lineTo(xOf(i + 1), yOf(values[i + 1]));
        ctx.stroke();
      }

      // Hover crosshair + dot
      if (hoverIdx >= 0 && hoverIdx < values.length) {
        var hx = xOf(hoverIdx);
        var hy = yOf(values[hoverIdx]);
        ctx.save();
        ctx.strokeStyle = 'rgba(148,163,184,0.55)';
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(hx, pad.top);
        ctx.lineTo(hx, pad.top + plotH);
        ctx.stroke();
        ctx.restore();

        ctx.fillStyle = colorFn(values[hoverIdx]);
        ctx.beginPath();
        ctx.arc(hx, hy, 4, 0, Math.PI * 2);
        ctx.fill();
        ctx.strokeStyle = strongCol;
        ctx.lineWidth = 1.4;
        ctx.stroke();
      }
    }

    function updateReadout(idx) {
      if (!readoutEl) return;
      if (idx < 0 || idx >= values.length) {
        readoutEl.textContent = defaultLabel;
        return;
      }
      var t = times[idx] != null ? ('t=' + times[idx] + 's · ') : '';
      readoutEl.textContent = '#' + (idx + 1) + ' · ' + t + formatVal(values[idx]);
    }

    canvasEl.addEventListener('mousemove', function (e) {
      if (!values.length) return;
      var rect = canvasEl.getBoundingClientRect();
      var pad = padBounds();
      var plotW = Math.max(10, rect.width - pad.left - pad.right);
      var ratio = Math.max(0, Math.min(1, (e.clientX - rect.left - pad.left) / plotW));
      hoverIdx = Math.round(ratio * (values.length - 1));
      updateReadout(hoverIdx);
      render();
    });

    canvasEl.addEventListener('mouseleave', function () {
      hoverIdx = -1;
      updateReadout(-1);
      render();
    });

    if (typeof ResizeObserver !== 'undefined') {
      var ro = new ResizeObserver(function () { render(); });
      ro.observe(canvasEl);
    }

    return {
      setData: function (nextValues, nextTimes, nextRefLine) {
        values = nextValues || [];
        times = nextTimes || [];
        refLine = nextRefLine == null ? null : nextRefLine;
        if (hoverIdx >= values.length) hoverIdx = -1;
        updateReadout(hoverIdx);
        render();
      },
      render: render,
    };
  }

  YZStudio.createVectorMapController = createVectorMapController;
  YZStudio.createTelemetryChart = createTelemetryChart;
})(window);
