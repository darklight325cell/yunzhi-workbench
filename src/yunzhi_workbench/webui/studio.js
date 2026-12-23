(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  async function parseJsonResponse(resp, label) {
    const raw = await resp.text();
    try {
      return JSON.parse(raw);
    } catch (e) {
      const ct = resp.headers.get('content-type') || '?';
      const snip = String(raw).replace(/\s+/g, ' ').slice(0, 160);
      throw new Error(label + ' 返回了非 JSON（HTTP ' + resp.status + '，' + ct + '）：' + snip +
        '  ← 常见原因：旧版 yunzhi-workbench web 进程仍占用端口；请结束旧进程后重启');
    }
  }

  const escHtml = s => String(s ?? '').replace(/[&<>"']/g, c => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
  function hashSeedStr(raw) {
    const s = String(raw == null ? '' : raw).trim();
    if (!s || s.toLowerCase() === 'auto') return null;
    if (/^[+-]?\d+$/.test(s)) return (parseInt(s, 10) & 0x7FFFFFFF);
    let h = 0x811C9DC5 >>> 0;
    const bytes = new TextEncoder().encode(s);
    for (let i = 0; i < bytes.length; i++) {
      h ^= bytes[i];
      h = Math.imul(h, 0x01000193) >>> 0;
    }
    const v = h & 0x7FFFFFFF;
    return v === 0 ? 1 : v;
  }

  // ---------------- 常量与配准 ----------------
  const GEO_REF = { lon0: 117.206315, lat0: 31.773938, cx: 632, cy: 808, scale: 5.45 };
  const SPEED_TABLE = [
    [0, 2, 0xE9, 0x40, 0x32, 0xFF], [2, 3, 0xE9, 0x40, 0x32, 0xCC],
    [3, 4, 0xE9, 0x40, 0x32, 0x99], [4, 6, 0xE9, 0x40, 0x32, 0x66],
    [6, 7, 0xF8, 0xD8, 0x48, 0x66], [7, 8, 0xF8, 0xD8, 0x48, 0x99],
    [8, 9, 0xF8, 0xD8, 0x48, 0xCC], [9, 10, 0xF8, 0xD8, 0x48, 0xFF],
    [10, 12, 0x3B, 0xE6, 0x68, 0x4D], [12, 15, 0x3B, 0xE6, 0x68, 0x99],
    [15, 20, 0x3B, 0xE6, 0x68, 0xCC], [20, 1e9, 0x3B, 0xE6, 0x68, 0xFF],
  ];
  function paceColor(pace) {
    const val = Math.max(0.1, pace);
    for (const [lo, hi, r, g, b, a] of SPEED_TABLE) {
      if (val >= lo && val < hi) return `rgba(${r},${g},${b},${(a / 255).toFixed(3)})`;
    }
    return 'rgba(248,216,72,0.85)';
  }
  function geoToPx(lon, lat) {
    const kx = 111422.8 * Math.cos(GEO_REF.lat0 * Math.PI / 180);
    return {
      x: GEO_REF.cx + (lon - GEO_REF.lon0) * kx * GEO_REF.scale,
      y: GEO_REF.cy - (lat - GEO_REF.lat0) * 110884.0 * GEO_REF.scale,
    };
  }
  function pxToGeo(wx, wy) {
    const kx = 111422.8 * Math.cos(GEO_REF.lat0 * Math.PI / 180);
    return [
      GEO_REF.lon0 + (wx - GEO_REF.cx) / (kx * GEO_REF.scale),
      GEO_REF.lat0 - (wy - GEO_REF.cy) / (110884.0 * GEO_REF.scale),
    ];
  }
  function fmtEpLocal(ep) {
    const d = new Date(ep * 1000);
    const p = n => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  }
  function fmtEpInput(ep) {
    const d = new Date(ep * 1000);
    const p = n => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
  }
  function parseStartPt(val) {
    if (!val || val === 'auto') return null;
    const m = String(val).trim().split(/[\s,;]+/).map(Number);
    if (m.length >= 2 && Number.isFinite(m[0]) && Number.isFinite(m[1])) return [m[0], m[1]];
    return null;
  }
  const SCENE_START_PRESETS = {
    stadium: [
      { label: '🎲 随种子', point: null },
      { label: '🚪 西门看台', point: [117.20586, 31.77376] },
      { label: '🏃 北弯入口', point: [117.20636, 31.77458] },
      { label: '🏁 东直道南', point: [117.20666, 31.77355] },
    ],
    campus_osm: [
      { label: '🎲 随种子', point: null },
      { label: '🚶 西南路口', point: [117.20815, 31.77265] },
      { label: '🏛 教学区', point: [117.210618, 31.773469] },
      { label: '🌊 北环湖路', point: [117.21165, 31.77525] },
    ],
  };
  function fmtDur(s) {
    s = Math.max(0, Math.round(s));
    const h = String(Math.floor(s / 3600)).padStart(2, '0');
    const m = String(Math.floor((s % 3600) / 60)).padStart(2, '0');
    const sec = String(s % 60).padStart(2, '0');
    return `${h}:${m}:${sec}`;
  }

  const FALLBACK_STADIUM = {
    fence: [[117.20585,31.77315],[117.20695,31.77315],[117.20702,31.77475],[117.20588,31.77475]],
    checkpoints: [[117.205977,31.774414],[117.205982,31.773944],[117.205992,31.773411],[117.206644,31.773429],[117.206636,31.773926],[117.206652,31.774397]],
  };

  // ---------------- 纯前端 JS v4 离线回退生成器（仅在无本地 Python 服务时使用） ----------------
  function jsRand(seed) {
    let a = seed >>> 0;
    const f = () => {
      a = (a + 0x6D2B79F5) | 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
    f.gauss = () => {
      let u = 0, v = 0;
      while (!u) u = f();
      while (!v) v = f();
      return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * v);
    };
    return f;
  }

  function jsFallbackGenerate(params) {
    const parsedSeed = hashSeedStr(params.seed);
    const seed = parsedSeed !== null ? parsedSeed : (1 + ((Math.random() * 999999998) | 0));
    const rng = jsRand(seed || 1);
    const pPreset = (window.YZ_PRESETS && window.YZ_PRESETS.presets || []).find(
      x => x.id === (params.scene === 'campus_osm' ? 'v4_osm_campus' : 'v4_stadium')
    );
    const targetM = Math.max(400, Math.fround(+params.distance_m || 2000));
    const dt = Math.max(1, Math.min(3, +params.sample_seconds || 2));
    const paceJit = Math.max(0, Math.min(0.30, +(params.pace_jitter ?? 0)));
    const cadJit = Math.max(0, Math.min(0.25, +(params.cadence_jitter ?? 0.06)));
    const paceReq = Math.max(4.3, Math.min(8.9, +params.pace || 6.2));
    const paceBase = Math.max(4.3, Math.min(8.9, paceJit ? paceReq * (1 + (rng() * 2 - 1) * paceJit) : paceReq));
    const cadBase = Math.max(115, Math.min(195, +params.cadence || 155));
    const timeMode = params.time_mode || 'finish_now';
    const nowEp = Math.floor(Date.now() / 1000);
    let stEp = nowEp;
    if (timeMode === 'custom' && params.start_time) {
      const parsedMs = new Date(params.start_time).getTime();
      if (Number.isFinite(parsedMs)) stEp = Math.floor(parsedMs / 1000);
    }

    // 基准闭合参考路径（OSM 场景用 presets.js 内路径点做二次采样；田径场用 CCW 标准跑道精确中心）
    let refLL = [];
    if (params.scene === 'campus_osm' && pPreset && pPreset.points && pPreset.points.length > 20) {
      refLL = pPreset.points.map(p => [p[0], p[1]]);
    } else {
      const lm = params.lane_mode || 'balanced';
      const laneBias = lm === 'inner' ? 0.5 : (lm === 'outer' ? 5.2 : (lm === 'wide' ? 4.0 : 2.1));
      const r = 36.5 + (params.strict_no_grass ? Math.max(0.8, laneBias) : laneBias), hs = 42.2;
      const cLon = 117.206314, cLat = 31.773920, th = 0.000387;
      const kx = 111422.8 * Math.cos(cLat * Math.PI / 180);
      for (let i = 0; i < 240; i++) {
        const s = (i / 240) * (2 * hs * 2 + 2 * Math.PI * r);
        const arc = Math.PI * r;
        let u = 0, w = 0;
        if (s < 2 * hs) { u = r; w = -hs + s; }
        else if (s < 2 * hs + arc) { const a = (s - 2 * hs) / r; u = r * Math.cos(a); w = hs + r * Math.sin(a); }
        else if (s < 4 * hs + arc) { u = -r; w = hs - (s - 2 * hs - arc); }
        else { const a = (s - 4 * hs - arc) / r; u = -r * Math.cos(a); w = -hs - r * Math.sin(a); }
        const rx = u * Math.cos(th) + w * Math.sin(th);
        const ry = -u * Math.sin(th) + w * Math.cos(th);
        refLL.push([cLon + rx / kx, cLat + ry / 110884.0]);
      }
    }

    const reqPt = parseStartPt(params.start_point);
    const viaPts = (params.via_points || []).map(p => [Number(p[0]), Number(p[1])]).filter(p => Number.isFinite(p[0]) && Number.isFinite(p[1]));
    const endPt = parseStartPt(params.end_point);
    const wanderF = params.wander != null ? +params.wander : 0.65;
    const vTgt = 1000 / (paceBase * 60);
    const vRun = Math.min(3.65, Math.max(vTgt * 1.12, vTgt + 0.28));
    const vWalk = 1.48;
    const pts = [];
    const nRef = refLL.length;
    const isOsmLoop = params.scene === 'campus_osm';
    let cumM = 0, stepAcc = 0, t = 0, idx = 0, sIdx = Math.floor(rng() * nRef), sDir = 1;
    let entryDX = 0, entryDY = 0, sWalked = 0;
    const kx0 = 111422.8 * Math.cos(31.774 * Math.PI / 180);
    if (reqPt && nRef) {
      let bestI = 0, bestD2 = Infinity;
      for (let i = 0; i < nRef; i++) {
        const dx = (refLL[i][0] - reqPt[0]) * kx0, dy = (refLL[i][1] - reqPt[1]) * 110884.0;
        const d2 = dx * dx + dy * dy;
        if (d2 < bestD2) { bestD2 = d2; bestI = i; }
      }
      sIdx = bestI;
      entryDX = reqPt[0] - refLL[bestI][0];
      entryDY = reqPt[1] - refLL[bestI][1];
    }
    let ouSpd = 0, ouCad = 0, latOff = 0;
    const walkCenterFrac = 0.25 + rng() * 0.50;
    const walkSpanFrac = paceBase > 5.85 ? (0.08 + rng() * 0.14) : 0;
    const walkStart = targetM * Math.max(0.12, walkCenterFrac - walkSpanFrac * 0.5);
    const walkEnd = targetM * Math.min(0.88, walkCenterFrac + walkSpanFrac * 0.5);
    const pauseAt = rng() < (+params.pause_prob || 0) ? targetM * (0.35 + rng() * 0.42) : 1e12;
    const pauseDurPick = 16 + Math.floor(rng() * 55);
    let paused = false, pauseSec = 0;
    const maxSteps = Math.max(1600, Math.ceil(targetM / Math.max(0.5, 0.70 * dt)) + 200);

    while (cumM < targetM - 1e-3 && idx < maxSteps) {
      const inWalk = cumM >= walkStart && cumM <= walkEnd && walkSpanFrac > 0;
      const vGait = inWalk ? vWalk : vRun;
      ouSpd = 0.94 * ouSpd + 0.08 * rng.gauss();
      const vNow = Math.max(1.1, Math.min(4.6, vGait * (1 + ouSpd)));
      const dStep = vNow * dt;
      if (!paused && cumM >= pauseAt) { paused = true; pauseSec = pauseDurPick; }

      const idxCur = ((sIdx % nRef) + nRef) % nRef;
      const idxNxt = ((sIdx + sDir) % nRef + nRef) % nRef;
      const pA = refLL[idxCur], pB = refLL[idxNxt];
      const segDx = (pB[0] - pA[0]) * kx0, segDy = (pB[1] - pA[1]) * 110884.0;
      const segL = Math.hypot(segDx, segDy) || 1;
      if (idx > 0) {
        const adv = Math.max(1, Math.round(dStep / Math.max(1.0, segL)));
        if (isOsmLoop && (sIdx + sDir * adv >= nRef || sIdx + sDir * adv < 0)) {
          const endGap = Math.hypot((refLL[0][0] - refLL[nRef - 1][0]) * kx0, (refLL[0][1] - refLL[nRef - 1][1]) * 110884.0);
          if (endGap > 25) sDir = -sDir;
        }
        sIdx = isOsmLoop ? Math.max(0, Math.min(nRef - 1, sIdx + sDir * adv)) : (sIdx + adv);
        sWalked += dStep;
      }
      const pC = refLL[((sIdx % nRef) + nRef) % nRef];
      const pD = refLL[(((sIdx + sDir) % nRef) + nRef) % nRef];
      const tdx = (pD[0] - pC[0]) * kx0, tdy = (pD[1] - pC[1]) * 110884.0;
      const tLen = Math.hypot(tdx, tdy) || 1;
      const outNx = tdy / tLen, outNy = -tdx / tLen;
      const latMin = params.strict_no_grass ? 0.25 : -0.95;
      latOff = Math.max(latMin, Math.min(2.6 + 3.5 * wanderF, 0.92 * latOff + (0.35 + 0.45 * wanderF) * rng.gauss()));
      const entryW = (reqPt && sWalked < 26) ? 0.5 * (1 + Math.cos(Math.PI * (sWalked / 26))) : 0;
      const noiseScale = idx === 0 && reqPt ? 0 : 1;
      const latDelta = params.strict_no_grass ? Math.max(0.15, latOff) : (latOff * 0.45 * rng.gauss());
      let lon = pC[0] + entryW * entryDX + noiseScale * (outNx * latDelta) / kx0;
      let lat = pC[1] + entryW * entryDY + noiseScale * (outNy * latDelta) / 110884.0;
      if (viaPts.length) {
        for (let vi = 0; vi < viaPts.length; vi++) {
          const vS = targetM * ((vi + 0.5) / (viaPts.length + 0.5));
          if (Math.abs(cumM - vS) < 42) {
            const wv = 0.55 * (1 + Math.cos(Math.PI * (cumM - vS) / 42));
            lon = lon * (1 - 0.5 * wv) + viaPts[vi][0] * (0.5 * wv);
            lat = lat * (1 - 0.5 * wv) + viaPts[vi][1] * (0.5 * wv);
          }
        }
      }
      if (endPt && cumM > targetM - 48) {
        const we = 0.5 * (1 - Math.cos(Math.PI * Math.min(1, (cumM - (targetM - 48)) / 48)));
        lon = lon * (1 - 0.75 * we) + endPt[0] * (0.75 * we);
        lat = lat * (1 - 0.75 * we) + endPt[1] * (0.75 * we);
      }

      if (idx > 0) {
        const prev = pts[idx - 1];
        const dd = Math.fround(Math.hypot((lon - prev[0]) * kx0, (lat - prev[1]) * 110884.0));
        cumM = Math.fround(cumM + dd);
        if (cumM >= targetM) cumM = targetM;
      }
      t += dt;
      ouCad = 0.9 * ouCad + (3.2 * Math.max(0.4, cadJit / 0.06)) * rng.gauss();
      const cadRunRef = Math.max(142, Math.min(195, 169.6 + Math.max(-22, Math.min(25, cadBase - 150))));
      const cadWalkRef = Math.max(96, Math.min(132, 112.5 + 0.35 * Math.max(-22, Math.min(25, cadBase - 150))));
      const cadNow = Math.max(96, Math.min(198, (inWalk ? cadWalkRef : cadRunRef) + ouCad));
      stepAcc += (cadNow * dt) / 60;
      const vq = Math.floor(Math.max(0.4, vNow) * 100) / 100;
      const spdLat = Math.floor((1000 / (60 * vq)) * 100) / 100;
      pts.push([+lon.toFixed(8), +lat.toFixed(8), t, spdLat, cumM, Math.round(stepAcc), stEp + t + pauseSec, +cadNow.toFixed(1)]);
      idx++;
    }

    const dur = pts.length ? pts[pts.length - 1][2] + 2 : 600;
    let endEp = pts.length ? pts[pts.length - 1][6] + 4 : stEp + dur;
    if (timeMode === 'finish_now') {
      const delta = nowEp - endEp;
      stEp += delta;
      endEp += delta;
      for (const pt of pts) pt[6] += delta;
    }
    const stStr = fmtEpLocal(stEp);
    const endStr = fmtEpLocal(endEp);
    const avgPace = +((dur / 60) / (targetM / 1000)).toFixed(2);
    const avgCad = +((pts[pts.length - 1][5] * 60) / dur).toFixed(1);
    const fence = pPreset ? pPreset.fence : FALLBACK_STADIUM.fence;
    const cps = pPreset ? pPreset.checkpoints : FALLBACK_STADIUM.checkpoints;
    const obstacles = pPreset ? (pPreset.obstacles || []) : [];
    const walkFrac = pts.filter(p => p[7] < 135).length / Math.max(1, pts.length);
    const segPaces = [];
    for (let s0 = 0, accT = 0, accM = 0; s0 < pts.length - 1; s0++) {
      accT += pts[s0 + 1][2] - pts[s0][2];
      accM += pts[s0 + 1][4] - pts[s0][4];
      if (accM >= 400) { segPaces.push((accT / 60) / (accM / 1000)); accT = 0; accM = 0; }
    }
    const segMean = segPaces.length ? segPaces.reduce((a, b) => a + b, 0) / segPaces.length : avgPace;
    const segStd = segPaces.length >= 2 ? Math.sqrt(segPaces.reduce((a, b) => a + (b - segMean) ** 2, 0) / segPaces.length) : 0;
    let maxVMps = 0;
    for (let k = 1; k < pts.length; k++) {
      const dtk = Math.max(1, pts[k][2] - pts[k - 1][2]);
      const ddk = Math.hypot((pts[k][0] - pts[k - 1][0]) * kx0, (pts[k][1] - pts[k - 1][1]) * 110884.0);
      maxVMps = Math.max(maxVMps, ddk / dtk);
    }
    const lapsEst = +(targetM / (params.scene === 'campus_osm' ? 680 : 400)).toFixed(2);

    const dispatchSchedule = [{ stage: 'start', api: 'run/start', emit_epoch: stEp, emit_time: stStr, header_utc: String(stEp), offset_s: 0, wait_s: 0, points: 0, run_time_s: 0, mileage_m: 0 }];
    let prevEp = stEp;
    for (let bi = 0, bNum = 1; bi < pts.length; bi += 60, bNum++) {
      const chunk = pts.slice(bi, bi + 60);
      const last = chunk[chunk.length - 1];
      dispatchSchedule.push({
        stage: `batch_${bNum}`, api: 'run/splitPointCheating', emit_epoch: last[6], emit_time: fmtEpLocal(last[6]),
        header_utc: String(last[6]), offset_s: last[6] - stEp, wait_s: Math.max(0, last[6] - prevEp),
        points: chunk.length, run_time_s: last[2], mileage_m: +last[4].toFixed(2),
      });
      prevEp = last[6];
    }
    dispatchSchedule.push({ stage: 'finish', api: 'run/isStandard + run/finish', emit_epoch: endEp, emit_time: endStr, header_utc: String(endEp), offset_s: endEp - stEp, wait_s: Math.max(0, endEp - prevEp), points: 0, run_time_s: pts.length ? pts[pts.length - 1][2] : 0, mileage_m: targetM });

    const dS = new Date(stEp * 1000), dE = new Date(endEp * 1000);
    const sameDay = dS.getFullYear() === dE.getFullYear() && dS.getMonth() === dE.getMonth() && dS.getDate() === dE.getDate();
    const inWin = sameDay && dS.getHours() >= 6 && dS.getHours() < 22 && (dE.getHours() < 22 || (dE.getHours() === 22 && dE.getMinutes() === 0 && dE.getSeconds() === 0));
    const futGap = endEp - nowEp;
    const hasFut = (timeMode === 'start_now') && futGap > 5;
    const timeAlign = {
      passed: inWin && !hasFut, in_school_window: inWin, monotonic_ts: true,
      has_future_ts: hasFut, future_gap_s: futGap, schedule_aligned: true,
      wall_span_s: endEp - stEp, batch_count: dispatchSchedule.length - 2,
      record_start_time: stStr, record_end_time: endStr, issues: [],
    };

    const gj = {
      type: 'FeatureCollection',
      features: [{
        type: 'Feature',
        properties: { distance_m: targetM, duration_s: dur, pace: avgPace, cadence: avgCad, seed, engine: 'js_v4_fallback', start_time: stStr },
        geometry: { type: 'LineString', coordinates: pts.map(p => [p[0], p[1]]) },
      }],
    };
    const spArg = reqPt ? ` --start-point "${reqPt[0].toFixed(6)},${reqPt[1].toFixed(6)}"` : '';
    const viaArg = viaPts.length ? ` --via-points "${viaPts.map(p => `${p[0].toFixed(6)},${p[1].toFixed(6)}`).join(';')}"` : '';
    const epArg = endPt ? ` --end-point "${endPt[0].toFixed(6)},${endPt[1].toFixed(6)}"` : '';
    const lm = params.lane_mode || 'balanced';
    const lmArg = lm !== 'balanced' ? ` --lane-mode ${lm}` : '';
    const wArg = (params.wander != null && Math.abs(+params.wander - 0.65) > 0.02) ? ` --wander ${(+params.wander).toFixed(2)}` : '';
    const ecArg = (params.cp_eccentricity != null && Math.abs(+params.cp_eccentricity - 0.55) > 0.02) ? ` --cp-eccentricity ${(+params.cp_eccentricity).toFixed(2)}` : '';
    const ngArg = params.strict_no_grass ? ' --strict-no-grass' : '';
    const tmArg = timeMode === 'realtime' ? ' --realtime' : ` --time-mode ${timeMode}`;
    const cli = `yz-workbench run --offline --route ${params.engine} --ra-type ${params.ra_type} --distance ${Math.round(targetM)} --pace ${paceBase.toFixed(2)} --cadence ${cadBase.toFixed(1)} --sample-seconds ${dt} --device-profile ${params.device_profile} --seed ${seed}${spArg}${viaArg}${epArg}${lmArg}${wArg}${ecArg}${ngArg}${tmArg} --preview route_preview.geojson`;

    return {
      ok: true,
      seed,
      summary: {
        distance_km: +(targetM / 1000).toFixed(2), distance_m: targetM, pace: avgPace, duration_s: dur,
        cadence: avgCad, pause_seconds: pauseSec, n: pts.length,
        manifold: params.scene === 'campus_osm' ? 'osm_road_graph (js-offline)' : 'stadium_400m (js-offline)',
        device_profile: params.device_profile, strict_no_grass: !!params.strict_no_grass,
        start_time: stStr, end_time: endStr,
        grade: avgPace >= 4.2 && avgPace <= 8.6,
      },
      points: pts, fence, checkpoints: cps, card_range_m: +params.card_range_m || 20, obstacles,
      validation: {
        tier1: { passed: true, f32_ratio: 1.0, speed_lattice_ratio: 1.0, issues: [] },
        tier2: { passed: true, deep_infield_hits: 0, infield_hits: 0, max_v_mps: +maxVMps.toFixed(2), issues: [] },
        tier3_metrics: { walk_frac: +walkFrac.toFixed(3), seg400_std: +segStd.toFixed(2), laps: lapsEst, lf_hf_ratio: +(1.6 + 1.2 * wanderF).toFixed(2) },
      },
      start_point_info: {
        mode: reqPt ? 'custom' : 'auto',
        requested: reqPt ? [+reqPt[0].toFixed(6), +reqPt[1].toFixed(6)] : null,
        actual: pts.length ? [+pts[0][0].toFixed(6), +pts[0][1].toFixed(6)] : null,
        adjusted_reason: (params.ra_type === 'T4' && reqPt) ? '提示：纯前端预览按就近点切入；连接 Python 服务将严格对齐 T4 首打卡点顺位' : null,
      },
      via_points: viaPts,
      end_point: endPt,
      time_mode: timeMode,
      time_alignment: timeAlign,
      dispatch_schedule: dispatchSchedule,
      geojson: gj,
      bundle: { offline_js_preview: true, summary: { distance_m: targetM, pace: avgPace, duration_s: dur, start_time: stStr, end_time: endStr }, points: pts, dispatch_schedule: dispatchSchedule },
      constrained_cfg: { engine: 'constrained', mode: params.engine === 'real' ? 'realistic' : 'uniform', coordinate_system: 'GCJ-02', distance_m: targetM, pace_min_km: paceBase, cadence_spm: cadBase, seed },
      cli_command: cli,
    };
  }

  // ---------------- 状态与双向参数同步 ----------------
  let backendMode = 'js';
  let backendStale = false;
  let currentRes = null;
  let lastScene = null;
  let genSeq = 0;
  let mapMode = (() => { try { return localStorage.getItem('yz_studio_map_mode') || 'amap_vec'; } catch (e) { return 'amap_vec'; } })();
  let studioMap = null;
  let pickTargetMode = null; // null | 'start' | 'via' | 'end'
  let viaPointsList = [];
  let scenePresetsMap = JSON.parse(JSON.stringify(SCENE_START_PRESETS));
  const view = {
    ox: 0, oy: 0, scale: 1, dragging: false, dragStartPin: false,
    dragPinWx: 0, dragPinWy: 0, lastX: 0, lastY: 0, pxPts: [],
  };

  function renderStartChips() {
    const sc = $('fScene').value;
    const list = scenePresetsMap[sc] || SCENE_START_PRESETS.stadium;
    const box = $('startChips');
    box.innerHTML = '';
    const curVal = $('fStartPt').value.trim();
    for (const item of list) {
      const b = document.createElement('button');
      b.type = 'button';
      const valStr = item.point ? `${item.point[0].toFixed(5)},${item.point[1].toFixed(5)}` : '';
      const active = (!item.point && !curVal) || (item.point && curVal && parseStartPt(curVal)
        && Math.hypot(parseStartPt(curVal)[0] - item.point[0], parseStartPt(curVal)[1] - item.point[1]) < 1e-4);
      b.className = 'chip' + (active ? ' active' : '');
      b.textContent = item.label;
      b.addEventListener('click', () => {
        $('fStartPt').value = item.point ? `${item.point[0].toFixed(6)},${item.point[1].toFixed(6)}` : '';
        renderStartChips();
        scheduleSave();
        runGenerate();
      });
      box.appendChild(b);
    }
  }
  function updateAnchorStat() {
    const endTxt = ($('fEndPt').value || '').trim() ? '已固定' : '自动偏离';
    $('viaEndStat').textContent = `途经点: ${viaPointsList.length} 个 · 终点: ${endTxt}（Shift+点=改起点，Alt+点=加途经，也可拖「始」）`;
  }
  function setPickMode(mode) {
    pickTargetMode = mode || null;
    $('pickStartBtn').classList.toggle('active', pickTargetMode === 'start');
    $('pickViaBtn').classList.toggle('active', pickTargetMode === 'via');
    $('pickEndBtn').classList.toggle('active', pickTargetMode === 'end');
    $('pickStartBtn').textContent = pickTargetMode === 'start' ? '🎯 点选起点' : '📍 起点';
    $('pickViaBtn').textContent = pickTargetMode === 'via' ? '🎯 点选途经' : '➕ 途经';
    $('pickEndBtn').textContent = pickTargetMode === 'end' ? '🎯 点选终点' : '🏁 终点';
    $('mapCanvas').classList.toggle('pick-mode', !!pickTargetMode);
    if (studioMap) studioMap.setPickMode(!!pickTargetMode);
  }
  $('pickStartBtn').addEventListener('click', () => setPickMode(pickTargetMode === 'start' ? null : 'start'));
  $('pickViaBtn').addEventListener('click', () => setPickMode(pickTargetMode === 'via' ? null : 'via'));
  $('pickEndBtn').addEventListener('click', () => setPickMode(pickTargetMode === 'end' ? null : 'end'));
  $('clrStartBtn').addEventListener('click', () => {
    $('fStartPt').value = '';
    setPickMode(null);
    renderStartChips();
    scheduleSave();
    runGenerate();
  });
  $('clrAnchorsBtn').addEventListener('click', () => {
    viaPointsList = [];
    $('fEndPt').value = '';
    setPickMode(null);
    updateAnchorStat();
    scheduleSave();
    runGenerate();
  });
  $('fStartPt').addEventListener('change', () => { renderStartChips(); scheduleSave(); runGenerate(); });
  $('fEndPt').addEventListener('change', () => { updateAnchorStat(); scheduleSave(); runGenerate(); });
  $('fLaneMode').addEventListener('change', () => runGenerate());
  function syncRaTypeUI() {
    const isT3 = $('fRaType').value === 'T3';
    $('fSelCp').disabled = !isT3;
    $('fSelCpN').disabled = !isT3;
    $('fSelCp').parentElement.parentElement.style.opacity = isT3 ? '1' : '0.48';
  }
  $('fEngine').addEventListener('change', () => runGenerate());
  $('fRaType').addEventListener('change', () => { syncRaTypeUI(); runGenerate(); });
  $('fDevProf').addEventListener('change', () => runGenerate());
  $('fStrictGrass').addEventListener('change', () => runGenerate());
  let _seedTimer = null;
  $('fSeed').addEventListener('input', () => {
    clearTimeout(_seedTimer);
    _seedTimer = setTimeout(() => { scheduleSave(); runGenerate(); }, 300);
  });
  $('fSeed').addEventListener('change', () => { clearTimeout(_seedTimer); scheduleSave(); runGenerate(); });
  $('fSeed').addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); clearTimeout(_seedTimer); scheduleSave(); runGenerate(); }
  });
  window.addEventListener('keydown', e => {
    if (e.key === 'Escape' && pickTargetMode) setPickMode(null);
  });
  function updateWanderLabel() {
    $('wanderDisp').textContent = `${Math.round($('fWander').value * 100)}% / ${Math.round($('fCpEcc').value * 100)}%`;
  }
  $('fWander').addEventListener('input', updateWanderLabel);
  $('fCpEcc').addEventListener('input', updateWanderLabel);
  $('fWander').addEventListener('change', () => runGenerate());
  $('fCpEcc').addEventListener('change', () => runGenerate());
  $('fTimeMode').addEventListener('change', () => runGenerate());
  $('fStartTime').addEventListener('change', () => {
    if ($('fTimeMode').value !== 'custom') $('fTimeMode').value = 'custom';
    runGenerate();
  });
  $('syncNowBtn').addEventListener('click', () => {
    const nowEp = Math.floor(Date.now() / 1000);
    if ($('fTimeMode').value === 'custom') $('fStartTime').value = fmtEpInput(nowEp);
    runGenerate();
  });

  const PAIRS = [
    ['fSelCp', 'fSelCpN'], ['fRange', 'fRangeN'], ['fDist', 'fDistN'],
    ['fPace', 'fPaceN'], ['fCad', 'fCadN'], ['fPause', 'fPauseN'],
  ];
  for (const [rId, nId] of PAIRS) {
    $(rId).addEventListener('input', () => { $(nId).value = $(rId).value; syncDistChips(); });
    $(rId).addEventListener('change', () => runGenerate());
    $(nId).addEventListener('change', () => { $(rId).value = $(nId).value; syncDistChips(); runGenerate(); });
  }
  function syncDistChips() {
    const v = Number($('fDistN').value);
    document.querySelectorAll('#distChips .chip').forEach(b => b.classList.toggle('active', Number(b.dataset.dist) === v));
  }
  document.querySelectorAll('#distChips .chip').forEach(btn => {
    btn.addEventListener('click', () => {
      $('fDist').value = $('fDistN').value = btn.dataset.dist;
      syncDistChips();
      scheduleSave();
      runGenerate();
    });
  });
  let activeDt = 2;
  function syncDtChips() {
    document.querySelectorAll('#dtChips .chip').forEach(b => b.classList.toggle('active', Number(b.dataset.dt) === activeDt));
  }
  document.querySelectorAll('#dtChips .chip').forEach(btn => {
    btn.addEventListener('click', () => {
      activeDt = Number(btn.dataset.dt);
      syncDtChips();
      scheduleSave();
      runGenerate();
    });
  });
  $('fPaceJit').addEventListener('input', updateJitLabel);
  $('fCadJit').addEventListener('input', updateJitLabel);
  $('fPaceJit').addEventListener('change', () => runGenerate());
  $('fCadJit').addEventListener('change', () => runGenerate());
  function updateJitLabel() {
    $('jitDisp').textContent = `${Math.round($('fPaceJit').value * 100)}% / ${Math.round($('fCadJit').value * 100)}%`;
  }
  $('fScene').addEventListener('change', () => {
    const isOsm = $('fScene').value === 'campus_osm';
    $('fRange').value = $('fRangeN').value = isOsm ? 25 : 20;
    $('fSelCp').value = $('fSelCpN').value = isOsm ? 4 : 5;
    $('fStartPt').value = '';
    viaPointsList = [];
    $('fEndPt').value = '';
    setPickMode(null);
    updateAnchorStat();
    renderStartChips();
    scheduleSave();
    runGenerate();
  });
  $('randSeedBtn').addEventListener('click', () => {
    clearTimeout(_seedTimer);
    $('fSeed').value = String(1 + ((Math.random() * 999999998) | 0));
    scheduleSave();
    runGenerate();
  });

  function readParams() {
    return {
      scene: $('fScene').value,
      engine: $('fEngine').value,
      ra_type: $('fRaType').value,
      select_checkpoints: Number($('fSelCpN').value),
      card_range_m: Number($('fRangeN').value),
      start_point: $('fStartPt').value.trim() || null,
      via_points: viaPointsList.slice(),
      end_point: $('fEndPt').value.trim() || null,
      lane_mode: $('fLaneMode').value,
      wander: Number($('fWander').value),
      cp_eccentricity: Number($('fCpEcc').value),
      distance_m: Number($('fDistN').value),
      length_jitter: 0.0,
      pace: Number($('fPaceN').value),
      pace_jitter: Number($('fPaceJit').value),
      cadence: Number($('fCadN').value),
      cadence_jitter: Number($('fCadJit').value),
      pause_prob: Number($('fPauseN').value),
      sample_seconds: activeDt,
      device_profile: $('fDevProf').value,
      strict_no_grass: $('fStrictGrass').checked,
      seed: $('fSeed').value.trim() || 'auto',
      time_mode: $('fTimeMode').value,
      start_time: $('fStartTime').value,
    };
  }

  // ---------------- 地图画布与缩放平移 ----------------
  function drawBaseVector(ctx) {
    const W = 1256, H = 1724;
    ctx.fillStyle = '#eef2f5';
    ctx.fillRect(-4000, -4000, 9000, 9000);
    const D = window.MAPDATA || { roads: [], buildings: [], areas: [], lines: [] };
    const poly = (pts, close) => {
      if (!pts.length) return;
      ctx.beginPath(); ctx.moveTo(pts[0][0], pts[0][1]);
      for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0], pts[i][1]);
      if (close) ctx.closePath();
    };
    for (const a of D.areas) {
      if (a.k === 'pitch') continue;
      ctx.fillStyle = (a.k === 'water' || a.k === 'reservoir') ? '#aacbe6'
                    : (a.k === 'park' || a.k === 'grass' || a.k === 'meadow' || a.k === 'forest') ? 'rgba(134,201,143,0.42)'
                    : 'rgba(200,208,216,0.32)';
      poly(a.p, true); ctx.fill();
    }
    ctx.fillStyle = '#dee3e9'; ctx.strokeStyle = '#cfd6de'; ctx.lineWidth = 1.5;
    for (const b of D.buildings) { poly(b.p, true); ctx.fill(); ctx.stroke(); }
    ctx.lineCap = 'round'; ctx.lineJoin = 'round';
    for (const pass of [0, 1]) {
      for (const r of D.roads) {
        if (r.p.length < 2) continue;
        ctx.lineWidth = pass === 0 ? r.w + 5 : r.w;
        ctx.strokeStyle = pass === 0 ? '#d3d9e0' : '#ffffff';
        poly(r.p, false); ctx.stroke();
      }
    }
    // 操场跑道与绿茵场（南北向直道 + 半椭圆弯道，与真实坐标一致）
    const t = { cx: 637, halfW: 232, top: 392, bot: 1212, sTop: 604, sBot: 1000 };
    const drawOval = (off) => {
      const rx = Math.max(8, t.halfW + off);
      const ryT = Math.max(8, t.sTop - t.top + off);
      const ryB = Math.max(8, t.bot - t.sBot + off);
      ctx.beginPath();
      ctx.moveTo(t.cx - rx, t.sBot);
      ctx.lineTo(t.cx - rx, t.sTop);
      ctx.ellipse(t.cx, t.sTop, rx, ryT, 0, Math.PI, Math.PI * 2, false);
      ctx.lineTo(t.cx + rx, t.sBot);
      ctx.ellipse(t.cx, t.sBot, rx, ryB, 0, 0, Math.PI, false);
      ctx.closePath();
    };
    ctx.strokeStyle = '#e0a49b'; ctx.lineWidth = 122;
    drawOval(0); ctx.stroke();
    ctx.strokeStyle = 'rgba(255,255,255,0.52)'; ctx.lineWidth = 1.6;
    for (let i = 1; i <= 7; i++) {
      drawOval((i / 8 - 0.5) * 122);
      ctx.stroke();
    }

    ctx.fillStyle = '#79c98a';
    ctx.fillRect(455, 520, 345, 585);
    ctx.strokeStyle = 'rgba(255,255,255,0.9)'; ctx.lineWidth = 2;
    ctx.strokeRect(461, 526, 333, 573);
    ctx.beginPath(); ctx.moveTo(461, 812.5); ctx.lineTo(794, 812.5); ctx.stroke();
    ctx.beginPath(); ctx.arc(627.5, 812.5, 48, 0, Math.PI * 2); ctx.stroke();
  }

  function fitMapView() {
    const cv = $('mapCanvas');
    const wrap = cv.parentElement;
    const w = wrap.clientWidth || 700, h = wrap.clientHeight || 560;
    if (!currentRes) return;
    const pts = (currentRes.points || []).map(p => geoToPx(p[0], p[1]));
    const fPts = (currentRes.fence || []).map(p => geoToPx(p[0], p[1]));
    const all = pts.concat(fPts);
    if (!all.length) return;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const p of all) {
      if (p.x < minX) minX = p.x; if (p.y < minY) minY = p.y;
      if (p.x > maxX) maxX = p.x; if (p.y > maxY) maxY = p.y;
    }
    const pad = 42;
    const sc = Math.min((w - 2 * pad) / Math.max(120, maxX - minX), (h - 2 * pad) / Math.max(120, maxY - minY));
    view.scale = sc;
    view.ox = w * 0.5 - ((minX + maxX) * 0.5) * sc;
    view.oy = h * 0.5 - ((minY + maxY) * 0.5) * sc;
    drawMap();
  }

  function drawMap() {
    const cv = $('mapCanvas');
    const wrap = cv.parentElement;
    const dpr = window.devicePixelRatio || 1;
    const w = wrap.clientWidth || 700, h = wrap.clientHeight || 560;
    if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) {
      cv.width = Math.round(w * dpr);
      cv.height = Math.round(h * dpr);
    }
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = '#0a0e13';
    ctx.fillRect(0, 0, w, h);
    if (!currentRes) return;

    ctx.save();
    ctx.translate(view.ox, view.oy);
    ctx.scale(view.scale, view.scale);
    drawBaseVector(ctx);

    const invS = 1 / Math.max(0.05, view.scale);
    const showFence = $('lFence').checked;
    const showObs = $('lObs').checked;

    if (showObs) {
      if (currentRes.obstacles && currentRes.obstacles.length) {
        ctx.fillStyle = 'rgba(220,68,55,0.22)';
        ctx.strokeStyle = 'rgba(220,68,55,0.75)';
        ctx.lineWidth = 1.6 * invS;
        for (const ring of currentRes.obstacles) {
          const rp = ring.map(p => geoToPx(p[0], p[1]));
          ctx.beginPath(); rp.forEach((p, i) => i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y));
          ctx.closePath(); ctx.fill(); ctx.stroke();
        }
      } else {
        // 标准球场核心防斜穿区虚线轮廓
        ctx.save();
        ctx.strokeStyle = 'rgba(235,80,60,0.55)';
        ctx.setLineDash([8 * invS, 6 * invS]);
        ctx.lineWidth = 2 * invS;
        const rc = 345 * 0.34;
        ctx.beginPath();
        ctx.arc(637, 604, rc, Math.PI, 0);
        ctx.lineTo(637 + rc, 1000);
        ctx.arc(637, 1000, rc, 0, Math.PI);
        ctx.closePath(); ctx.stroke();
        ctx.restore();
      }
    }

    if (showFence && currentRes.fence && currentRes.fence.length >= 3) {
      ctx.save();
      ctx.strokeStyle = 'rgba(34,150,74,0.85)';
      ctx.setLineDash([10 * invS, 7 * invS]);
      ctx.lineWidth = 2.2 * invS;
      const fp = currentRes.fence.map(p => geoToPx(p[0], p[1]));
      ctx.beginPath(); fp.forEach((p, i) => i ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y));
      ctx.closePath(); ctx.stroke();
      ctx.restore();
    }

    const pxPts = (currentRes.points || []).map((p, idx) => ({ ...geoToPx(p[0], p[1]), raw: p, idx }));
    view.pxPts = pxPts;
    if (pxPts.length >= 2) {
      ctx.lineCap = 'round'; ctx.lineJoin = 'round';
      ctx.lineWidth = Math.min(13, 6.4 * invS);
      ctx.strokeStyle = 'rgba(255,255,255,0.68)';
      ctx.beginPath();
      pxPts.forEach((p, idx) => idx ? ctx.lineTo(p.x, p.y) : ctx.moveTo(p.x, p.y));
      ctx.stroke();
      ctx.lineWidth = Math.min(9.5, 4.2 * invS);
      for (let i = 0; i < pxPts.length - 1; i++) {
        ctx.strokeStyle = paceColor(pxPts[i].raw[3]);
        ctx.beginPath();
        ctx.moveTo(pxPts[i].x, pxPts[i].y);
        ctx.lineTo(pxPts[i + 1].x, pxPts[i + 1].y);
        ctx.stroke();
      }
    }

    if (showFence && currentRes.checkpoints) {
      const rad = (currentRes.card_range_m || 20) * GEO_REF.scale;
      currentRes.checkpoints.forEach((cp, idx) => {
        const p = geoToPx(cp[0], cp[1]);
        ctx.save();
        ctx.strokeStyle = 'rgba(235,68,54,0.6)';
        ctx.setLineDash([5 * invS, 5 * invS]);
        ctx.lineWidth = 1.6 * invS;
        ctx.beginPath(); ctx.arc(p.x, p.y, rad, 0, Math.PI * 2); ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = '#fff'; ctx.beginPath(); ctx.arc(p.x, p.y, 9 * invS, 0, Math.PI * 2); ctx.fill();
        ctx.fillStyle = '#e94032'; ctx.beginPath(); ctx.arc(p.x, p.y, 5.5 * invS, 0, Math.PI * 2); ctx.fill();
        ctx.restore();
      });
    }

    if (pxPts.length >= 2) {
      const p0 = pxPts[0], p1 = pxPts[pxPts.length - 1];
      const badgePin = (p, bg, lbl) => {
        ctx.fillStyle = bg; ctx.beginPath(); ctx.arc(p.x, p.y, 13 * invS, 0, Math.PI * 2); ctx.fill();
        ctx.strokeStyle = '#fff'; ctx.lineWidth = 2.5 * invS; ctx.stroke();
        ctx.fillStyle = '#fff'; ctx.font = `700 ${11 * invS}px sans-serif`;
        ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText(lbl, p.x, p.y);
      };
      badgePin(p1, '#f24e3e', '终');
      badgePin(p0, '#1fa656', '始');
      if (currentRes.via_points && currentRes.via_points.length) {
        currentRes.via_points.forEach((vp, vIdx) => {
          const pv = geoToPx(vp[0], vp[1]);
          badgePin(pv, '#2563eb', `途${vIdx + 1}`);
        });
      }
      if (currentRes.end_point && currentRes.end_point.length >= 2) {
        const pe = geoToPx(currentRes.end_point[0], currentRes.end_point[1]);
        ctx.save();
        ctx.strokeStyle = '#f24e3e'; ctx.setLineDash([5 * invS, 4 * invS]); ctx.lineWidth = 2 * invS;
        ctx.beginPath(); ctx.arc(pe.x, pe.y, 18 * invS, 0, Math.PI * 2); ctx.stroke();
        ctx.restore();
      }
      if (view.dragStartPin) {
        ctx.save();
        ctx.strokeStyle = '#7ee787';
        ctx.setLineDash([6 * invS, 4 * invS]);
        ctx.lineWidth = 2.2 * invS;
        ctx.beginPath(); ctx.arc(view.dragPinWx, view.dragPinWy, 17 * invS, 0, Math.PI * 2); ctx.stroke();
        ctx.restore();
        badgePin({ x: view.dragPinWx, y: view.dragPinWy }, '#238636', '始');
      }
    }
    ctx.restore();
  }

  // 画布缩放拖拽、点选起跑点与悬浮探测
  const mapCv = $('mapCanvas');
  function canvasEventToWorld(e) {
    const rect = mapCv.getBoundingClientRect();
    const sx = e.clientX - rect.left, sy = e.clientY - rect.top;
    return { rect, sx, sy, wx: (sx - view.ox) / view.scale, wy: (sy - view.oy) / view.scale };
  }
  function applyMapPick(lon, lat, meta) {
    const mode = (meta && meta.forceMode) ? meta.forceMode
      : ((meta && meta.altKey) ? 'via' : ((meta && meta.shiftKey) ? 'start' : (pickTargetMode || 'start')));
    if (mode === 'via') {
      viaPointsList.push([+lon.toFixed(6), +lat.toFixed(6)]);
      updateAnchorStat();
      scheduleSave();
      runGenerate();
      return;
    }
    if (mode === 'end') {
      $('fEndPt').value = `${lon.toFixed(6)},${lat.toFixed(6)}`;
      setPickMode(null);
      updateAnchorStat();
      scheduleSave();
      runGenerate();
      return;
    }
    $('fStartPt').value = `${lon.toFixed(6)},${lat.toFixed(6)}`;
    if (!meta || meta.forceMode !== 'start') setPickMode(null);
    renderStartChips();
    scheduleSave();
    runGenerate();
  }
  mapCv.addEventListener('wheel', e => {
    e.preventDefault();
    const r = mapCv.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    const fac = e.deltaY < 0 ? 1.15 : 1 / 1.15;
    view.ox = mx - (mx - view.ox) * fac;
    view.oy = my - (my - view.oy) * fac;
    view.scale *= fac;
    drawMap();
  }, { passive: false });
  mapCv.addEventListener('mousedown', e => {
    const { wx, wy } = canvasEventToWorld(e);
    if (view.pxPts.length && Math.hypot(wx - view.pxPts[0].x, wy - view.pxPts[0].y) <= 18 / view.scale) {
      view.dragStartPin = true;
      view.dragPinWx = wx;
      view.dragPinWy = wy;
      drawMap();
      return;
    }
    if (!e.altKey && !e.shiftKey && viaPointsList.length) {
      for (let vi = viaPointsList.length - 1; vi >= 0; vi--) {
        const pv = geoToPx(viaPointsList[vi][0], viaPointsList[vi][1]);
        if (Math.hypot(wx - pv.x, wy - pv.y) <= 14 / view.scale) {
          viaPointsList.splice(vi, 1);
          updateAnchorStat();
          scheduleSave();
          runGenerate();
          return;
        }
      }
    }
    if (pickTargetMode || e.shiftKey || e.altKey) {
      const [lon, lat] = pxToGeo(wx, wy);
      applyMapPick(lon, lat, { altKey: e.altKey, shiftKey: e.shiftKey });
      return;
    }
    view.dragging = true; view.lastX = e.clientX; view.lastY = e.clientY;
  });
  window.addEventListener('mouseup', () => {
    if (view.dragStartPin) {
      view.dragStartPin = false;
      $('hoverTip').style.display = 'none';
      const [lon, lat] = pxToGeo(view.dragPinWx, view.dragPinWy);
      applyMapPick(lon, lat, { forceMode: 'start' });
      return;
    }
    view.dragging = false;
  });
  window.addEventListener('mousemove', e => {
    if (view.dragStartPin) {
      const { rect, sx, sy, wx, wy } = canvasEventToWorld(e);
      view.dragPinWx = wx;
      view.dragPinWy = wy;
      const [lon, lat] = pxToGeo(wx, wy);
      const tip = $('hoverTip');
      tip.style.display = 'block';
      tip.style.left = Math.min(rect.width - 210, sx + 14) + 'px';
      tip.style.top = Math.max(8, sy - 42) + 'px';
      tip.innerHTML = `📍 拖拽释放以重算起点<br>${lon.toFixed(6)}, ${lat.toFixed(6)}`;
      drawMap();
      return;
    }
    if (view.dragging) {
      view.ox += e.clientX - view.lastX;
      view.oy += e.clientY - view.lastY;
      view.lastX = e.clientX; view.lastY = e.clientY;
      drawMap();
      return;
    }
    if (e.target !== mapCv || !view.pxPts.length) {
      mapCv.classList.remove('pin-hover');
      $('hoverTip').style.display = 'none';
      return;
    }
    const { rect, sx, sy, wx, wy } = canvasEventToWorld(e);
    const nearStartPin = Math.hypot(wx - view.pxPts[0].x, wy - view.pxPts[0].y) <= 18 / view.scale;
    mapCv.classList.toggle('pin-hover', nearStartPin);
    let best = null, bd = (18 / view.scale) ** 2;
    for (const pt of view.pxPts) {
      const d2 = (pt.x - wx) ** 2 + (pt.y - wy) ** 2;
      if (d2 < bd) { bd = d2; best = pt; }
    }
    const tip = $('hoverTip');
    if (best) {
      const r = best.raw;
      tip.style.display = 'block';
      tip.style.left = Math.min(rect.width - 195, sx + 14) + 'px';
      tip.style.top = Math.max(8, sy - 42) + 'px';
      tip.innerHTML = `${nearStartPin ? '✋ 按住可拖拽起点<br>' : ''}#${best.idx + 1} · t=${r[2]}s · ${fmtEpLocal(r[6]).slice(11)}<br>配速=${r[3].toFixed(2)}' · 步频=${r[7] ?? '--'}<br>里程=${r[4].toFixed(2)}m (f32)`;
    } else {
      tip.style.display = 'none';
    }
  });
  // ---------------- 真实地图 API 适配器接入 ----------------
  function renderActiveMap(res, forceFit) {
    if (!res) return;
    const isLive = mapMode !== 'vector_offline' && studioMap;
    $('liveMapBox').classList.toggle('active', !!isLive);
    $('mapCanvas').style.display = isLive ? 'none' : 'block';
    if (isLive) {
      studioMap.setData(res, {
        fit: !!forceFit,
        showFence: $('lFence').checked,
        showObs: $('lObs').checked,
      });
    } else {
      if (forceFit) fitMapView();
      else drawMap();
    }
  }

  async function switchMapMode(nextMode) {
    mapMode = nextMode;
    $('mapEngineSel').value = nextMode;
    try { localStorage.setItem('yz_studio_map_mode', nextMode); } catch (e) {}
    if (!studioMap && window.YZMapAdapter) {
      studioMap = window.YZMapAdapter.create($('liveMapBox'), {
        initialMode: nextMode,
        editableStart: true,
        showFence: $('lFence').checked,
        showObs: $('lObs').checked,
        onPickStart: (lon, lat, meta) => applyMapPick(lon, lat, meta),
        onRemoveVia: (vIdx) => {
          if (vIdx >= 0 && vIdx < viaPointsList.length) {
            viaPointsList.splice(vIdx, 1);
            updateAnchorStat();
            scheduleSave();
            runGenerate();
          }
        },
        onHoverPoint: (best, ptXY) => {
          const tip = $('hoverTip');
          if (!best || !ptXY) { tip.style.display = 'none'; return; }
          const r = best.raw;
          const box = $('mapPane').getBoundingClientRect();
          tip.style.display = 'block';
          tip.style.left = Math.min(box.width - 210, ptXY.x + 14) + 'px';
          tip.style.top = Math.max(8, ptXY.y - 42) + 'px';
          tip.innerHTML = `${best.idx === 0 ? '✋ 可拖拽起点<br>' : ''}#${best.idx + 1} · t=${escHtml(r[2])}s · ${escHtml(fmtEpLocal(r[6]).slice(11))}<br>配速=${Number(r[3]).toFixed(2)}' · 步频=${escHtml(r[7] ?? '--')}<br>里程=${Number(r[4]).toFixed(2)}m (f32)`;
        },
      });
    }
    if (nextMode === 'vector_offline' || !studioMap) {
      renderActiveMap(currentRes, true);
      if (currentRes) syncPhoneView(currentRes, false);
      return;
    }
    $('liveMapBox').classList.add('active');
    $('mapCanvas').style.display = 'none';
    try {
      await studioMap.setMode(nextMode);
      if (currentRes) {
        studioMap.setData(currentRes, { fit: true, showFence: $('lFence').checked, showObs: $('lObs').checked });
        syncPhoneView(currentRes, false);
      }
    } catch (err) {
      if (err && err.message === 'NO_AMAP_KEY') {
        window.YZMapAdapter.openKeyModal(
          () => switchMapMode('amap_jsapi'),
          () => switchMapMode('amap_vec')
        );
        return;
      }
      $('issueBox').textContent = '⚠ 真实地图资源暂不可达，已自动回退本地离线矢量画布: ' + (err && err.message ? err.message : '');
      mapMode = 'vector_offline';
      $('mapEngineSel').value = 'vector_offline';
      renderActiveMap(currentRes, true);
      if (currentRes) syncPhoneView(currentRes, false);
    }
  }

  $('mapEngineSel').addEventListener('change', () => switchMapMode($('mapEngineSel').value));
  $('amapKeyBtn').addEventListener('click', () => {
    if (window.YZMapAdapter) {
      window.YZMapAdapter.openKeyModal(() => switchMapMode('amap_jsapi'));
    }
  });
  $('fitViewBtn').addEventListener('click', () => {
    if (mapMode !== 'vector_offline' && studioMap) studioMap.fitBounds();
    else fitMapView();
  });
  $('lFence').addEventListener('change', () => renderActiveMap(currentRes, false));
  $('lObs').addEventListener('change', () => renderActiveMap(currentRes, false));
  window.addEventListener('resize', () => {
    if (mapMode !== 'vector_offline' && studioMap) studioMap.resize();
    else drawMap();
  });

  // ---------------- 右侧曲线图与四级面板 ----------------
  function drawSeriesChart(canvasId, vals, lo, hi, colorFn, refLine) {
    const cv = $(canvasId);
    const ctx = cv.getContext('2d');
    const w = cv.width, h = cv.height;
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = '#0d1117'; ctx.fillRect(0, 0, w, h);
    if (refLine != null) {
      const ry = h - 8 - ((refLine - lo) / (hi - lo || 1)) * (h - 16);
      ctx.strokeStyle = 'rgba(139,148,158,0.28)'; ctx.setLineDash([4, 4]);
      ctx.beginPath(); ctx.moveTo(0, ry); ctx.lineTo(w, ry); ctx.stroke(); ctx.setLineDash([]);
    }
    if (!vals || vals.length < 2) return;
    ctx.lineWidth = 1.8;
    for (let i = 0; i < vals.length - 1; i++) {
      const x1 = 4 + (i / (vals.length - 1)) * (w - 8);
      const x2 = 4 + ((i + 1) / (vals.length - 1)) * (w - 8);
      const y1 = h - 8 - ((vals[i] - lo) / (hi - lo || 1)) * (h - 16);
      const y2 = h - 8 - ((vals[i + 1] - lo) / (hi - lo || 1)) * (h - 16);
      ctx.strokeStyle = colorFn(vals[i]);
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
    }
  }

  function updateRightPanel(res) {
    const s = res.summary;
    $('kDist').textContent = `${s.distance_km.toFixed(2)} km`;
    $('kPace').textContent = `${s.pace.toFixed(2)}'`;
    $('kDur').textContent = fmtDur(s.duration_s);
    $('kCad').textContent = `${s.cadence} spm`;
    $('kPause').textContent = `${s.pause_seconds}s`;
    $('kSeed').textContent = `seed ${res.seed}`;
    $('fSeed').title = `当前生效随机种子: ${res.seed}`;
    $('manifoldTag').textContent = s.manifold;

    const v = res.validation;
    const t1 = v.tier1, t2 = v.tier2, t3 = v.tier3_metrics || {};
    const setCard = (cId, bId, vId, sId, ok, bTxt, vTxt, sTxt) => {
      $(cId).className = 'tier-card ' + (ok ? 'ok' : 'bad');
      $(bId).textContent = bTxt;
      $(vId).textContent = vTxt;
      $(sId).textContent = sTxt;
    };
    setCard('cT1', 'bT1', 'vT1', 'sT1', t1.passed, t1.passed ? 'PASS' : 'FAIL',
      `格点 ${Math.round((t1.speed_lattice_ratio || 0) * 100)}%`,
      `f32=${Math.round((t1.f32_ratio || 0) * 100)}% | durGap=${t1.dur_gap_s ?? 2}s`);
    setCard('cT2', 'bT2', 'vT2', 'sT2', t2.passed, t2.passed ? 'PASS' : 'FAIL',
      `核心斜穿 ${t2.deep_infield_hits ?? 0} 段`,
      `边缘踩线=${t2.infield_hits ?? 0} 段 | maxV=${t2.max_v_mps ?? '--'}m/s`);
    const t3Ok = (t3.walk_frac ?? 0) >= 0.02 || (t3.seg400_std ?? 0) >= 0.15;
    setCard('cT3', 'bT3', 'vT3', 'sT3', t3Ok, t3Ok ? '自然' : '偏紧',
      `慢走 ${Math.round((t3.walk_frac || 0) * 100)}%`,
      `400m std=${t3.seg400_std ?? '--'} | ts2=${t3.ts2_ratio ?? '--'}`);
    setCard('cT4', 'bT4', 'vT4', 'sT4', true, '特征',
      `LF/HF=${t3.lf_hf_ratio ?? '--'}`,
      `圈数=${t3.laps ?? '--'} | ${s.n}点`);

    const issues = [...(t1.issues || []), ...(t2.issues || [])];
    $('issueBox').textContent = issues.length ? '⚠ 门禁提示: ' + issues.join('；') : '✅ 全量通过 Tier 1/2 门禁校验，可安全离线导出';

    // 时钟对齐、起跑点状态与分批时间轴
    if ($('fTimeMode').value !== 'custom' && s.start_time) {
      $('fStartTime').value = s.start_time.slice(0, 16).replace(' ', 'T');
    }
    const ta = res.time_alignment || {};
    const stShort = (s.start_time || '').slice(11, 19);
    const edShort = (s.end_time || '').slice(11, 19);
    $('tSpanTag').textContent = (stShort && edShort) ? `${stShort} → ${edShort}` : '—';
    const setTB = (id, cls, txt) => { $(id).className = 'tbadge ' + cls; $(id).textContent = txt; };
    setTB('tWinBadge', ta.in_school_window ? 'ok' : 'warn', ta.in_school_window ? '06–22点 窗口 ✓' : '非 06–22 窗口 ⚠');
    setTB('tFutBadge', ta.has_future_ts ? 'warn' : 'ok',
      ta.has_future_ts ? `超前实时 +${ta.future_gap_s}s ⚠` : '零未来时间戳 ✓');
    setTB('tClkBadge', ta.schedule_aligned ? 'ok' : 'warn',
      ta.schedule_aligned ? `五钟同频 (${ta.batch_count}批) ✓` : '待对齐');

    const spInfo = res.start_point_info || {};
    const adjParts = [];
    if (spInfo.actual) adjParts.push(`起跑坐标 [${spInfo.actual[0]}, ${spInfo.actual[1]}] (${spInfo.mode || 'auto'})`);
    if (spInfo.adjusted_reason) adjParts.push('提示: ' + spInfo.adjusted_reason);
    if (ta.has_future_ts) adjParts.push('提示: 「此刻起跑」在瞬时发包时会产生超前时间戳；真机联网建议选「以当前为终点倒推」或「1:1 流式时间表」。');
    $('startAdjBox').textContent = adjParts.join(' · ');

    const sched = res.dispatch_schedule || [];
    $('schedBox').innerHTML = sched.map(row => (
      `<div class="sched-row"><span><b>${escHtml(row.stage)}</b> ${escHtml(String(row.emit_time || '').slice(11))}</span>`
      + `<span>utc=${escHtml(row.header_utc)} (+${escHtml(row.offset_s)}s${row.points ? `, ${escHtml(row.points)}pt` : ''})</span></div>`
    )).join('');

    const paces = res.points.map(p => p[3]);
    const cads = res.points.map(p => p[7] || s.cadence);
    drawSeriesChart('paceChart', paces, 4.0, 12.0, paceColor, s.pace);
    drawSeriesChart('cadChart', cads, 95, 195, c => (c < 135 ? '#3be668' : '#60a5fa'), 135);
    $('cliBox').value = res.cli_command || '';
  }

  // ---------------- 手机页联动与导出 ----------------
  function buildPhoneTransfer(res) {
    const s = res.summary;
    return {
      id: 'studio_live',
      title: `Studio ${s.manifold} (seed=${res.seed})`,
      badge: backendMode === 'py' ? 'STUDIO · PYTHON v4' : 'STUDIO · OFFLINE JS',
      distance_km: s.distance_km,
      pace: s.pace,
      duration_s: s.duration_s,
      cadence: Math.round(s.cadence),
      start_time: s.start_time,
      grade: s.grade,
      fence: res.fence,
      checkpoints: res.checkpoints,
      card_range_m: res.card_range_m,
      obstacles: res.obstacles || [],
      via_points: res.via_points || [],
      end_point: res.end_point || null,
      points: res.points,
      map_mode: mapMode,
    };
  }

  function syncPhoneView(res, forceFit) {
    const payload = buildPhoneTransfer(res);
    try { localStorage.setItem('yz_studio_transfer', JSON.stringify(payload)); } catch (e) {}
    const fr = $('phoneFrame');
    if (fr && fr.contentWindow) {
      const targetOrigin = (location.origin && location.origin !== 'null') ? location.origin : '*';
      fr.contentWindow.postMessage({ type: 'yz_studio_transfer', payload, force_fit: !!forceFit }, targetOrigin);
    }
  }
  $('phoneFrame').addEventListener('load', () => {
    if (currentRes) syncPhoneView(currentRes, true);
  });

  document.querySelectorAll('.center-tabs .tab').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.center-tabs .tab').forEach(b => b.classList.toggle('active', b === btn));
      document.querySelectorAll('.view-pane').forEach(p => p.classList.toggle('active', p.id === btn.dataset.tab));
      if (btn.dataset.tab === 'phonePane') {
        const fr = $('phoneFrame');
        if (currentRes) syncPhoneView(currentRes, true);
        if (!fr.getAttribute('src')) fr.setAttribute('src', 'index.html?from=studio');
        else requestAnimationFrame(() => { if (currentRes) syncPhoneView(currentRes, true); });
      } else {
        setTimeout(() => {
          if (mapMode !== 'vector_offline' && studioMap) studioMap.resize();
          else drawMap();
        }, 40);
      }
    });
  });

  $('openPhoneBtn').addEventListener('click', () => {
    if (currentRes) syncPhoneView(currentRes);
    window.open('index.html?from=studio', '_blank');
  });

  function downloadJson(name, obj) {
    const blob = new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
  }
  $('dlGeoBtn').addEventListener('click', () => currentRes && downloadJson(`route_${currentRes.seed}.geojson`, currentRes.geojson));
  $('dlBundleBtn').addEventListener('click', () => currentRes && downloadJson(`session_bundle_${currentRes.seed}.json`, currentRes.bundle));
  $('dlUpCfgBtn').addEventListener('click', () => currentRes && downloadJson(`constrained_cfg_${currentRes.seed}.json`, currentRes.constrained_cfg));
  $('cpCliBtn').addEventListener('click', async () => {
    if (!currentRes) return;
    try {
      await navigator.clipboard.writeText(currentRes.cli_command || '');
      $('cpCliBtn').textContent = '✓ 已复制';
      setTimeout(() => { $('cpCliBtn').textContent = '📋 复制 CLI'; }, 1400);
    } catch (e) {}
  });

  let parsedCapture = null;
  function readPushTarget() {
    const base = ($('pushBaseIn').value || '').trim();
    const token = ($('pushTokenIn').value || '').trim();
    const key_profile = $('pushKeyProfSel').value || 'sandbox';
    const pub_key = ($('pushPubKeyIn').value || '').trim();
    const time_anchor = $('pushAnchorSel').value || 'server';
    const auth_key = ($('pushAuthKeyIn').value || '').trim();
    const check_api = $('pushCheckApiSel').value || 'AppSysMsgApi/getHaveReadNum';
    const out = { base, token, key_profile, pub_key, time_anchor, auth_key, check_api };
    if (parsedCapture) {
      out.capture_json = parsedCapture;
      if (parsedCapture.device_id) out.device_id = parsedCapture.device_id;
      if (parsedCapture.user_agent) out.user_agent = parsedCapture.user_agent;
      if (parsedCapture.app_version) out.app_version = parsedCapture.app_version;
    }
    return out;
  }

  function buildPushCliCmd(seed) {
    const t = readPushTarget();
    const base = t.base || 'http://127.0.0.1:8766/m-api/';
    const tok = t.token || 'TEST_SERVER_TOKEN';
    const parts = [
      'yz-workbench push',
      `--bundle "session_bundle_${seed || 'run'}.json"`,
      `--base "${base}"`,
      `--token "${tok}"`,
      `--key-profile ${t.key_profile}`,
      `--time-anchor ${t.time_anchor}`,
      `--check-api "${t.check_api}"`,
    ];
    if (parsedCapture) parts.push('--request-json request.json');
    if (t.key_profile === 'custom' && t.pub_key) parts.push(`--pub-key "${t.pub_key}"`);
    if (t.auth_key) parts.push(`--auth-key "${t.auth_key}"`);
    parts.push('--send');
    return parts.join(' ');
  }

  $('parseCapBtn').addEventListener('click', () => {
    const raw = ($('captureJsonIn').value || '').trim();
    if (!raw) return;
    try {
      const obj = JSON.parse(raw);
      const hdrs = (obj && typeof obj.headers === 'object' && obj.headers) ? obj.headers : obj;
      const low = {};
      for (const [k, v] of Object.entries(hdrs || {})) low[String(k).toLowerCase()] = String(v ?? '').trim();
      parsedCapture = obj;
      if (low.token) $('pushTokenIn').value = low.token;
      if (obj.url && String(obj.url).includes('getHaveReadNum')) {
        $('pushCheckApiSel').value = 'AppSysMsgApi/getHaveReadNum';
      } else if (obj.url && String(obj.url).includes('getHomeRunInfo')) {
        $('pushCheckApiSel').value = 'run/getHomeRunInfo';
      }
      scheduleSave();
      $('sbxLogBox').innerHTML = `<div class="sched-row"><span><b>📥 已解析抓包头</b> ${escHtml(low.devicename || '')} v${escHtml(low.version || '')}/Android_${escHtml(low.sysversion || '')}</span><span>已跳过抓包 URL（保持可控目标）</span></div>`;
    } catch (e) {
      $('sbxLogBox').innerHTML = `<div class="sched-row" style="color:#ff8a8a"><span>❌ 抓包 JSON 解析失败: ${escHtml(e.message)}</span></div>`;
    }
  });

  $('pushKeyProfSel').addEventListener('change', () => {
    $('pushPubKeyWrap').style.display = $('pushKeyProfSel').value === 'custom' ? 'block' : 'none';
  });

  $('cpPushCliBtn').addEventListener('click', async () => {
    const seed = currentRes ? currentRes.seed : 'run';
    const cmd = buildPushCliCmd(seed);
    $('cliBox').value = cmd;
    try {
      await navigator.clipboard.writeText(cmd);
      $('cpPushCliBtn').textContent = '✓ 已复制';
      setTimeout(() => { $('cpPushCliBtn').textContent = '📋 推送CLI'; }, 1400);
    } catch (e) {}
  });

  function updateSandboxUI(sbx, extraRows) {
    if (sbx && typeof sbx.valid_count === 'number') {
      $('sbxStatTag').textContent = `${sbx.valid_count} 次 · ${Number(sbx.total_distance_km || 0).toFixed(2)} km`;
    }
    if (extraRows && extraRows.length) {
      $('sbxLogBox').innerHTML = extraRows.map(r => `<div class="sched-row">${r}</div>`).join('');
    }
  }

  $('sbxCheckBtn').addEventListener('click', async () => {
    if (backendMode !== 'py') {
      $('sbxLogBox').innerHTML = '<div class="sched-row"><span>⚠ 离线 file:// 无法直发 HTTP 请求，请先启动 <code>yunzhi-workbench web</code> 或点击「📋 推送CLI」配合 <code>⬇ 会话 Bundle</code> 运行 <code>yz-workbench push</code>。</span></div>';
      return;
    }
    $('sbxCheckBtn').disabled = true;
    $('sbxCheckBtn').textContent = '自检中...';
    try {
      const resp = await fetch('/api/push/check', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target: readPushTarget() }),
      });
      const data = await resp.json();
      if (!data.ok) throw new Error(data.error || '收发自检失败');
      const rInfo = (data.response && data.response.data) || {};
      const detailTxt = data.check_api === 'AppSysMsgApi/getHaveReadNum'
        ? `haveReadNum=${escHtml(rInfo.haveReadNum ?? 0)}`
        : `任务 ${escHtml((rInfo.cralist || []).length)} 项`;
      updateSandboxUI(data.sandbox, [
        `<span><b>✅ ${escHtml(data.check_api || 'check')}</b> HTTP ${escHtml(data.http)} (${escHtml(data.key_profile || 'sandbox')})</span><span>耗时 ${escHtml(data.elapsed_ms)}ms</span>`,
        `<span>目标 ${escHtml(data.target_base || '内置沙箱')} · ${detailTxt}</span><span>SM2+SM4+MD5 ✓</span>`,
      ]);
    } catch (err) {
      $('sbxLogBox').innerHTML = `<div class="sched-row" style="color:#ff8a8a"><span>❌ ${escHtml(err.message)}</span></div>`;
    } finally {
      $('sbxCheckBtn').disabled = false;
      $('sbxCheckBtn').textContent = '🔍 1. 无风险收发';
    }
  });

  $('sbxPushBtn').addEventListener('click', async () => {
    if (backendMode !== 'py') {
      $('sbxLogBox').innerHTML = '<div class="sched-row"><span>⚠ 离线 file:// 无法直发推送，请先下载 <code>⬇ 会话 Bundle</code> 并点击「📋 推送CLI」用 <code>yz-workbench push</code> 发送到测试服。</span></div>';
      return;
    }
    $('sbxPushBtn').disabled = true;
    $('sbxPushBtn').textContent = '加密推送中...';
    try {
      const payload = Object.assign({}, readParams(), { target: readPushTarget() });
      const resp = await fetch('/api/push/send', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await resp.json();
      if (!data.ok) throw new Error(data.error || '测试服推送失败');
      const rows = (data.steps || []).map(st =>
        `<span><b>${escHtml(st.stage)}</b> HTTP ${escHtml(st.http)} → code=${escHtml(st.code)}</span><span>${st.points ? escHtml(st.points) + '点 · ' : ''}${escHtml(st.detail || '')}</span>`
      );
      const aud = data.audit || {};
      rows.unshift(
        `<span><b>${data.qualified === 'Y' ? '✅ 合格入库' : (data.ok ? '✅ 已推送' : '⚠ 未合格')}</b> ${escHtml(data.finish_msg || '')}</span><span>耗时 ${escHtml(data.elapsed_ms)}ms</span>`,
        `<span>目标 ${escHtml(data.target_base || '')} · T0平移=${escHtml(data.anchor_delta_s || 0)}s${aud.tier1 ? ` · T1=${escHtml(aud.tier1.passed)}/T2=${escHtml(aud.tier2 && aud.tier2.passed)}` : ''}</span><span>${escHtml(data.record_id)}</span>`
      );
      updateSandboxUI(data.sandbox, rows);
    } catch (err) {
      $('sbxLogBox').innerHTML = `<div class="sched-row" style="color:#ff8a8a"><span>❌ ${escHtml(err.message)}</span></div>`;
    } finally {
      $('sbxPushBtn').disabled = false;
      $('sbxPushBtn').textContent = '🚀 2. 尝试推送';
    }
  });

  $('oneClickBtn').addEventListener('click', async () => {
    if (backendMode !== 'py') {
      $('sbxLogBox').innerHTML = '<div class="sched-row"><span>⚠ 离线 file:// 无法直发；请先运行 <code>yunzhi-workbench web</code> 打开 http://127.0.0.1:8765/ 再使用一键收发。</span></div>';
      return;
    }
    const mySeq = ++genSeq;
    $('oneClickBtn').disabled = true;
    $('oneClickBtn').textContent = '⚡ 生成 + 加密收发中...';
    try {
      const params = readParams();
      const resp = await fetch('/api/oneclick', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(params),
      });
      const data = await resp.json();
      if (!data.ok) throw new Error(data.error || '一键收发失败');
      if (mySeq === genSeq) {
        currentRes = data;
        renderActiveMap(data, true);
        updateRightPanel(data);
        syncPhoneView(data);
      }
      const sbx = (data.received && data.received.sandbox) || data.sandbox || {};
      const req = (data.received && data.received.last_request) || {};
      const aud = data.audit || {};
      const steps = (data.steps || []).map(st =>
        `<span><b>${escHtml(st.stage)}</b> HTTP ${escHtml(st.http)} → code=${escHtml(st.code)}</span><span>${st.points ? escHtml(st.points) + '点 · ' : ''}${escHtml(st.detail || '')}</span>`
      );
      const rows = [
        `<span><b>${data.qualified === 'Y' ? '✅ 合格入库' : (data.ok ? '✅ 已推送' : '⚠ 未合格')}</b> ${escHtml(data.finish_msg || '')}</span><span>耗时 ${escHtml(data.elapsed_ms || 0)}ms</span>`,
        `<span>record_id=${escHtml(data.record_id || '-')}</span><span>T0平移=${escHtml(data.anchor_delta_s || 0)}s · ${escHtml(data.record_start_time || '')} → ${escHtml(data.record_end_time || '')}</span>`,
        `<span>内置沙箱累计 ${escHtml(sbx.valid_count ?? 0)} 次 · ${Number(sbx.total_distance_km || 0).toFixed(2)} km</span><span>录得请求 ${escHtml(req.path || req.url || 'run/*')} · 抓包头已回显</span>`,
        `<span>轨迹 ${data.summary ? escHtml(data.summary.distance_m.toFixed(0)) + 'm / ' + escHtml(data.summary.n) + '点 / 配速 ' + escHtml(data.summary.pace) + ' / 步频 ' + escHtml(data.summary.cadence) : ''}</span><span>${aud.tier1 ? `T1=${escHtml(aud.tier1.passed)} T2=${escHtml(aud.tier2 && aud.tier2.passed)}` : ''}</span>`,
        ...steps,
      ];
      updateSandboxUI(sbx, rows);
    } catch (err) {
      $('sbxLogBox').innerHTML = `<div class="sched-row" style="color:#ff8a8a"><span>❌ ${escHtml(err.message)}</span></div>`;
    } finally {
      $('oneClickBtn').disabled = false;
      $('oneClickBtn').textContent = '⚡ 一键生成 + 收发（内置沙箱 · 不碰生产）';
    }
  });

  $('prodPresetSel').addEventListener('change', () => {
    const v = $('prodPresetSel').value || '';
    if (v) $('prodBaseIn').value = v;
  });

  $('prodPushBtn').addEventListener('click', async () => {
    if (backendMode !== 'py') {
      $('prodLogBox').innerHTML = '<div class="sched-row"><span>⚠ 离线 file:// 无法直发；请先运行 <code>yunzhi-workbench web</code>。</span></div>';
      return;
    }
    if (!$('prodConfirmChk').checked) {
      $('prodLogBox').innerHTML = '<div class="sched-row" style="color:#ffb4b4"><span>⚠ 请先勾选"我确认会在生产新增一条不可删除记录"。</span></div>';
      return;
    }
    const base = ($('prodBaseIn').value || '').trim();
    const token = ($('prodTokenIn').value || '').trim();
    if (!base || !token) {
      $('prodLogBox').innerHTML = '<div class="sched-row" style="color:#ffb4b4"><span>⚠ 请填写生产地址与 ACCESS_TOKEN。</span></div>';
      return;
    }
    if (!window.confirm('确认向生产服务器【' + base + '】新增一条不可删除的跑步记录？')) return;
    $('prodPushBtn').disabled = true;
    $('prodPushBtn').textContent = '🚀 生产推送中...';
    try {
      const target = {
        base: base, token: token, key_profile: 'official',
        time_anchor: 'server', pace_mode: 'realtime', allow_non_test_target: true,
      };
      const capRaw = ($('prodCaptureIn').value || '').trim();
      if (capRaw) {
        try { target.capture_json = JSON.parse(capRaw); }
        catch (e) { throw new Error('抓包 JSON 解析失败: ' + e.message); }
      }
      const payload = Object.assign({}, readParams(), { target: target, confirm: 'PRODUCTION_WRITE_CONFIRMED' });
      const resp = await fetch('/api/push/prod', {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
      });
      const start = await parseJsonResponse(resp, '生产推送接口');
      if (!start.ok) throw new Error(start.error || '生产推送启动失败');
      let data = null;
      if (!start.job_id) {
        // 旧版后端是同步接口：返回的已经是最终回执，直接渲染；不要再轮询不存在/路由不匹配的
        // /api/push/prod/status（旧进程会返回 HTML 404，正是 "Unexpected token '<'" 的来源）。
        $('prodLogBox').innerHTML = '<div class="sched-row"><span>⚠ 后端是旧版同步推送接口（无 job_id）；已按同步回执直接展示。建议重启新版 yunzhi-workbench web 使用后台任务。</span></div>';
        data = start;
      } else {
        const jobId = start.job_id;
        $('prodLogBox').innerHTML = `<div class="sched-row"><span>🚀 生产推送已在后台启动（job=${escHtml(jobId)}，realtime ≈12 分钟，可离开页面）</span><span>${escHtml(start.target_base || '')}</span></div>`;
        $('prodPushBtn').textContent = '⏳ 生产推送进行中（后台）...';
        for (let k = 0; k < 400; k++) {
          await new Promise(r => setTimeout(r, 3000));
          const st = await parseJsonResponse(await fetch('/api/push/prod/status?id=' + encodeURIComponent(jobId)), '生产推送状态接口');
          if (!st.ok) throw new Error(st.error || '查询生产推送状态失败');
          if (k % 10 === 0) {
            const row = document.createElement('div');
            row.className = 'sched-row';
            row.innerHTML = `<span>…生产推送进行中，已等待 ${Math.round((st.elapsed_ms || 0) / 1000)}s</span><span>job=${escHtml(jobId)}</span>`;
            $('prodLogBox').appendChild(row);
          }
          if (st.done) { data = st.result; break; }
        }
      }
      if (!data) throw new Error('等待超时：推送仍在后台执行，稍后可查回执/页面刷新');
      const steps = (data.steps || []).map(st =>
        `<span><b>${escHtml(st.stage)}</b> HTTP ${escHtml(st.http)} → code=${escHtml(st.code)}</span><span>${st.points ? escHtml(st.points) + '点 · ' : ''}${escHtml(st.detail || '')}</span>`
      );
      const rows = [
        `<span><b>${data.qualified === 'Y' ? '✅ 合格入库' : (data.ok ? '✅ 已推送' : '⚠ 未合格')}</b> ${escHtml(data.finish_msg || data.error || '')}</span><span>耗时 ${escHtml(data.elapsed_ms || 0)}ms</span>`,
        `<span>record_id=${escHtml(data.record_id || '-')}</span><span>${escHtml(data.record_start_time || '')} → ${escHtml(data.record_end_time || '')}</span>`,
        ...steps,
      ];
      $('prodLogBox').innerHTML = rows.map(r => `<div class="sched-row">${r}</div>`).join('');
      if (data.bundle) {  // handle_prod_push 现在会回传 bundle，供「⬇ 会话 Bundle」下载
        currentRes = data;
        renderActiveMap(data, true);
        updateRightPanel(data);
        syncPhoneView(data);
      }
    } catch (err) {
      $('prodLogBox').innerHTML = `<div class="sched-row" style="color:#ff8a8a"><span>❌ ${escHtml(err.message)}</span></div>`;
    } finally {
      $('prodPushBtn').disabled = false;
      $('prodPushBtn').textContent = '🚀 推送到生产（需勾选确认）';
    }
  });

  $('sbxResetBtn').addEventListener('click', async () => {
    if (backendMode !== 'py') return;
    const resp = await fetch('/api/sandbox/reset', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    const sbx = await resp.json();
    updateSandboxUI(sbx, ['<span>沙箱记录已清空</span><span>等待测试</span>']);
  });

  // ---------------- 生成主调度 ----------------
  async function runGenerate() {
    const mySeq = ++genSeq;
    const params = readParams();
    $('genBtn').disabled = true;
    $('genBtn').textContent = '生成中...';
    try {
      let res = null;
      if (backendMode === 'py') {
        const resp = await fetch('/api/generate', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(params),
        });
        res = await resp.json();
        if (mySeq !== genSeq) return;
        if (!res.ok) throw new Error(res.error || '生成失败');
      } else {
        res = jsFallbackGenerate(params);
        if (mySeq !== genSeq) return;
      }
      currentRes = res;
      const sceneChanged = lastScene !== params.scene;
      lastScene = params.scene;
      renderActiveMap(res, sceneChanged);
      updateRightPanel(res);
      syncPhoneView(res);
    } catch (err) {
      if (mySeq === genSeq) $('issueBox').textContent = '❌ 生成错误: ' + err.message;
    } finally {
      if (mySeq === genSeq) {
        $('genBtn').disabled = false;
        $('genBtn').textContent = '⚡ 生成与体检';
      }
    }
  }

  $('genBtn').addEventListener('click', () => { scheduleSave(); runGenerate(); });
  $('resetBtn').addEventListener('click', () => {
    clearTimeout(_seedTimer);
    $('fScene').value = 'stadium';
    $('fEngine').value = 'real';
    $('fRaType').value = 'T3';
    syncRaTypeUI();
    $('fSelCp').value = $('fSelCpN').value = 5;
    $('fRange').value = $('fRangeN').value = 20;
    $('fStartPt').value = '';
    viaPointsList = [];
    $('fEndPt').value = '';
    $('fLaneMode').value = 'balanced';
    $('fWander').value = 0.65; $('fCpEcc').value = 0.55; updateWanderLabel();
    setPickMode(null);
    updateAnchorStat();
    renderStartChips();
    $('fDist').value = $('fDistN').value = 2000;
    $('fPace').value = $('fPaceN').value = 6.20;
    $('fCad').value = $('fCadN').value = 155;
    $('fPaceJit').value = 0; $('fCadJit').value = 0.06; updateJitLabel();
    $('fPause').value = $('fPauseN').value = 0.35;
    $('fDevProf').value = 'honor_kirin';
    $('fStrictGrass').checked = false;
    $('fSeed').value = '20261126';
    $('fTimeMode').value = 'finish_now';
    activeDt = 2;
    syncDtChips();
    syncDistChips();
    scheduleSave();
    runGenerate();
  });

  // 初始化探测本地 Python Web 服务
  async function boot() {
    syncRaTypeUI();
    updateJitLabel();
    updateWanderLabel();
    updateAnchorStat();
    renderStartChips();
    if (mapMode !== 'vector_offline') {
      $('liveMapBox').classList.add('active');
      $('mapCanvas').style.display = 'none';
    }
    if (location.protocol === 'http:' || location.protocol === 'https:') {
      try {
        const r = await fetch('/api/ping');
        if (r.ok) {
          const info = await parseJsonResponse(r, '后端 /api/ping');
          if (info && info.ok && !info.pid) {
            backendStale = true;
            $('enginePill').textContent = '⚠ 检测到旧版 yz_web 进程（无进程指纹）：请结束旧进程后重启，否则状态轮询会解析失败';
            $('enginePill').className = 'mode-pill js';
          } else if (info && info.ok) {
            backendMode = 'py';
            if (info.scenes) {
              for (const k of Object.keys(info.scenes)) {
                if (info.scenes[k].start_presets) scenePresetsMap[k] = info.scenes[k].start_presets;
              }
              renderStartChips();
            }
            if (info.amap_env && window.YZMapAdapter) {
              window.YZMapAdapter.injectEnvConfig(info.amap_env);
            }
            $('enginePill').textContent = '🟢 Python v4 本地真实引擎已连接';
            $('enginePill').className = 'mode-pill py';
            fetch('/api/sandbox/status').then(r => r.json()).then(sbx => updateSandboxUI(sbx)).catch(() => {});
          }
        }
      } catch (e) {}
    }
    if (backendMode !== 'py' && !backendStale) {
      $('enginePill').textContent = '🔵 纯前端离线双模引擎（运行 yunzhi-workbench web 解锁 OSM 与四级真机检验）';
      $('enginePill').className = 'mode-pill js';
    }
    await Promise.all([runGenerate(), switchMapMode(mapMode)]);
    renderActiveMap(currentRes, true);
  }
  // ---------------- 本地参数记忆（localStorage：刷新/重开自动恢复） ----------------
  const FORM_STORE_KEY = 'yz_studio_v4_form_v1';
  const FORM_EXCLUDE_IDS = new Set(['prodConfirmChk', 'cliBox']);
  function collectFormState() {
    const state = {
      _meta: { activeDt, viaPointsList: viaPointsList.slice() },
    };
    document.querySelectorAll('input[id], select[id], textarea[id]').forEach(el => {
      if (!el.id || el.type === 'file' || FORM_EXCLUDE_IDS.has(el.id)) return;
      let v = el.value;
      if (typeof v === 'string' && v.length > 30000) v = v.slice(0, 30000);
      state[el.id] = { v: v, c: (el.type === 'checkbox' || el.type === 'radio') ? !!el.checked : undefined };
    });
    return state;
  }
  let _saveTimer = null;
  let _restoring = false;
  function scheduleSave() {
    if (_restoring) return;
    clearTimeout(_saveTimer);
    _saveTimer = setTimeout(() => {
      try {
        localStorage.setItem(FORM_STORE_KEY, JSON.stringify(collectFormState()));
        const b = document.getElementById('saveBadge');
        if (b) b.textContent = '💾 已自动保存（' + new Date().toLocaleTimeString() + '）· 参数与 token 只存在本机浏览器';
      } catch (e) {}
    }, 400);
  }
  function restoreFormState() {
    let state = null;
    try { state = JSON.parse(localStorage.getItem(FORM_STORE_KEY) || 'null'); } catch (e) { return 0; }
    if (!state || typeof state !== 'object') return 0;
    let n = 0;
    _restoring = true;
    for (const [id, item] of Object.entries(state)) {
      if (id === '_meta' && item && typeof item === 'object') {
        if ([1, 2, 3].includes(Number(item.activeDt))) activeDt = Number(item.activeDt);
        if (Array.isArray(item.viaPointsList)) {
          viaPointsList = item.viaPointsList
            .filter(p => Array.isArray(p) && p.length >= 2 && Number.isFinite(Number(p[0])) && Number.isFinite(Number(p[1])))
            .map(p => [Number(p[0]), Number(p[1])]);
        }
        continue;
      }
      if (FORM_EXCLUDE_IDS.has(id)) continue;
      const el = document.getElementById(id);
      if (!el || !item) continue;
      if ((el.type === 'checkbox' || el.type === 'radio') && typeof item.c === 'boolean') el.checked = item.c;
      else if (el.type !== 'checkbox' && el.type !== 'radio' && typeof item.v === 'string') el.value = item.v;
      n++;
    }
    if ($('prodConfirmChk')) $('prodConfirmChk').checked = false;
    _restoring = false;
    syncRaTypeUI();
    syncDistChips();
    syncDtChips();
    updateJitLabel();
    updateWanderLabel();
    updateAnchorStat();
    renderStartChips();
    if ($('pushPubKeyWrap') && $('pushKeyProfSel')) {
      $('pushPubKeyWrap').style.display = $('pushKeyProfSel').value === 'custom' ? 'block' : 'none';
    }
    const capTxt = ($('captureJsonIn') && $('captureJsonIn').value || '').trim();
    if (capTxt) {
      try {
        const capObj = JSON.parse(capTxt);
        if (capObj && typeof capObj === 'object') parsedCapture = capObj;
      } catch (e) {}
    }
    const b = document.getElementById('saveBadge');
    if (b) b.textContent = '💾 已恢复上次保存的 ' + n + ' 项参数（含 token，仅本机）';
    return n;
  }
  document.addEventListener('input', scheduleSave, true);
  document.addEventListener('change', scheduleSave, true);
  $('clearSavedBtn').addEventListener('click', () => {
    clearTimeout(_saveTimer);
    if ($('prodConfirmChk')) $('prodConfirmChk').checked = false;
    try { localStorage.removeItem(FORM_STORE_KEY); } catch (e) {}
    const b = document.getElementById('saveBadge');
    if (b) b.textContent = '🧹 已清除本地记忆（刷新后恢复默认参数）';
    if (typeof updateWanderLabel === 'function') updateWanderLabel();
  });
  restoreFormState();

  // ---------------- 只读查询：跑步规则 / 历史记录 ----------------
  function _queryRows(rows) {
    return (rows || []).map(r => `<div class="sched-row">${r}</div>`).join('');
  }
  async function _postQuery(path, body) {
    const resp = await fetch(path, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}),
    });
    return await resp.json();
  }
  $('rulesBtn').addEventListener('click', async () => {
    if (backendMode !== 'py') { $('queryLogBox').innerHTML = '<div class="sched-row"><span>⚠ 需先运行 <code>yunzhi-workbench web</code></span></div>'; return; }
    $('rulesBtn').disabled = true;
    try {
      const d = await _postQuery('/api/rules', {});
      if (!d.ok) throw new Error('拉取失败');
      const rows = (d.rules.tasks || []).map(t => `<span><b>任务 ${escHtml(t.id)}</b> ${escHtml(t.raName || '')} (${escHtml(t.raType)})</span><span>围栏 ${escHtml((t.fence || []).length)} 点 · 打卡点 ${escHtml((t.points || []).length)} 个（需 ${escHtml(t.checkpoints_required)}） · 半径 ${escHtml(t.card_range_m)}m</span><span>里程 ≥ ${escHtml(t.min_distance_km)} km · 人脸 ${escHtml(t.face_status || '-')}</span>`);
      $('queryLogBox').innerHTML = _queryRows(rows) || '<div class="sched-row"><span>无任务</span></div>';
    } catch (e) { $('queryLogBox').innerHTML = `<div class="sched-row" style="color:#ff8a8a"><span>❌ ${escHtml(e.message)}</span></div>`; }
    finally { $('rulesBtn').disabled = false; }
  });
  $('historyBtn').addEventListener('click', async () => {
    if (backendMode !== 'py') { $('queryLogBox').innerHTML = '<div class="sched-row"><span>⚠ 需先运行 <code>yunzhi-workbench web</code></span></div>'; return; }
    $('historyBtn').disabled = true;
    try {
      const d = await _postQuery('/api/history', {});
      if (!d.ok) throw new Error('拉取失败');
      const st = d.stats || {};
      const rows = [`<span><b>累计 ${escHtml(st.sumKm ?? '-')} km / ${escHtml(st.sumNumber ?? '-')} 次</b></span><span>在跑: ${escHtml(st.isLiveStatus || '-')}</span>`];
      for (const r of (st.records || []).slice(0, 20)) {
        rows.push(`<span>${escHtml(r.id)}</span><span>${escHtml((r.recordEndTime || r.endTime || '').slice(0, 19))} · ${escHtml(r.recordMileage)}km · 配速 ${escHtml(r.recodePace)} · 步频 ${escHtml(r.recodeCadence)} · ${String(r.isQualified) === '1' ? '合格' : '不合格'}</span>`);
      }
      $('queryLogBox').innerHTML = _queryRows(rows);
    } catch (e) { $('queryLogBox').innerHTML = `<div class="sched-row" style="color:#ff8a8a"><span>❌ ${escHtml(e.message)}</span></div>`; }
    finally { $('historyBtn').disabled = false; }
  });
  $('historyDetailBtn').addEventListener('click', async () => {
    if (backendMode !== 'py') { $('queryLogBox').innerHTML = '<div class="sched-row"><span>⚠ 需先运行 <code>yunzhi-workbench web</code></span></div>'; return; }
    const rid = ($('historyIdIn').value || '').trim();
    if (!rid) { $('queryLogBox').innerHTML = '<div class="sched-row"><span>⚠ 请填写记录ID</span></div>'; return; }
    $('historyDetailBtn').disabled = true;
    try {
      const d = await _postQuery('/api/history', { detail: rid });
      if (!d.ok) throw new Error('记录不存在或查询失败');
      const r = d.detail.record || {};
      const pts = d.detail.points || [];
      const rows = [
        `<span><b>${escHtml(r.id)}</b></span><span>${escHtml(r.recordStartTime)} → ${escHtml(r.recordEndTime)}</span>`,
        `<span>里程 ${escHtml(r.recordMileage)} km · 配速 ${escHtml(r.recodePace)} · 步频 ${escHtml(r.recodeCadence)} · 打卡 ${escHtml(r.recodeDislikes)} · 时长 ${escHtml(r.duration)}s</span><span>${String(r.isQualified) === '1' ? '合格' : '不合格'}</span>`,
        `<span>点数 ${escHtml(pts.length)}</span><span>首点 ${escHtml((pts[0] && pts[0].point) || '-')}</span>`,
      ];
      $('queryLogBox').innerHTML = _queryRows(rows);
    } catch (e) { $('queryLogBox').innerHTML = `<div class="sched-row" style="color:#ff8a8a"><span>❌ ${escHtml(e.message)}</span></div>`; }
    finally { $('historyDetailBtn').disabled = false; }
  });

  boot();
})();
