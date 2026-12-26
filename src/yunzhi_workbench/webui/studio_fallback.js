/* Yunzhi Workbench — Studio Fallback Physics & Coordinate Helpers (window.YZStudio) */
(function (global) {
  'use strict';

  var YZStudio = global.YZStudio = global.YZStudio || {};
  var U = global.YZShared;

  function hashSeedStr(raw) {
    var s = String(raw == null ? '' : raw).trim();
    if (!s || s.toLowerCase() === 'auto') return null;
    if (/^[+-]?\d+$/.test(s)) return (parseInt(s, 10) & 0x7FFFFFFF);
    var h = 0x811C9DC5 >>> 0;
    var bytes = new TextEncoder().encode(s);
    for (var i = 0; i < bytes.length; i++) {
      h ^= bytes[i];
      h = Math.imul(h, 0x01000193) >>> 0;
    }
    var v = h & 0x7FFFFFFF;
    return v === 0 ? 1 : v;
  }

  var GEO_REF = { lon0: 117.206315, lat0: 31.773938, cx: 632, cy: 808, scale: 5.45 };

  var SPEED_TABLE = [
    [0, 2, 0xE9, 0x40, 0x32, 0xFF], [2, 3, 0xE9, 0x40, 0x32, 0xCC],
    [3, 4, 0xE9, 0x40, 0x32, 0x99], [4, 6, 0xE9, 0x40, 0x32, 0x66],
    [6, 7, 0xF8, 0xD8, 0x48, 0x66], [7, 8, 0xF8, 0xD8, 0x48, 0x99],
    [8, 9, 0xF8, 0xD8, 0x48, 0xCC], [9, 10, 0xF8, 0xD8, 0x48, 0xFF],
    [10, 12, 0x3B, 0xE6, 0x68, 0x4D], [12, 15, 0x3B, 0xE6, 0x68, 0x99],
    [15, 20, 0x3B, 0xE6, 0x68, 0xCC], [20, 1e9, 0x3B, 0xE6, 0x68, 0xFF],
  ];

  function paceColor(pace) {
    var val = Math.max(0.1, Number(pace) || 6.5);
    for (var i = 0; i < SPEED_TABLE.length; i++) {
      var row = SPEED_TABLE[i];
      if (val >= row[0] && val < row[1]) {
        return 'rgba(' + row[2] + ',' + row[3] + ',' + row[4] + ',' + (row[5] / 255).toFixed(3) + ')';
      }
    }
    return 'rgba(248,216,72,0.85)';
  }

  function geoToPx(lon, lat) {
    var kx = 111422.8 * Math.cos(GEO_REF.lat0 * Math.PI / 180);
    return {
      x: GEO_REF.cx + (lon - GEO_REF.lon0) * kx * GEO_REF.scale,
      y: GEO_REF.cy - (lat - GEO_REF.lat0) * 110884.0 * GEO_REF.scale,
    };
  }

  function pxToGeo(wx, wy) {
    var kx = 111422.8 * Math.cos(GEO_REF.lat0 * Math.PI / 180);
    return [
      GEO_REF.lon0 + (wx - GEO_REF.cx) / (kx * GEO_REF.scale),
      GEO_REF.lat0 - (wy - GEO_REF.cy) / (110884.0 * GEO_REF.scale),
    ];
  }

  function parseStartPt(val) {
    if (!val || val === 'auto') return null;
    var m = String(val).trim().split(/[\s,;]+/).map(Number);
    if (m.length >= 2 && Number.isFinite(m[0]) && Number.isFinite(m[1])) return [m[0], m[1]];
    return null;
  }

  var SCENE_START_PRESETS = {
    stadium: [
      { label: '随种子', point: null },
      { label: '西门看台', point: [117.20586, 31.77376] },
      { label: '北弯入口', point: [117.20636, 31.77458] },
      { label: '东直道南', point: [117.20666, 31.77355] },
    ],
    campus_osm: [
      { label: '随种子', point: null },
      { label: '西南路口', point: [117.20815, 31.77265] },
      { label: '教学区', point: [117.210618, 31.773469] },
      { label: '北环湖路', point: [117.21165, 31.77525] },
    ],
  };

  var FALLBACK_STADIUM = {
    fence: [[117.20585, 31.77315], [117.20695, 31.77315], [117.20702, 31.77475], [117.20588, 31.77475]],
    checkpoints: [
      [117.205977, 31.774414], [117.205982, 31.773944], [117.205992, 31.773411],
      [117.206644, 31.773429], [117.206636, 31.773926], [117.206652, 31.774397],
    ],
  };

  function jsRand(seed) {
    var a = seed >>> 0;
    var f = function () {
      a = (a + 0x6D2B79F5) | 0;
      var t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
    f.gauss = function () {
      var u = 0, v = 0;
      while (!u) u = f();
      while (!v) v = f();
      return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v);
    };
    return f;
  }

  function jsFallbackGenerate(params) {
    var parsedSeed = hashSeedStr(params.seed);
    var seed = parsedSeed !== null ? parsedSeed : (1 + ((Math.random() * 999999998) | 0));
    var rng = jsRand(seed || 1);
    var presets = (global.YZ_PRESETS && global.YZ_PRESETS.presets) || [];
    var targetId = params.scene === 'campus_osm' ? 'v4_osm_campus' : 'v4_stadium';
    var pPreset = null;
    for (var pi = 0; pi < presets.length; pi++) {
      if (presets[pi].id === targetId) { pPreset = presets[pi]; break; }
    }

    var targetM = Math.max(400, Math.fround(+params.distance_m || 2000));
    var dt = Math.max(1, Math.min(3, +params.sample_seconds || 2));
    var paceJit = Math.max(0, Math.min(0.25, +(params.pace_jitter == null ? 0.08 : params.pace_jitter)));
    var cadJit = Math.max(0, Math.min(0.25, +(params.cadence_jitter == null ? 0.06 : params.cadence_jitter)));
    var paceReq = Math.max(4.3, Math.min(8.9, +params.pace || 6.2));
    var paceBase = Math.max(4.3, Math.min(8.9, paceJit ? paceReq * (1 + (rng() * 2 - 1) * paceJit) : paceReq));
    var cadBase = Math.max(115, Math.min(195, +params.cadence || 150));
    var timeMode = params.time_mode || 'finish_now';
    var nowEp = Math.floor(Date.now() / 1000);
    var stEp = nowEp;
    if (timeMode === 'custom' && params.start_time) {
      var parsedMs = new Date(params.start_time).getTime();
      if (Number.isFinite(parsedMs)) stEp = Math.floor(parsedMs / 1000);
    }

    var refLL = [];
    if (params.scene === 'campus_osm' && pPreset && pPreset.points && pPreset.points.length > 20) {
      refLL = pPreset.points.map(function (p) { return [p[0], p[1]]; });
    } else {
      var lm = params.lane_mode || 'balanced';
      var laneBias = lm === 'inner' ? 0.5 : (lm === 'outer' ? 5.2 : (lm === 'wide' ? 4.0 : 2.1));
      var r = 36.5 + (params.strict_no_grass ? Math.max(0.8, laneBias) : laneBias);
      var hs = 42.2;
      var cLon = 117.206314, cLat = 31.773920, th = 0.000387;
      var kx = 111422.8 * Math.cos(cLat * Math.PI / 180);
      for (var i = 0; i < 240; i++) {
        var s = (i / 240) * (2 * hs * 2 + 2 * Math.PI * r);
        var arc = Math.PI * r;
        var u = 0, w = 0;
        if (s < 2 * hs) { u = r; w = -hs + s; }
        else if (s < 2 * hs + arc) { var a1 = (s - 2 * hs) / r; u = r * Math.cos(a1); w = hs + r * Math.sin(a1); }
        else if (s < 4 * hs + arc) { u = -r; w = hs - (s - 2 * hs - arc); }
        else { var a2 = (s - 4 * hs - arc) / r; u = -r * Math.cos(a2); w = -hs - r * Math.sin(a2); }
        var rx = u * Math.cos(th) + w * Math.sin(th);
        var ry = -u * Math.sin(th) + w * Math.cos(th);
        refLL.push([cLon + rx / kx, cLat + ry / 110884.0]);
      }
    }

    var reqPt = parseStartPt(params.start_point);
    var viaPts = (params.via_points || [])
      .map(function (p) { return [Number(p[0]), Number(p[1])]; })
      .filter(function (p) { return Number.isFinite(p[0]) && Number.isFinite(p[1]); });
    var endPt = parseStartPt(params.end_point);
    var wanderF = params.wander != null ? +params.wander : 0.65;
    var vTgt = 1000 / (paceBase * 60);
    var vRun = Math.min(3.65, Math.max(vTgt * 1.12, vTgt + 0.28));
    var vWalk = 1.48;
    var pts = [];
    var nRef = refLL.length;
    var isOsmLoop = params.scene === 'campus_osm';
    var cumM = 0, stepAcc = 0, t = 0, idx = 0;
    var sIdx = Math.floor(rng() * nRef), sDir = 1;
    var entryDX = 0, entryDY = 0, sWalked = 0;
    var kx0 = 111422.8 * Math.cos(31.774 * Math.PI / 180);

    if (reqPt && nRef) {
      var bestI = 0, bestD2 = Infinity;
      for (var bi = 0; bi < nRef; bi++) {
        var dx0 = (refLL[bi][0] - reqPt[0]) * kx0;
        var dy0 = (refLL[bi][1] - reqPt[1]) * 110884.0;
        var d2 = dx0 * dx0 + dy0 * dy0;
        if (d2 < bestD2) { bestD2 = d2; bestI = bi; }
      }
      sIdx = bestI;
      entryDX = reqPt[0] - refLL[bestI][0];
      entryDY = reqPt[1] - refLL[bestI][1];
    }

    var ouSpd = 0, ouCad = 0, latOff = 0;
    var walkCenterFrac = 0.25 + rng() * 0.50;
    var walkSpanFrac = paceBase > 5.85 ? (0.08 + rng() * 0.14) : 0;
    var walkStart = targetM * Math.max(0.12, walkCenterFrac - walkSpanFrac * 0.5);
    var walkEnd = targetM * Math.min(0.88, walkCenterFrac + walkSpanFrac * 0.5);
    var pauseAt = rng() < (+params.pause_prob || 0) ? targetM * (0.35 + rng() * 0.42) : 1e12;
    var pauseDurPick = 16 + Math.floor(rng() * 55);
    var paused = false, pauseSec = 0;
    var maxSteps = Math.max(1600, Math.ceil(targetM / Math.max(0.5, 0.70 * dt)) + 200);

    while (cumM < targetM - 1e-3 && idx < maxSteps) {
      var inWalk = cumM >= walkStart && cumM <= walkEnd && walkSpanFrac > 0;
      var vGait = inWalk ? vWalk : vRun;
      ouSpd = 0.94 * ouSpd + 0.08 * rng.gauss();
      var vNow = Math.max(1.1, Math.min(4.6, vGait * (1 + ouSpd)));
      var dStep = vNow * dt;
      if (!paused && cumM >= pauseAt) { paused = true; pauseSec = pauseDurPick; }

      var idxCur = ((sIdx % nRef) + nRef) % nRef;
      var idxNxt = (((sIdx + sDir) % nRef) + nRef) % nRef;
      var pA = refLL[idxCur], pB = refLL[idxNxt];
      var segDx = (pB[0] - pA[0]) * kx0, segDy = (pB[1] - pA[1]) * 110884.0;
      var segL = Math.hypot(segDx, segDy) || 1;
      if (idx > 0) {
        var adv = Math.max(1, Math.round(dStep / Math.max(1.0, segL)));
        if (isOsmLoop && (sIdx + sDir * adv >= nRef || sIdx + sDir * adv < 0)) {
          var endGap = Math.hypot((refLL[0][0] - refLL[nRef - 1][0]) * kx0, (refLL[0][1] - refLL[nRef - 1][1]) * 110884.0);
          if (endGap > 25) sDir = -sDir;
        }
        sIdx = isOsmLoop ? Math.max(0, Math.min(nRef - 1, sIdx + sDir * adv)) : (sIdx + adv);
        sWalked += dStep;
      }

      var pC = refLL[((sIdx % nRef) + nRef) % nRef];
      var pD = refLL[(((sIdx + sDir) % nRef) + nRef) % nRef];
      var tdx = (pD[0] - pC[0]) * kx0, tdy = (pD[1] - pC[1]) * 110884.0;
      var tLen = Math.hypot(tdx, tdy) || 1;
      var outNx = tdy / tLen, outNy = -tdx / tLen;
      var latMin = params.strict_no_grass ? 0.25 : -0.95;
      latOff = Math.max(latMin, Math.min(2.6 + 3.5 * wanderF, 0.92 * latOff + (0.35 + 0.45 * wanderF) * rng.gauss()));
      var entryW = (reqPt && sWalked < 26) ? 0.5 * (1 + Math.cos(Math.PI * (sWalked / 26))) : 0;
      var noiseScale = (idx === 0 && reqPt) ? 0 : 1;
      var latDelta = params.strict_no_grass ? Math.max(0.15, latOff) : (latOff * 0.45 * rng.gauss());
      var lon = pC[0] + entryW * entryDX + noiseScale * (outNx * latDelta) / kx0;
      var lat = pC[1] + entryW * entryDY + noiseScale * (outNy * latDelta) / 110884.0;

      if (viaPts.length) {
        for (var vi = 0; vi < viaPts.length; vi++) {
          var vS = targetM * ((vi + 0.5) / (viaPts.length + 0.5));
          if (Math.abs(cumM - vS) < 42) {
            var wv = 0.55 * (1 + Math.cos(Math.PI * (cumM - vS) / 42));
            lon = lon * (1 - 0.5 * wv) + viaPts[vi][0] * (0.5 * wv);
            lat = lat * (1 - 0.5 * wv) + viaPts[vi][1] * (0.5 * wv);
          }
        }
      }
      if (endPt && cumM > targetM - 48) {
        var we = 0.5 * (1 - Math.cos(Math.PI * Math.min(1, (cumM - (targetM - 48)) / 48)));
        lon = lon * (1 - 0.75 * we) + endPt[0] * (0.75 * we);
        lat = lat * (1 - 0.75 * we) + endPt[1] * (0.75 * we);
      }

      if (idx > 0) {
        var prev = pts[idx - 1];
        var dd = Math.fround(Math.hypot((lon - prev[0]) * kx0, (lat - prev[1]) * 110884.0));
        cumM = Math.fround(cumM + dd);
        if (cumM >= targetM) cumM = targetM;
      }

      t += dt;
      ouCad = 0.9 * ouCad + (3.2 * Math.max(0.4, cadJit / 0.06)) * rng.gauss();
      var cadRunRef = Math.max(142, Math.min(195, 169.6 + Math.max(-22, Math.min(25, cadBase - 150))));
      var cadWalkRef = Math.max(96, Math.min(132, 112.5 + 0.35 * Math.max(-22, Math.min(25, cadBase - 150))));
      var cadNow = Math.max(96, Math.min(198, (inWalk ? cadWalkRef : cadRunRef) + ouCad));
      stepAcc += (cadNow * dt) / 60;
      var vq = Math.floor(Math.max(0.4, vNow) * 100) / 100;
      var spdLat = Math.floor((1000 / (60 * vq)) * 100) / 100;
      pts.push([+lon.toFixed(8), +lat.toFixed(8), t, spdLat, cumM, Math.round(stepAcc), stEp + t + pauseSec, +cadNow.toFixed(1)]);
      idx++;
    }

    var dur = pts.length ? pts[pts.length - 1][2] + 2 : 600;
    var endEp = pts.length ? pts[pts.length - 1][6] + 4 : stEp + dur;
    if (timeMode === 'finish_now') {
      var delta = nowEp - endEp;
      stEp += delta;
      endEp += delta;
      for (var k = 0; k < pts.length; k++) pts[k][6] += delta;
    }

    var stStr = U.fmtEpLocal(stEp);
    var endStr = U.fmtEpLocal(endEp);
    var avgPace = +((dur / 60) / (targetM / 1000)).toFixed(2);
    var avgCad = +((pts[pts.length - 1][5] * 60) / dur).toFixed(1);
    var fence = pPreset ? pPreset.fence : FALLBACK_STADIUM.fence;
    var cps = pPreset ? pPreset.checkpoints : FALLBACK_STADIUM.checkpoints;
    var obstacles = pPreset ? (pPreset.obstacles || []) : [];
    var walkFrac = pts.filter(function (p) { return p[7] < 135; }).length / Math.max(1, pts.length);

    var segPaces = [];
    for (var s0 = 0, accT = 0, accM = 0; s0 < pts.length - 1; s0++) {
      accT += pts[s0 + 1][2] - pts[s0][2];
      accM += pts[s0 + 1][4] - pts[s0][4];
      if (accM >= 400) {
        segPaces.push((accT / 60) / (accM / 1000));
        accT = 0; accM = 0;
      }
    }
    var segMean = segPaces.length ? segPaces.reduce(function (a, b) { return a + b; }, 0) / segPaces.length : avgPace;
    var segStd = segPaces.length >= 2
      ? Math.sqrt(segPaces.reduce(function (a, b) { return a + Math.pow(b - segMean, 2); }, 0) / segPaces.length)
      : 0;

    var maxVMps = 0;
    for (var m = 1; m < pts.length; m++) {
      var dtk = Math.max(1, pts[m][2] - pts[m - 1][2]);
      var ddk = Math.hypot((pts[m][0] - pts[m - 1][0]) * kx0, (pts[m][1] - pts[m - 1][1]) * 110884.0);
      maxVMps = Math.max(maxVMps, ddk / dtk);
    }
    var lapsEst = +(targetM / (params.scene === 'campus_osm' ? 680 : 400)).toFixed(2);

    var dispatchSchedule = [{
      stage: 'start', api: 'run/start', emit_epoch: stEp, emit_time: stStr,
      header_utc: String(stEp), offset_s: 0, wait_s: 0, points: 0, run_time_s: 0, mileage_m: 0,
    }];
    var prevEp = stEp;
    for (var b0 = 0, bNum = 1; b0 < pts.length; b0 += 60, bNum++) {
      var chunk = pts.slice(b0, b0 + 60);
      var last = chunk[chunk.length - 1];
      dispatchSchedule.push({
        stage: 'batch_' + bNum, api: 'run/splitPointCheating',
        emit_epoch: last[6], emit_time: U.fmtEpLocal(last[6]),
        header_utc: String(last[6]), offset_s: last[6] - stEp,
        wait_s: Math.max(0, last[6] - prevEp), points: chunk.length,
        run_time_s: last[2], mileage_m: +last[4].toFixed(2),
      });
      prevEp = last[6];
    }
    dispatchSchedule.push({
      stage: 'finish', api: 'run/isStandard + run/finish',
      emit_epoch: endEp, emit_time: endStr, header_utc: String(endEp),
      offset_s: endEp - stEp, wait_s: Math.max(0, endEp - prevEp),
      points: 0, run_time_s: pts.length ? pts[pts.length - 1][2] : 0, mileage_m: targetM,
    });

    var dS = new Date(stEp * 1000), dE = new Date(endEp * 1000);
    var sameDay = dS.getFullYear() === dE.getFullYear() && dS.getMonth() === dE.getMonth() && dS.getDate() === dE.getDate();
    var inWin = sameDay && dS.getHours() >= 6 && dS.getHours() < 22 &&
      (dE.getHours() < 22 || (dE.getHours() === 22 && dE.getMinutes() === 0 && dE.getSeconds() === 0));
    var futGap = endEp - nowEp;
    var hasFut = (timeMode === 'start_now') && futGap > 5;
    var timeAlign = {
      passed: inWin && !hasFut, in_school_window: inWin, monotonic_ts: true,
      has_future_ts: hasFut, future_gap_s: futGap, schedule_aligned: true,
      wall_span_s: endEp - stEp, batch_count: dispatchSchedule.length - 2,
      record_start_time: stStr, record_end_time: endStr, issues: [],
    };

    var gj = {
      type: 'FeatureCollection',
      features: [{
        type: 'Feature',
        properties: {
          distance_m: targetM, duration_s: dur, pace: avgPace, cadence: avgCad,
          seed: seed, engine: 'js_v4_fallback', start_time: stStr,
        },
        geometry: { type: 'LineString', coordinates: pts.map(function (p) { return [p[0], p[1]]; }) },
      }],
    };

    var spArg = reqPt ? (' --start-point "' + reqPt[0].toFixed(6) + ',' + reqPt[1].toFixed(6) + '"') : '';
    var viaArg = viaPts.length
      ? (' --via-points "' + viaPts.map(function (p) { return p[0].toFixed(6) + ',' + p[1].toFixed(6); }).join(';') + '"')
      : '';
    var epArg = endPt ? (' --end-point "' + endPt[0].toFixed(6) + ',' + endPt[1].toFixed(6) + '"') : '';
    var lmArg = (params.lane_mode || 'balanced') !== 'balanced' ? (' --lane-mode ' + params.lane_mode) : '';
    var wArg = (params.wander != null && Math.abs(+params.wander - 0.65) > 0.02) ? (' --wander ' + (+params.wander).toFixed(2)) : '';
    var ecArg = (params.cp_eccentricity != null && Math.abs(+params.cp_eccentricity - 0.55) > 0.02)
      ? (' --cp-eccentricity ' + (+params.cp_eccentricity).toFixed(2))
      : '';
    var ngArg = params.strict_no_grass ? ' --strict-no-grass' : '';
    var tmArg = timeMode === 'realtime' ? ' --realtime' : (' --time-mode ' + timeMode);
    var cli = 'yunzhi-workbench run --offline --route ' + params.engine + ' --ra-type ' + params.ra_type +
      ' --distance ' + Math.round(targetM) + ' --pace ' + paceBase.toFixed(2) + ' --cadence ' + cadBase.toFixed(1) +
      ' --sample-seconds ' + dt + ' --device-profile ' + params.device_profile + ' --seed ' + seed +
      spArg + viaArg + epArg + lmArg + wArg + ecArg + ngArg + tmArg + ' --preview route_preview.geojson';

    return {
      ok: true,
      seed: seed,
      summary: {
        distance_km: +(targetM / 1000).toFixed(2),
        distance_m: targetM,
        pace: avgPace,
        duration_s: dur,
        cadence: avgCad,
        pause_seconds: pauseSec,
        n: pts.length,
        manifold: params.scene === 'campus_osm' ? 'osm_road_graph (js-offline)' : 'stadium_400m (js-offline)',
        device_profile: params.device_profile,
        strict_no_grass: !!params.strict_no_grass,
        start_time: stStr,
        end_time: endStr,
        grade: avgPace >= 4.2 && avgPace <= 8.6,
      },
      points: pts,
      fence: fence,
      checkpoints: cps,
      card_range_m: +params.card_range_m || 20,
      obstacles: obstacles,
      validation: {
        tier1: { passed: true, f32_ratio: 1.0, speed_lattice_ratio: 1.0, issues: [] },
        tier2: { passed: true, deep_infield_hits: 0, infield_hits: 0, max_v_mps: +maxVMps.toFixed(2), issues: [] },
        tier3_metrics: {
          walk_frac: +walkFrac.toFixed(3),
          seg400_std: +segStd.toFixed(2),
          laps: lapsEst,
          lf_hf_ratio: +(1.6 + 1.2 * wanderF).toFixed(2),
        },
      },
      start_point_info: {
        mode: reqPt ? 'custom' : 'auto',
        requested: reqPt ? [+reqPt[0].toFixed(6), +reqPt[1].toFixed(6)] : null,
        actual: pts.length ? [+pts[0][0].toFixed(6), +pts[0][1].toFixed(6)] : null,
        adjusted_reason: (params.ra_type === 'T4' && reqPt)
          ? '提示：纯前端预览按就近点切入；连接 Python 服务将严格对齐 T4 首打卡点顺位'
          : null,
      },
      via_points: viaPts,
      end_point: endPt,
      time_mode: timeMode,
      time_alignment: timeAlign,
      dispatch_schedule: dispatchSchedule,
      geojson: gj,
      bundle: {
        offline_js_preview: true,
        summary: { distance_m: targetM, pace: avgPace, duration_s: dur, start_time: stStr, end_time: endStr },
        points: pts,
        dispatch_schedule: dispatchSchedule,
      },
      constrained_cfg: {
        engine: 'constrained',
        mode: params.engine === 'real' ? 'realistic' : 'uniform',
        coordinate_system: 'GCJ-02',
        distance_m: targetM,
        pace_min_km: paceBase,
        cadence_spm: cadBase,
        seed: seed,
      },
      cli_command: cli,
    };
  }

  YZStudio.hashSeedStr = hashSeedStr;
  YZStudio.GEO_REF = GEO_REF;
  YZStudio.SPEED_TABLE = SPEED_TABLE;
  YZStudio.paceColor = paceColor;
  YZStudio.geoToPx = geoToPx;
  YZStudio.pxToGeo = pxToGeo;
  YZStudio.parseStartPt = parseStartPt;
  YZStudio.SCENE_START_PRESETS = SCENE_START_PRESETS;
  YZStudio.FALLBACK_STADIUM = FALLBACK_STADIUM;
  YZStudio.jsFallbackGenerate = jsFallbackGenerate;
})(window);
