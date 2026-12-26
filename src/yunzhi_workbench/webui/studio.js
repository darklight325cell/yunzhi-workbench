/* Yunzhi Workbench — Studio Main Controller (studio.js) */
(function () {
  'use strict';

  var U = window.YZShared;
  var S = window.YZStudio;
  var API = S.api;
  var $ = function (id) { return document.getElementById(id); };

  // ---------------- State ----------------
  var backendMode = 'js';
  var backendStale = false;
  var currentRes = null;
  var lastScene = null;
  var genSeq = 0;
  var mapMode = (function () {
    try { return localStorage.getItem('yz_studio_map_mode') || 'amap_vec'; } catch (e) { return 'amap_vec'; }
  })();
  var studioMap = null;
  var pickTargetMode = null; // null | 'start' | 'via' | 'end'
  var viaPointsList = [];
  var scenePresetsMap = JSON.parse(JSON.stringify(S.SCENE_START_PRESETS));
  var activeDt = 2;
  var parsedCapture = null;
  var prodProgressTimer = null;
  var prodCaptureTimer = null;
  var FORM_STORE_KEY = 'yz_studio_v4_form_v1';
  var FORM_EXCLUDE_IDS = { prodConfirmChk: true, cliBox: true };
  var _seedTimer = null;
  var _saveTimer = null;
  var _restoring = false;

  // ---------------- Telemetry Charts ----------------
  var paceChart = S.createTelemetryChart($('paceChart'), {
    lo: 4.0, hi: 12.0,
    colorFn: S.paceColor,
    fillColor: 'rgba(59, 130, 246, 0.12)',
    readoutEl: $('paceReadout'),
    defaultLabel: '悬停查看逐点 (min/km)',
    formatVal: function (v) { return Number(v).toFixed(2) + ' min/km'; },
  });

  var cadChart = S.createTelemetryChart($('cadChart'), {
    lo: 95, hi: 195,
    colorFn: function (c) { return c < 135 ? '#10b981' : '#3b82f6'; },
    fillColor: 'rgba(16, 185, 129, 0.12)',
    readoutEl: $('cadReadout'),
    defaultLabel: '悬停查看逐点 (spm)',
    formatVal: function (v) { return Math.round(v) + ' spm'; },
  });

  // ---------------- Offline Vector Map Controller ----------------
  var vectorMap = S.createVectorMapController({
    canvasEl: $('mapCanvas'),
    hoverTipEl: $('hoverTip'),
    getState: function () {
      return {
        currentRes: currentRes,
        showFence: $('lFence').checked,
        showObs: $('lObs').checked,
        viaPointsList: viaPointsList,
        pickTargetMode: pickTargetMode,
      };
    },
    onPick: function (lon, lat, meta) { applyMapPick(lon, lat, meta); },
    onRemoveVia: function (idx) { removeViaPoint(idx); },
  });

  // ---------------- Theme Toggle ----------------
  U.initThemeToggle($('themeBtn'), function () {
    if (mapMode === 'vector_offline') vectorMap.draw();
    paceChart.render();
    cadChart.render();
  });

  // ---------------- Right Inspector 4-Tab Switcher ----------------
  function switchInspectorTab(panelId) {
    document.querySelectorAll('.insp-tab').forEach(function (btn) {
      var active = btn.dataset.insp === panelId;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    document.querySelectorAll('.insp-panel').forEach(function (p) {
      p.classList.toggle('active', p.id === panelId);
    });
    if (panelId === 'panelDiag') {
      requestAnimationFrame(function () {
        paceChart.render();
        cadChart.render();
      });
    }
  }

  document.querySelectorAll('.insp-tab').forEach(function (btn) {
    btn.addEventListener('click', function () { switchInspectorTab(btn.dataset.insp); });
  });

  // ---------------- Engine Pill Helper ----------------
  function setEnginePill(cls, text) {
    var pill = $('enginePill');
    pill.className = 'status-pill ' + cls;
    pill.innerHTML = '<span class="status-dot"></span><span>' + U.escHtml(text) + '</span>';
  }

  // ---------------- Anchors / Start / Via / End ----------------
  function renderStartChips() {
    var sc = $('fScene').value;
    var list = scenePresetsMap[sc] || S.SCENE_START_PRESETS.stadium;
    var box = $('startChips');
    box.innerHTML = '';
    var curVal = $('fStartPt').value.trim();
    var parsedCur = S.parseStartPt(curVal);
    list.forEach(function (item) {
      var b = document.createElement('button');
      b.type = 'button';
      var active = (!item.point && !curVal) || (item.point && parsedCur &&
        Math.hypot(parsedCur[0] - item.point[0], parsedCur[1] - item.point[1]) < 1e-4);
      b.className = 'chip chip-xs' + (active ? ' active' : '');
      b.textContent = item.label;
      b.addEventListener('click', function () {
        $('fStartPt').value = item.point ? (item.point[0].toFixed(6) + ',' + item.point[1].toFixed(6)) : '';
        renderStartChips();
        scheduleSave();
        runGenerate();
      });
      box.appendChild(b);
    });
  }

  function renderViaTags() {
    var box = $('viaTagsBox');
    if (!viaPointsList.length) {
      box.hidden = true;
      box.innerHTML = '';
      return;
    }
    box.hidden = false;
    box.innerHTML = '';
    viaPointsList.forEach(function (vp, idx) {
      var tag = document.createElement('span');
      tag.className = 'via-tag';
      tag.innerHTML = '<span>途' + (idx + 1) + ' ' + vp[0].toFixed(4) + ',' + vp[1].toFixed(4) + '</span>' +
        '<button type="button" title="移除此途经点" aria-label="移除途经点' + (idx + 1) + '">&times;</button>';
      tag.querySelector('button').addEventListener('click', function () { removeViaPoint(idx); });
      box.appendChild(tag);
    });
  }

  function removeViaPoint(idx) {
    if (idx < 0 || idx >= viaPointsList.length) return;
    viaPointsList.splice(idx, 1);
    updateAnchorStat();
    scheduleSave();
    runGenerate();
  }

  function updateAnchorStat() {
    var endTxt = ($('fEndPt').value || '').trim() ? '已固定' : '自动偏离';
    $('viaEndStat').textContent = '途经点: ' + viaPointsList.length + ' 个 · 终点: ' + endTxt + '（Shift+点=改起点，Alt+点=加途经）';
    renderViaTags();
  }

  function setPickMode(mode) {
    pickTargetMode = mode || null;
    $('pickStartBtn').classList.toggle('active', pickTargetMode === 'start');
    $('pickViaBtn').classList.toggle('active', pickTargetMode === 'via');
    $('pickEndBtn').classList.toggle('active', pickTargetMode === 'end');
    $('pickStartBtn').textContent = pickTargetMode === 'start' ? '点选中' : '起点';
    $('pickViaBtn').textContent = pickTargetMode === 'via' ? '点选中' : '途经';
    $('pickEndBtn').textContent = pickTargetMode === 'end' ? '点选中' : '终点';
    $('mapCanvas').classList.toggle('pick-mode', !!pickTargetMode);

    var banner = $('pickBanner');
    if (pickTargetMode) {
      var label = pickTargetMode === 'via' ? '途经点' : (pickTargetMode === 'end' ? '终点' : '起点');
      $('pickBannerText').textContent = '正在点选' + label + ' — 点击地图设置位置，按 Esc 取消';
      banner.hidden = false;
    } else {
      banner.hidden = true;
    }
    if (studioMap) studioMap.setPickMode(!!pickTargetMode);
  }

  function applyMapPick(lon, lat, meta) {
    var mode = (meta && meta.forceMode) ? meta.forceMode
      : ((meta && meta.altKey) ? 'via' : ((meta && meta.shiftKey) ? 'start' : (pickTargetMode || 'start')));
    if (mode === 'via') {
      viaPointsList.push([+lon.toFixed(6), +lat.toFixed(6)]);
      updateAnchorStat();
      scheduleSave();
      runGenerate();
      return;
    }
    if (mode === 'end') {
      $('fEndPt').value = lon.toFixed(6) + ',' + lat.toFixed(6);
      setPickMode(null);
      updateAnchorStat();
      scheduleSave();
      runGenerate();
      return;
    }
    $('fStartPt').value = lon.toFixed(6) + ',' + lat.toFixed(6);
    if (!meta || meta.forceMode !== 'start') setPickMode(null);
    renderStartChips();
    scheduleSave();
    runGenerate();
  }

  $('pickStartBtn').addEventListener('click', function () { setPickMode(pickTargetMode === 'start' ? null : 'start'); });
  $('pickViaBtn').addEventListener('click', function () { setPickMode(pickTargetMode === 'via' ? null : 'via'); });
  $('pickEndBtn').addEventListener('click', function () { setPickMode(pickTargetMode === 'end' ? null : 'end'); });
  $('pickCancelBtn').addEventListener('click', function () { setPickMode(null); });
  $('clrStartBtn').addEventListener('click', function () {
    $('fStartPt').value = '';
    setPickMode(null);
    renderStartChips();
    scheduleSave();
    runGenerate();
  });
  $('clrAnchorsBtn').addEventListener('click', function () {
    viaPointsList = [];
    $('fEndPt').value = '';
    setPickMode(null);
    updateAnchorStat();
    scheduleSave();
    runGenerate();
  });

  window.addEventListener('keydown', function (e) {
    if (e.key === 'Escape' && pickTargetMode) setPickMode(null);
  });

  // ---------------- Parameter Sync ----------------
  function syncRaTypeUI() {
    var isT3 = $('fRaType').value === 'T3';
    $('fSelCp').disabled = !isT3;
    $('fSelCpN').disabled = !isT3;
    $('selCpWrap').classList.toggle('is-dimmed', !isT3);
  }

  function updateWanderLabel() {
    $('wanderDisp').textContent = Math.round($('fWander').value * 100) + '% / ' + Math.round($('fCpEcc').value * 100) + '%';
  }

  function updateJitLabel() {
    $('jitDisp').textContent = Math.round($('fPaceJit').value * 100) + '% / ' + Math.round($('fCadJit').value * 100) + '%';
  }

  function syncDistChips() {
    var v = Number($('fDistN').value);
    document.querySelectorAll('#distChips .chip').forEach(function (b) {
      b.classList.toggle('active', Number(b.dataset.dist) === v);
    });
  }

  function syncDtChips() {
    document.querySelectorAll('#dtChips .seg-btn').forEach(function (b) {
      b.classList.toggle('active', Number(b.dataset.dt) === activeDt);
    });
  }

  var PAIRS = [
    ['fSelCp', 'fSelCpN'], ['fRange', 'fRangeN'], ['fDist', 'fDistN'],
    ['fPace', 'fPaceN'], ['fCad', 'fCadN'], ['fPause', 'fPauseN'],
  ];
  PAIRS.forEach(function (pair) {
    var rEl = $(pair[0]), nEl = $(pair[1]);
    rEl.addEventListener('input', function () {
      nEl.value = rEl.value;
      U.syncRangeFill(rEl);
      syncDistChips();
    });
    rEl.addEventListener('change', function () { runGenerate(); });
    nEl.addEventListener('change', function () {
      rEl.value = nEl.value;
      U.syncRangeFill(rEl);
      syncDistChips();
      runGenerate();
    });
  });

  ['fWander', 'fCpEcc', 'fPaceJit', 'fCadJit'].forEach(function (id) {
    $(id).addEventListener('input', function () {
      U.syncRangeFill(this);
      updateWanderLabel();
      updateJitLabel();
    });
    $(id).addEventListener('change', function () { runGenerate(); });
  });

  document.querySelectorAll('#distChips .chip').forEach(function (btn) {
    btn.addEventListener('click', function () {
      $('fDist').value = $('fDistN').value = btn.dataset.dist;
      U.syncRangeFill($('fDist'));
      syncDistChips();
      scheduleSave();
      runGenerate();
    });
  });

  document.querySelectorAll('#dtChips .seg-btn').forEach(function (btn) {
    btn.addEventListener('click', function () {
      activeDt = Number(btn.dataset.dt);
      syncDtChips();
      scheduleSave();
      runGenerate();
    });
  });

  $('fStartPt').addEventListener('change', function () { renderStartChips(); scheduleSave(); runGenerate(); });
  $('fEndPt').addEventListener('change', function () { updateAnchorStat(); scheduleSave(); runGenerate(); });
  $('fLaneMode').addEventListener('change', function () { runGenerate(); });
  $('fEngine').addEventListener('change', function () { runGenerate(); });
  $('fRaType').addEventListener('change', function () { syncRaTypeUI(); runGenerate(); });
  $('fDevProf').addEventListener('change', function () { runGenerate(); });
  $('fStrictGrass').addEventListener('change', function () { runGenerate(); });
  $('fTimeMode').addEventListener('change', function () { runGenerate(); });
  $('fStartTime').addEventListener('change', function () {
    if ($('fTimeMode').value !== 'custom') $('fTimeMode').value = 'custom';
    runGenerate();
  });
  $('syncNowBtn').addEventListener('click', function () {
    var nowEp = Math.floor(Date.now() / 1000);
    if ($('fTimeMode').value === 'custom') $('fStartTime').value = U.fmtEpInput(nowEp);
    runGenerate();
  });

  $('fSeed').addEventListener('input', function () {
    clearTimeout(_seedTimer);
    _seedTimer = setTimeout(function () { scheduleSave(); runGenerate(); }, 300);
  });
  $('fSeed').addEventListener('change', function () { clearTimeout(_seedTimer); scheduleSave(); runGenerate(); });
  $('fSeed').addEventListener('keydown', function (e) {
    if (e.key === 'Enter') { e.preventDefault(); clearTimeout(_seedTimer); scheduleSave(); runGenerate(); }
  });
  $('randSeedBtn').addEventListener('click', function () {
    clearTimeout(_seedTimer);
    $('fSeed').value = String(1 + ((Math.random() * 999999998) | 0));
    scheduleSave();
    runGenerate();
  });

  $('fScene').addEventListener('change', function () {
    var isOsm = $('fScene').value === 'campus_osm';
    $('fRange').value = $('fRangeN').value = isOsm ? 25 : 20;
    $('fSelCp').value = $('fSelCpN').value = isOsm ? 4 : 5;
    U.syncRangeFill($('fRange'));
    U.syncRangeFill($('fSelCp'));
    $('fStartPt').value = '';
    viaPointsList = [];
    $('fEndPt').value = '';
    setPickMode(null);
    updateAnchorStat();
    renderStartChips();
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

  // ---------------- Map Adapter Integration ----------------
  function renderActiveMap(res, forceFit) {
    if (!res) return;
    var isLive = mapMode !== 'vector_offline' && studioMap;
    $('liveMapBox').classList.toggle('active', !!isLive);
    $('mapCanvas').style.display = isLive ? 'none' : 'block';
    if (isLive) {
      studioMap.setData(res, {
        fit: !!forceFit,
        showFence: $('lFence').checked,
        showObs: $('lObs').checked,
      });
    } else {
      if (forceFit) vectorMap.fit();
      else vectorMap.draw();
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
        onPickStart: function (lon, lat, meta) { applyMapPick(lon, lat, meta); },
        onRemoveVia: function (vIdx) { removeViaPoint(vIdx); },
        onHoverPoint: function (best, ptXY) {
          var tip = $('hoverTip');
          if (!best || !ptXY) { tip.style.display = 'none'; return; }
          var r = best.raw;
          var box = $('mapPane').getBoundingClientRect();
          tip.style.display = 'block';
          tip.style.left = Math.min(box.width - 210, ptXY.x + 14) + 'px';
          tip.style.top = Math.max(8, ptXY.y - 46) + 'px';
          tip.innerHTML =
            (best.idx === 0 ? '可拖拽起点<br>' : '') +
            '#' + (best.idx + 1) + ' · t=' + U.escHtml(r[2]) + 's · ' + U.escHtml(U.fmtEpLocal(r[6]).slice(11)) +
            '<br>配速 ' + Number(r[3]).toFixed(2) + "' · 步频 " + U.escHtml(r[7] == null ? '--' : r[7]) +
            '<br>里程 ' + Number(r[4]).toFixed(2) + 'm (f32)';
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
          function () { switchMapMode('amap_jsapi'); },
          function () { switchMapMode('amap_vec'); }
        );
        return;
      }
      var msg = '真实地图资源暂不可达，已自动回退离线矢量画布';
      $('issueBox').className = 'issue-banner warn';
      $('issueBox').textContent = msg + (err && err.message ? '：' + err.message : '');
      U.toast(msg, 'warn', 3200);
      mapMode = 'vector_offline';
      $('mapEngineSel').value = 'vector_offline';
      renderActiveMap(currentRes, true);
      if (currentRes) syncPhoneView(currentRes, false);
    }
  }

  $('mapEngineSel').addEventListener('change', function () { switchMapMode($('mapEngineSel').value); });
  $('amapKeyBtn').addEventListener('click', function () {
    if (window.YZMapAdapter) window.YZMapAdapter.openKeyModal(function () { switchMapMode('amap_jsapi'); });
  });
  $('fitViewBtn').addEventListener('click', function () {
    if (mapMode !== 'vector_offline' && studioMap) studioMap.fitBounds();
    else vectorMap.fit();
  });
  $('lFence').addEventListener('change', function () { renderActiveMap(currentRes, false); });
  $('lObs').addEventListener('change', function () { renderActiveMap(currentRes, false); });
  window.addEventListener('resize', function () {
    if (mapMode !== 'vector_offline' && studioMap) studioMap.resize();
    else vectorMap.draw();
  });

  // ---------------- Right Panel Rendering ----------------
  function updateRightPanel(res) {
    var s = res.summary;
    $('kDist').textContent = s.distance_km.toFixed(2) + ' km';
    $('kPace').textContent = s.pace.toFixed(2) + "'";
    $('kDur').textContent = U.fmtDur(s.duration_s);
    $('kCad').textContent = s.cadence + ' spm';
    $('kPause').textContent = s.pause_seconds + 's';
    $('kSeed').textContent = 'seed ' + res.seed;
    $('fSeed').title = '当前生效随机种子: ' + res.seed;
    $('manifoldTag').textContent = s.manifold;

    var v = res.validation;
    var t1 = v.tier1, t2 = v.tier2, t3 = v.tier3_metrics || {};
    var setCard = function (cId, bId, vId, sId, ok, bTxt, vTxt, sTxt) {
      $(cId).className = 'tier-card ' + (ok ? 'ok' : 'bad');
      $(bId).textContent = bTxt;
      $(vId).textContent = vTxt;
      $(sId).textContent = sTxt;
    };
    setCard('cT1', 'bT1', 'vT1', 'sT1', t1.passed, t1.passed ? 'PASS' : 'FAIL',
      '格点 ' + Math.round((t1.speed_lattice_ratio || 0) * 100) + '%',
      'f32=' + Math.round((t1.f32_ratio || 0) * 100) + '% | durGap=' + (t1.dur_gap_s == null ? 2 : t1.dur_gap_s) + 's');
    setCard('cT2', 'bT2', 'vT2', 'sT2', t2.passed, t2.passed ? 'PASS' : 'FAIL',
      '核心斜穿 ' + (t2.deep_infield_hits == null ? 0 : t2.deep_infield_hits) + ' 段',
      '边缘=' + (t2.infield_hits == null ? 0 : t2.infield_hits) + ' 段 | maxV=' + (t2.max_v_mps == null ? '--' : t2.max_v_mps) + 'm/s');
    var t3Ok = (t3.walk_frac == null ? 0 : t3.walk_frac) >= 0.02 || (t3.seg400_std == null ? 0 : t3.seg400_std) >= 0.15;
    setCard('cT3', 'bT3', 'vT3', 'sT3', t3Ok, t3Ok ? '自然' : '偏紧',
      '慢走 ' + Math.round((t3.walk_frac || 0) * 100) + '%',
      '400m std=' + (t3.seg400_std == null ? '--' : t3.seg400_std) + ' | ts2=' + (t3.ts2_ratio == null ? '--' : t3.ts2_ratio));
    setCard('cT4', 'bT4', 'vT4', 'sT4', true, '特征',
      'LF/HF=' + (t3.lf_hf_ratio == null ? '--' : t3.lf_hf_ratio),
      '圈数=' + (t3.laps == null ? '--' : t3.laps) + ' | ' + s.n + '点');

    var allPass = !!(t1.passed && t2.passed);
    $('diagTabDot').className = 'insp-dot ' + (allPass ? 'ok' : 'bad');

    var issues = (t1.issues || []).concat(t2.issues || []);
    var ib = $('issueBox');
    if (issues.length) {
      ib.className = 'issue-banner warn';
      ib.textContent = '门禁提示：' + issues.join('；');
    } else {
      ib.className = 'issue-banner ok';
      ib.textContent = '全量通过 Tier 1 / Tier 2 门禁校验，可安全离线导出。';
    }

    if ($('fTimeMode').value !== 'custom' && s.start_time) {
      $('fStartTime').value = s.start_time.slice(0, 16).replace(' ', 'T');
    }
    var ta = res.time_alignment || {};
    var stShort = (s.start_time || '').slice(11, 19);
    var edShort = (s.end_time || '').slice(11, 19);
    $('tSpanTag').textContent = (stShort && edShort) ? (stShort + ' → ' + edShort) : '—';
    var setTB = function (id, cls, txt) { $(id).className = 'badge ' + cls; $(id).textContent = txt; };
    setTB('tWinBadge', ta.in_school_window ? 'ok' : 'warn', ta.in_school_window ? '06–22 窗口通过' : '非 06–22 窗口');
    setTB('tFutBadge', ta.has_future_ts ? 'warn' : 'ok', ta.has_future_ts ? ('超前实时 +' + ta.future_gap_s + 's') : '零未来时间戳');
    setTB('tClkBadge', ta.schedule_aligned ? 'ok' : 'warn', ta.schedule_aligned ? ('五钟同频 (' + ta.batch_count + '批)') : '待对齐');

    var spInfo = res.start_point_info || {};
    var adjParts = [];
    if (spInfo.actual) adjParts.push('起跑 [' + spInfo.actual[0] + ', ' + spInfo.actual[1] + '] (' + (spInfo.mode || 'auto') + ')');
    if (spInfo.adjusted_reason) adjParts.push(spInfo.adjusted_reason);
    if (ta.has_future_ts) adjParts.push('「此刻起跑」瞬时发包会产生超前时间戳；联网建议改用「以当前为终点倒推」。');
    $('startAdjBox').textContent = adjParts.join(' · ');

    var sched = res.dispatch_schedule || [];
    $('schedBox').innerHTML = sched.map(function (row) {
      return '<div class="sched-row"><span><b>' + U.escHtml(row.stage) + '</b> ' + U.escHtml(String(row.emit_time || '').slice(11)) + '</span>' +
        '<span>utc=' + U.escHtml(row.header_utc) + ' (+' + U.escHtml(row.offset_s) + 's' + (row.points ? ', ' + U.escHtml(row.points) + 'pt' : '') + ')</span></div>';
    }).join('');

    var pts = res.points || [];
    var times = pts.map(function (p) { return p[2]; });
    var paces = pts.map(function (p) { return p[3]; });
    var cads = pts.map(function (p) { return p[7] || s.cadence; });
    paceChart.setData(paces, times, s.pace);
    cadChart.setData(cads, times, 135);
    $('cliBox').value = res.cli_command || '';
  }

  // ---------------- Phone Replica Sync ----------------
  function buildPhoneTransfer(res) {
    var s = res.summary;
    return {
      id: 'studio_live',
      title: 'Studio ' + s.manifold + ' (seed=' + res.seed + ')',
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
    var payload = buildPhoneTransfer(res);
    try { localStorage.setItem('yz_studio_transfer', JSON.stringify(payload)); } catch (e) {}
    var fr = $('phoneFrame');
    if (fr && fr.contentWindow) {
      var targetOrigin = (location.origin && location.origin !== 'null') ? location.origin : '*';
      fr.contentWindow.postMessage({ type: 'yz_studio_transfer', payload: payload, force_fit: !!forceFit }, targetOrigin);
    }
  }

  $('phoneFrame').addEventListener('load', function () {
    if (currentRes) syncPhoneView(currentRes, true);
  });

  document.querySelectorAll('.center-tabs .tab').forEach(function (btn) {
    btn.addEventListener('click', function () {
      document.querySelectorAll('.center-tabs .tab').forEach(function (b) {
        var active = b === btn;
        b.classList.toggle('active', active);
        b.setAttribute('aria-selected', active ? 'true' : 'false');
      });
      document.querySelectorAll('.view-pane').forEach(function (p) {
        p.classList.toggle('active', p.id === btn.dataset.tab);
      });
      if (btn.dataset.tab === 'phonePane') {
        var fr = $('phoneFrame');
        if (currentRes) syncPhoneView(currentRes, true);
        if (!fr.getAttribute('src')) fr.setAttribute('src', 'index.html?from=studio');
        else requestAnimationFrame(function () { if (currentRes) syncPhoneView(currentRes, true); });
      } else {
        setTimeout(function () {
          if (mapMode !== 'vector_offline' && studioMap) studioMap.resize();
          else vectorMap.draw();
        }, 40);
      }
    });
  });

  $('openPhoneBtn').addEventListener('click', function () {
    if (currentRes) syncPhoneView(currentRes);
    window.open('index.html?from=studio', '_blank');
  });

  // ---------------- Offline Export ----------------
  $('dlGeoBtn').addEventListener('click', function () {
    if (!currentRes) return;
    U.downloadJson('route_' + currentRes.seed + '.geojson', currentRes.geojson);
    U.toast('已导出 GeoJSON', 'ok', 1800);
  });
  $('dlBundleBtn').addEventListener('click', function () {
    if (!currentRes) return;
    U.downloadJson('session_bundle_' + currentRes.seed + '.json', currentRes.bundle);
    U.toast('已导出会话 Bundle', 'ok', 1800);
  });
  $('dlUpCfgBtn').addEventListener('click', function () {
    if (!currentRes) return;
    U.downloadJson('constrained_cfg_' + currentRes.seed + '.json', currentRes.constrained_cfg);
    U.toast('已导出上游 Config', 'ok', 1800);
  });
  $('cpCliBtn').addEventListener('click', async function () {
    if (!currentRes) return;
    var ok = await U.copyToClipboard(currentRes.cli_command || '');
    U.toast(ok ? '已复制等效 CLI 命令' : '复制失败，请手动复制', ok ? 'ok' : 'warn', 1800);
  });

  // ---------------- Sandbox Controls ----------------
  function readPushTarget() {
    var out = {
      base: ($('pushBaseIn').value || '').trim(),
      token: ($('pushTokenIn').value || '').trim(),
      key_profile: $('pushKeyProfSel').value || 'sandbox',
      pub_key: ($('pushPubKeyIn').value || '').trim(),
      time_anchor: $('pushAnchorSel').value || 'server',
      auth_key: ($('pushAuthKeyIn').value || '').trim(),
      check_api: $('pushCheckApiSel').value || 'AppSysMsgApi/getHaveReadNum',
    };
    if (parsedCapture) {
      out.capture_json = parsedCapture;
      if (parsedCapture.device_id) out.device_id = parsedCapture.device_id;
      if (parsedCapture.user_agent) out.user_agent = parsedCapture.user_agent;
      if (parsedCapture.app_version) out.app_version = parsedCapture.app_version;
    }
    return out;
  }

  function updateSandboxUI(sbx, extraRows) {
    if (sbx && typeof sbx.valid_count === 'number') {
      $('sbxStatTag').textContent = sbx.valid_count + ' 次 · ' + Number(sbx.total_distance_km || 0).toFixed(2) + ' km';
      $('sbxTabCount').textContent = String(sbx.valid_count);
    }
    if (extraRows && extraRows.length) {
      $('sbxLogBox').innerHTML = extraRows.map(function (r) {
        return '<div class="sched-row">' + r + '</div>';
      }).join('');
    }
  }

  $('pushKeyProfSel').addEventListener('change', function () {
    $('pushPubKeyWrap').hidden = $('pushKeyProfSel').value !== 'custom';
  });

  $('parseCapBtn').addEventListener('click', function () {
    var raw = ($('captureJsonIn').value || '').trim();
    if (!raw) return;
    try {
      var obj = JSON.parse(raw);
      var hdrs = (obj && typeof obj.headers === 'object' && obj.headers) ? obj.headers : obj;
      var low = {};
      Object.keys(hdrs || {}).forEach(function (k) { low[String(k).toLowerCase()] = String(hdrs[k] == null ? '' : hdrs[k]).trim(); });
      parsedCapture = obj;
      if (low.token) $('pushTokenIn').value = low.token;
      if (obj.url && String(obj.url).includes('getHaveReadNum')) {
        $('pushCheckApiSel').value = 'AppSysMsgApi/getHaveReadNum';
      } else if (obj.url && String(obj.url).includes('getHomeRunInfo')) {
        $('pushCheckApiSel').value = 'run/getHomeRunInfo';
      }
      scheduleSave();
      $('sbxLogBox').innerHTML = '<div class="sched-row"><span><b>已解析抓包头</b> ' +
        U.escHtml(low.devicename || '') + ' v' + U.escHtml(low.version || '') + '/Android_' + U.escHtml(low.sysversion || '') +
        '</span><span>已忽略抓包 URL</span></div>';
      U.toast('抓包头解析成功', 'ok', 1800);
    } catch (e) {
      $('sbxLogBox').innerHTML = '<div class="sched-row is-err"><span>JSON 解析失败: ' + U.escHtml(e.message) + '</span></div>';
    }
  });

  $('cpPushCliBtn').addEventListener('click', async function () {
    var cmd = API.buildPushCliCmd(readPushTarget(), currentRes ? currentRes.seed : 'run', !!parsedCapture);
    $('cliBox').value = cmd;
    var ok = await U.copyToClipboard(cmd);
    U.toast(ok ? '已复制推送 CLI 命令' : '复制失败', ok ? 'ok' : 'warn', 1800);
  });

  $('sbxCheckBtn').addEventListener('click', async function () {
    if (backendMode !== 'py') {
      $('sbxLogBox').innerHTML = '<div class="sched-row"><span>离线 file:// 无法直发请求，请运行 yunzhi-workbench web。</span></div>';
      return;
    }
    var btn = $('sbxCheckBtn');
    btn.disabled = true;
    btn.textContent = '自检中…';
    try {
      var data = await API.sandboxCheck(readPushTarget());
      if (!data.ok) throw new Error(data.error || '收发自检失败');
      var rInfo = (data.response && data.response.data) || {};
      var detailTxt = data.check_api === 'AppSysMsgApi/getHaveReadNum'
        ? ('haveReadNum=' + U.escHtml(rInfo.haveReadNum == null ? 0 : rInfo.haveReadNum))
        : ('任务 ' + U.escHtml((rInfo.cralist || []).length) + ' 项');
      updateSandboxUI(data.sandbox, [
        '<span><b>' + U.escHtml(data.check_api || 'check') + '</b> HTTP ' + U.escHtml(data.http) + ' (' + U.escHtml(data.key_profile || 'sandbox') + ')</span><span>' + U.escHtml(data.elapsed_ms) + 'ms</span>',
        '<span>目标 ' + U.escHtml(data.target_base || '内置沙箱') + ' · ' + detailTxt + '</span><span>SM2+SM4+MD5 通过</span>',
      ]);
      U.toast('无风险收发自检通过', 'ok', 2000);
    } catch (err) {
      $('sbxLogBox').innerHTML = '<div class="sched-row is-err"><span>' + U.escHtml(err.message) + '</span></div>';
    } finally {
      btn.disabled = false;
      btn.textContent = '1. 无风险收发';
    }
  });

  $('sbxPushBtn').addEventListener('click', async function () {
    if (backendMode !== 'py') {
      $('sbxLogBox').innerHTML = '<div class="sched-row"><span>离线 file:// 无法直发推送，请运行 yunzhi-workbench web。</span></div>';
      return;
    }
    var btn = $('sbxPushBtn');
    btn.disabled = true;
    btn.textContent = '推送中…';
    try {
      var payload = Object.assign({}, readParams(), { target: readPushTarget() });
      var data = await API.sandboxPush(payload);
      if (!data.ok) throw new Error(data.error || '测试服推送失败');
      var rows = (data.steps || []).map(function (st) {
        return '<span><b>' + U.escHtml(st.stage) + '</b> HTTP ' + U.escHtml(st.http) + ' → code=' + U.escHtml(st.code) + '</span><span>' + (st.points ? U.escHtml(st.points) + '点 · ' : '') + U.escHtml(st.detail || '') + '</span>';
      });
      var aud = data.audit || {};
      rows.unshift(
        '<span><b>' + (data.qualified === 'Y' ? '合格入库' : (data.ok ? '已推送' : '未合格')) + '</b> ' + U.escHtml(data.finish_msg || '') + '</span><span>' + U.escHtml(data.elapsed_ms) + 'ms</span>',
        '<span>目标 ' + U.escHtml(data.target_base || '') + ' · T0平移=' + U.escHtml(data.anchor_delta_s || 0) + 's' + (aud.tier1 ? (' · T1=' + U.escHtml(aud.tier1.passed) + '/T2=' + U.escHtml(aud.tier2 && aud.tier2.passed)) : '') + '</span><span>' + U.escHtml(data.record_id) + '</span>'
      );
      updateSandboxUI(data.sandbox, rows);
      U.toast(data.qualified === 'Y' ? '沙箱推送成功（已合格）' : '沙箱推送已完成', 'ok', 2200);
    } catch (err) {
      $('sbxLogBox').innerHTML = '<div class="sched-row is-err"><span>' + U.escHtml(err.message) + '</span></div>';
    } finally {
      btn.disabled = false;
      btn.textContent = '2. 尝试推送';
    }
  });

  $('oneClickBtn').addEventListener('click', async function () {
    if (backendMode !== 'py') {
      $('sbxLogBox').innerHTML = '<div class="sched-row"><span>离线 file:// 无法直发；请先运行 yunzhi-workbench web。</span></div>';
      return;
    }
    var btn = $('oneClickBtn');
    var labelSpan = btn.querySelector('span');
    var mySeq = ++genSeq;
    btn.disabled = true;
    labelSpan.textContent = '生成 + 加密收发中…';
    try {
      var data = await API.sandboxOneclick(readParams());
      if (!data.ok) throw new Error(data.error || '一键收发失败');
      if (mySeq === genSeq) {
        currentRes = data;
        renderActiveMap(data, true);
        updateRightPanel(data);
        syncPhoneView(data);
      }
      var sbx = (data.received && data.received.sandbox) || data.sandbox || {};
      var req = (data.received && data.received.last_request) || {};
      var aud = data.audit || {};
      var steps = (data.steps || []).map(function (st) {
        return '<span><b>' + U.escHtml(st.stage) + '</b> HTTP ' + U.escHtml(st.http) + ' → code=' + U.escHtml(st.code) + '</span><span>' + (st.points ? U.escHtml(st.points) + '点 · ' : '') + U.escHtml(st.detail || '') + '</span>';
      });
      var rows = [
        '<span><b>' + (data.qualified === 'Y' ? '合格入库' : (data.ok ? '已推送' : '未合格')) + '</b> ' + U.escHtml(data.finish_msg || '') + '</span><span>' + U.escHtml(data.elapsed_ms || 0) + 'ms</span>',
        '<span>record_id=' + U.escHtml(data.record_id || '-') + '</span><span>T0平移=' + U.escHtml(data.anchor_delta_s || 0) + 's</span>',
        '<span>内置沙箱累计 ' + U.escHtml(sbx.valid_count == null ? 0 : sbx.valid_count) + ' 次 · ' + Number(sbx.total_distance_km || 0).toFixed(2) + ' km</span><span>' + U.escHtml(req.path || req.url || 'run/*') + '</span>',
        '<span>' + (data.summary ? (U.escHtml(data.summary.distance_m.toFixed(0)) + 'm / ' + U.escHtml(data.summary.n) + '点') : '') + '</span><span>' + (aud.tier1 ? ('T1=' + U.escHtml(aud.tier1.passed) + ' T2=' + U.escHtml(aud.tier2 && aud.tier2.passed)) : '') + '</span>',
      ].concat(steps);
      updateSandboxUI(sbx, rows);
      U.toast('内置沙箱一键收发完成', 'ok', 2200);
    } catch (err) {
      $('sbxLogBox').innerHTML = '<div class="sched-row is-err"><span>' + U.escHtml(err.message) + '</span></div>';
      U.toast(err.message, 'err', 3200);
    } finally {
      btn.disabled = false;
      labelSpan.textContent = '一键生成 + 收发（内置沙箱）';
    }
  });

  $('sbxResetBtn').addEventListener('click', async function () {
    if (backendMode !== 'py') return;
    try {
      var sbx = await API.sandboxReset();
      updateSandboxUI(sbx, ['<span>沙箱记录已清空</span><span>等待测试</span>']);
      U.toast('已清空内置沙箱', 'info', 1800);
    } catch (err) {
      U.toast(err.message, 'err');
    }
  });

  // ---------------- Read-Only Queries ----------------
  function renderQueryRows(rows) {
    return (rows || []).map(function (r) { return '<div class="sched-row">' + r + '</div>'; }).join('');
  }

  $('rulesBtn').addEventListener('click', async function () {
    if (backendMode !== 'py') { $('queryLogBox').innerHTML = '<div class="sched-row"><span>需先运行 yunzhi-workbench web</span></div>'; return; }
    $('rulesBtn').disabled = true;
    try {
      var d = await API.fetchRules();
      if (!d.ok) throw new Error('拉取失败');
      var rows = (d.rules.tasks || []).map(function (t) {
        return '<span><b>任务 ' + U.escHtml(t.id) + '</b> ' + U.escHtml(t.raName || '') + ' (' + U.escHtml(t.raType) + ')</span>' +
          '<span>' + U.escHtml((t.points || []).length) + '打卡点(需' + U.escHtml(t.checkpoints_required) + ') · ≥' + U.escHtml(t.min_distance_km) + 'km</span>';
      });
      $('queryLogBox').innerHTML = renderQueryRows(rows) || '<div class="sched-row"><span>无任务</span></div>';
    } catch (e) {
      $('queryLogBox').innerHTML = '<div class="sched-row is-err"><span>' + U.escHtml(e.message) + '</span></div>';
    } finally {
      $('rulesBtn').disabled = false;
    }
  });

  $('historyBtn').addEventListener('click', async function () {
    if (backendMode !== 'py') { $('queryLogBox').innerHTML = '<div class="sched-row"><span>需先运行 yunzhi-workbench web</span></div>'; return; }
    $('historyBtn').disabled = true;
    try {
      var d = await API.fetchHistory('');
      if (!d.ok) throw new Error('拉取失败');
      var st = d.stats || {};
      var rows = ['<span><b>累计 ' + U.escHtml(st.sumKm == null ? '-' : st.sumKm) + ' km / ' + U.escHtml(st.sumNumber == null ? '-' : st.sumNumber) + ' 次</b></span><span>在跑: ' + U.escHtml(st.isLiveStatus || '-') + '</span>'];
      (st.records || []).slice(0, 20).forEach(function (r) {
        rows.push('<span>' + U.escHtml(r.id) + '</span><span>' + U.escHtml((r.recordEndTime || r.endTime || '').slice(0, 19)) + ' · ' + U.escHtml(r.recordMileage) + 'km · ' + (String(r.isQualified) === '1' ? '合格' : '不合格') + '</span>');
      });
      $('queryLogBox').innerHTML = renderQueryRows(rows);
    } catch (e) {
      $('queryLogBox').innerHTML = '<div class="sched-row is-err"><span>' + U.escHtml(e.message) + '</span></div>';
    } finally {
      $('historyBtn').disabled = false;
    }
  });

  $('historyDetailBtn').addEventListener('click', async function () {
    if (backendMode !== 'py') { $('queryLogBox').innerHTML = '<div class="sched-row"><span>需先运行 yunzhi-workbench web</span></div>'; return; }
    var rid = ($('historyIdIn').value || '').trim();
    if (!rid) { $('queryLogBox').innerHTML = '<div class="sched-row"><span>请填写记录 ID</span></div>'; return; }
    $('historyDetailBtn').disabled = true;
    try {
      var d = await API.fetchHistory(rid);
      if (!d.ok) throw new Error('记录不存在或查询失败');
      var r = d.detail.record || {};
      var pts = d.detail.points || [];
      $('queryLogBox').innerHTML = renderQueryRows([
        '<span><b>' + U.escHtml(r.id) + '</b></span><span>' + U.escHtml(r.recordStartTime) + ' → ' + U.escHtml(r.recordEndTime) + '</span>',
        '<span>里程 ' + U.escHtml(r.recordMileage) + 'km · 配速 ' + U.escHtml(r.recodePace) + ' · 步频 ' + U.escHtml(r.recodeCadence) + '</span><span>' + (String(r.isQualified) === '1' ? '合格' : '不合格') + '</span>',
        '<span>点数 ' + U.escHtml(pts.length) + '</span><span>首点 ' + U.escHtml((pts[0] && pts[0].point) || '-') + '</span>',
      ]);
    } catch (e) {
      $('queryLogBox').innerHTML = '<div class="sched-row is-err"><span>' + U.escHtml(e.message) + '</span></div>';
    } finally {
      $('historyDetailBtn').disabled = false;
    }
  });

  // ---------------- Production Push ----------------
  $('prodPresetSel').addEventListener('change', function () {
    var v = $('prodPresetSel').value || '';
    if (v) $('prodBaseIn').value = v;
  });

  async function parseProdCapture(raw) {
    if (!raw) return null;
    if (backendMode === 'py') {
      var r = await API.quickParse(raw);
      if (!r.ok) throw new Error(r.error || '无法识别抓包内容');
      return r;
    }
    var obj = JSON.parse(raw);
    var hdrs = (obj && typeof obj.headers === 'object' && obj.headers) ? obj.headers : obj;
    var low = {};
    Object.keys(hdrs || {}).forEach(function (k) { low[String(k).toLowerCase()] = String(hdrs[k] == null ? '' : hdrs[k]).trim(); });
    return {
      ok: true,
      has_token: !!low.token,
      token: low.token || '',
      device_id: low.deviceid || '',
      device_name: low.devicename || '',
      app_version: low.version || '',
      sys_version: low.sysversion || '',
      user_agent: low['user-agent'] || '',
    };
  }

  function stopProdCapturePoll() {
    if (prodCaptureTimer) {
      clearInterval(prodCaptureTimer);
      prodCaptureTimer = null;
    }
  }

  async function pollProdCapture() {
    try {
      var st = await API.captureStatus();
      if (!st.ok) return;
      var box = $('prodAutoCapBox');
      var meta = $('prodAutoCapMeta');
      if (st.active) {
        box.hidden = false;
        meta.textContent = (st.primary_ip || '127.0.0.1') + ':' + st.port + ' · ' + (st.remaining_s || 0) + 's · ' + (st.requests_seen || 0) + '请求';
      } else {
        box.hidden = true;
      }
      if (st.captured && st.captured.has_token) {
        stopProdCapturePoll();
        var capObj = st.captured.capture_json || { headers: { token: st.captured.token }, url: st.captured.capture_url || '' };
        $('prodCaptureIn').value = JSON.stringify(capObj, null, 2);
        $('prodTokenIn').value = st.captured.token || '';
        $('prodCapHint').textContent = '已自动抓包：token=' + (st.captured.token_masked || 'ok') +
          (st.captured.device_name ? (' · ' + st.captured.device_name) : '') + '（请将手机代理改回「无」）';
        await API.captureClear().catch(function () {});
        scheduleSave();
        U.toast('已自动抓到凭据并关闭代理', 'ok', 4200);
      } else if (!st.active) {
        stopProdCapturePoll();
      }
    } catch (e) {
      stopProdCapturePoll();
    }
  }

  $('prodAutoCapBtn').addEventListener('click', async function () {
    if (backendMode !== 'py') {
      U.toast('离线模式无法启动自动抓包代理，请运行 yunzhi-workbench web', 'warn', 3000);
      return;
    }
    try {
      var st = await API.captureStart({ port: 8888, timeout_s: 180 });
      if (!st.ok) throw new Error(st.error || '无法启动抓包代理');
      $('prodAutoCapBox').hidden = false;
      $('prodAutoCapMeta').textContent = (st.primary_ip || '127.0.0.1') + ':' + st.port + ' · ' + (st.remaining_s || 0) + 's';
      stopProdCapturePoll();
      prodCaptureTimer = setInterval(pollProdCapture, 1200);
      U.toast('代理已开启：' + (st.primary_ip || '127.0.0.1') + ':' + st.port, 'ok', 3000);
    } catch (e) {
      U.toast(e.message || '开启自动抓包失败', 'err');
    }
  });

  $('prodAutoCapStopBtn').addEventListener('click', async function () {
    stopProdCapturePoll();
    try {
      await API.captureStop();
      $('prodAutoCapBox').hidden = true;
      U.toast('已关闭自动抓包代理', 'info', 1800);
    } catch (e) {
      U.toast(e.message || '停止失败', 'err');
    }
  });

  $('prodParseCapBtn').addEventListener('click', async function () {
    var raw = ($('prodCaptureIn').value || '').trim();
    if (!raw) { U.toast('请先粘贴抓包内容', 'warn', 1800); return; }
    try {
      var r = await parseProdCapture(raw);
      if (r.token) $('prodTokenIn').value = r.token;
      var parts = [];
      if (r.token_masked || r.token) parts.push('token=' + (r.token_masked || '已填充'));
      if (r.device_name) parts.push('机型=' + r.device_name);
      if (r.device_id) parts.push('deviceId=' + String(r.device_id).slice(0, 10) + '…');
      $('prodCapHint').textContent = parts.length ? ('已解析：' + parts.join(' · ') + '（忽略抓包 URL）') : '已解析内容，但未发现 token';
      scheduleSave();
      U.toast(r.has_token ? '已自动填充 token 与设备信息' : '未识别到 token', r.has_token ? 'ok' : 'warn', 2200);
    } catch (e) {
      $('prodCapHint').textContent = '解析失败：' + e.message;
      U.toast('解析失败：' + e.message, 'err');
    }
  });

  function setProdProgress(pct, label) {
    var p = Math.max(0, Math.min(100, Math.round(pct || 0)));
    $('prodProgressFill').style.width = p + '%';
    $('prodProgressPct').textContent = p + '%';
    if (label != null) $('prodProgressLabel').textContent = label;
  }

  $('prodPushBtn').addEventListener('click', async function () {
    if (backendMode !== 'py') {
      $('prodLogBox').innerHTML = '<div class="sched-row"><span>离线 file:// 无法直发；请先运行 yunzhi-workbench web。</span></div>';
      return;
    }
    if (!$('prodConfirmChk').checked) {
      $('prodLogBox').innerHTML = '<div class="sched-row is-err"><span>请先勾选上方确认复选框。</span></div>';
      U.toast('请先勾选确认复选框', 'warn', 2000);
      return;
    }
    var base = ($('prodBaseIn').value || '').trim();
    var token = ($('prodTokenIn').value || '').trim();
    if (!base || !token) {
      $('prodLogBox').innerHTML = '<div class="sched-row is-err"><span>请填写生产地址与 ACCESS_TOKEN。</span></div>';
      return;
    }

    var confirmed = await U.confirmModal({
      title: '确认推送到生产服务器',
      message: '即将在生产服务器新增一条跑步记录。该校后端无删除接口，提交后无法回滚或删除，确定继续？',
      detail: '目标：' + base,
      confirmText: '确认推送',
      cancelText: '取消',
      danger: true,
    });
    if (!confirmed) return;

    var btn = $('prodPushBtn');
    var labelSpan = btn.querySelector('span');
    btn.disabled = true;
    labelSpan.textContent = '生产推送中…';
    $('prodProgressWrap').hidden = false;
    setProdProgress(3, '正在初始化任务…');

    try {
      var target = {
        base: base, token: token, key_profile: 'official',
        time_anchor: 'server', pace_mode: 'realtime', allow_non_test_target: true,
      };
      var capRaw = ($('prodCaptureIn').value || '').trim();
      if (capRaw) {
        if (capRaw.startsWith('{')) {
          try { target.capture_json = JSON.parse(capRaw); }
          catch (e) { throw new Error('抓包 JSON 解析失败: ' + e.message); }
        } else {
          var parsedCap = await parseProdCapture(capRaw);
          if (parsedCap.device_id) target.device_id = parsedCap.device_id;
          if (parsedCap.device_name) target.device_name = parsedCap.device_name;
          if (parsedCap.app_version) target.app_version = parsedCap.app_version;
          if (parsedCap.sys_version) target.sys_version = parsedCap.sys_version;
          if (parsedCap.user_agent) target.user_agent = parsedCap.user_agent;
        }
      }

      var payload = Object.assign({}, readParams(), { target: target, confirm: 'PRODUCTION_WRITE_CONFIRMED' });
      var start = await API.prodPush(payload);
      if (!start.ok) throw new Error(start.error || '生产推送启动失败');

      var data = null;
      if (!start.job_id) {
        $('prodLogBox').innerHTML = '<div class="sched-row"><span>后端为旧版同步接口，直接展示最终回执。</span></div>';
        data = start;
      } else {
        var jobId = start.job_id;
        var estTotalSec = Math.max(
          60,
          Number(start.estimated_duration_s) ||
          Number(currentRes && currentRes.summary && currentRes.summary.duration_s) ||
          720
        );
        var latestBatchDone = 0;
        var latestBatchTotal = Number(start.total_batches) || 0;
        var lastLoggedBatch = 0;
        var startedAt = Date.now();
        var estMin = Math.max(1, Math.round(estTotalSec / 60));
        $('prodLogBox').innerHTML = '<div class="sched-row"><span>已在后台启动 job=' + U.escHtml(jobId) + '（约 ' + estMin + ' 分钟）</span><span>' + U.escHtml(start.target_base || '') + '</span></div>';
        labelSpan.textContent = '生产推送进行中（后台）…';
        prodProgressTimer = setInterval(function () {
          var sec = Math.floor((Date.now() - startedAt) / 1000);
          var timePct = 5 + (sec / estTotalSec) * 94;
          var batchPct = latestBatchTotal > 0 ? (5 + (latestBatchDone / latestBatchTotal) * 91) : 0;
          var pct = Math.min(99, Math.round(Math.max(timePct, batchPct)));
          var lbl = latestBatchTotal > 0
            ? ('实时上传中（批次 ' + latestBatchDone + '/' + latestBatchTotal + '）… ' + U.fmtElapsed(sec))
            : ('实时上传中… ' + U.fmtElapsed(sec));
          setProdProgress(pct, lbl);
        }, 1000);

        for (var k = 0; k < 1200; k++) {
          await U.sleep(3000);
          var st = await API.prodStatus(jobId);
          if (!st.ok) throw new Error(st.error || '查询生产推送状态失败');
          if (st.progress) {
            if (typeof st.progress.total_batches === 'number' && st.progress.total_batches > 0) {
              latestBatchTotal = st.progress.total_batches;
            }
            if (typeof st.progress.estimated_duration_s === 'number' && st.progress.estimated_duration_s > 0) {
              estTotalSec = st.progress.estimated_duration_s;
            }
            if (typeof st.progress.completed_batches === 'number') {
              latestBatchDone = st.progress.completed_batches;
            }
            if (latestBatchDone > lastLoggedBatch && st.progress.last_step) {
              var ls = st.progress.last_step;
              var row = document.createElement('div');
              row.className = 'sched-row' + (ls.error ? ' is-err' : '');
              row.innerHTML =
                '<span><b>batch_' + latestBatchDone + '/' + (latestBatchTotal || '?') + '</b> HTTP ' +
                U.escHtml(ls.http == null ? '-' : ls.http) + ' → code=' + U.escHtml(ls.code == null ? '-' : ls.code) + '</span>' +
                '<span>' + U.escHtml(ls.points || 0) + '点</span>';
              $('prodLogBox').appendChild(row);
              lastLoggedBatch = latestBatchDone;
            }
          }
          if (st.done) { data = st.result; break; }
        }
        clearInterval(prodProgressTimer);
        prodProgressTimer = null;
      }

      if (!data) throw new Error('等待超时：推送可能仍在后台执行');
      setProdProgress(data.qualified === 'Y' ? 100 : 0, data.qualified === 'Y' ? '已完成' : '未合格');

      var steps = (data.steps || []).map(function (st) {
        return '<span><b>' + U.escHtml(st.stage) + '</b> HTTP ' + U.escHtml(st.http) + ' → code=' + U.escHtml(st.code) + '</span><span>' + (st.points ? U.escHtml(st.points) + '点 · ' : '') + U.escHtml(st.detail || '') + '</span>';
      });
      var rows = [
        '<span><b>' + (data.qualified === 'Y' ? '合格入库' : (data.ok ? '已推送' : '未合格')) + '</b> ' + U.escHtml(data.finish_msg || data.error || '') + '</span><span>' + U.escHtml(data.elapsed_ms || 0) + 'ms</span>',
        '<span>record_id=' + U.escHtml(data.record_id || '-') + '</span><span>' + U.escHtml(data.record_start_time || '') + ' → ' + U.escHtml(data.record_end_time || '') + '</span>',
      ].concat(steps);
      $('prodLogBox').innerHTML = rows.map(function (r) { return '<div class="sched-row">' + r + '</div>'; }).join('');

      if (data.bundle) {
        currentRes = data;
        renderActiveMap(data, true);
        updateRightPanel(data);
        syncPhoneView(data);
      }
      U.toast(data.qualified === 'Y' ? '生产推送成功，已合格入库' : '生产推送完成，请检查结果', data.qualified === 'Y' ? 'ok' : 'warn', 4200);
    } catch (err) {
      $('prodLogBox').innerHTML = '<div class="sched-row is-err"><span>' + U.escHtml(err.message) + '</span></div>';
      setProdProgress(0, '未完成');
      U.toast(err.message, 'err', 4000);
    } finally {
      if (prodProgressTimer) { clearInterval(prodProgressTimer); prodProgressTimer = null; }
      btn.disabled = false;
      labelSpan.textContent = '推送到生产（需勾选确认）';
    }
  });

  // ---------------- Main Generate Loop ----------------
  async function runGenerate() {
    var mySeq = ++genSeq;
    var params = readParams();
    var btn = $('genBtn');
    var labelSpan = btn.querySelector('span');
    btn.disabled = true;
    labelSpan.textContent = '生成中…';
    try {
      var res = null;
      if (backendMode === 'py') {
        res = await API.generate(params);
        if (mySeq !== genSeq) return;
        if (!res.ok) throw new Error(res.error || '生成失败');
      } else {
        res = S.jsFallbackGenerate(params);
        if (mySeq !== genSeq) return;
      }
      currentRes = res;
      var sceneChanged = lastScene !== params.scene;
      lastScene = params.scene;
      renderActiveMap(res, sceneChanged);
      updateRightPanel(res);
      syncPhoneView(res);
    } catch (err) {
      if (mySeq === genSeq) {
        $('issueBox').className = 'issue-banner warn';
        $('issueBox').textContent = '生成错误：' + err.message;
      }
    } finally {
      if (mySeq === genSeq) {
        btn.disabled = false;
        labelSpan.textContent = '生成与体检';
      }
    }
  }

  $('genBtn').addEventListener('click', function () { scheduleSave(); runGenerate(); });
  $('resetBtn').addEventListener('click', function () {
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
    $('fCad').value = $('fCadN').value = 150;
    $('fPaceJit').value = 0.08; $('fCadJit').value = 0.06; updateJitLabel();
    $('fPause').value = $('fPauseN').value = 0.42;
    $('fDevProf').value = 'honor_kirin';
    $('fStrictGrass').checked = false;
    $('fSeed').value = '20261126';
    $('fTimeMode').value = 'finish_now';
    activeDt = 2;
    syncDtChips();
    syncDistChips();
    U.syncAllRanges();
    scheduleSave();
    runGenerate();
    U.toast('已恢复默认参数', 'info', 1800);
  });

  // ---------------- Local Storage Persistence ----------------
  function collectFormState() {
    var state = { _meta: { activeDt: activeDt, viaPointsList: viaPointsList.slice() } };
    document.querySelectorAll('input[id], select[id], textarea[id]').forEach(function (el) {
      if (!el.id || el.type === 'file' || FORM_EXCLUDE_IDS[el.id]) return;
      var v = el.value;
      if (typeof v === 'string' && v.length > 30000) v = v.slice(0, 30000);
      state[el.id] = { v: v, c: (el.type === 'checkbox' || el.type === 'radio') ? !!el.checked : undefined };
    });
    return state;
  }

  function scheduleSave() {
    if (_restoring) return;
    clearTimeout(_saveTimer);
    _saveTimer = setTimeout(function () {
      try {
        localStorage.setItem(FORM_STORE_KEY, JSON.stringify(collectFormState()));
        $('saveBadge').textContent = '已自动保存（' + new Date().toLocaleTimeString() + '）· 仅本机浏览器';
      } catch (e) {}
    }, 400);
  }

  function restoreFormState() {
    var state = null;
    try { state = JSON.parse(localStorage.getItem(FORM_STORE_KEY) || 'null'); } catch (e) { return 0; }
    if (!state || typeof state !== 'object') return 0;
    var n = 0;
    _restoring = true;
    Object.keys(state).forEach(function (id) {
      var item = state[id];
      if (id === '_meta' && item && typeof item === 'object') {
        if ([1, 2, 3].indexOf(Number(item.activeDt)) >= 0) activeDt = Number(item.activeDt);
        if (Array.isArray(item.viaPointsList)) {
          viaPointsList = item.viaPointsList
            .filter(function (p) { return Array.isArray(p) && p.length >= 2 && Number.isFinite(Number(p[0])) && Number.isFinite(Number(p[1])); })
            .map(function (p) { return [Number(p[0]), Number(p[1])]; });
        }
        return;
      }
      if (FORM_EXCLUDE_IDS[id]) return;
      var el = document.getElementById(id);
      if (!el || !item) return;
      if ((el.type === 'checkbox' || el.type === 'radio') && typeof item.c === 'boolean') el.checked = item.c;
      else if (el.type !== 'checkbox' && el.type !== 'radio' && typeof item.v === 'string') el.value = item.v;
      n++;
    });
    if ($('prodConfirmChk')) $('prodConfirmChk').checked = false;
    _restoring = false;
    syncRaTypeUI();
    syncDistChips();
    syncDtChips();
    updateJitLabel();
    updateWanderLabel();
    updateAnchorStat();
    renderStartChips();
    $('pushPubKeyWrap').hidden = $('pushKeyProfSel').value !== 'custom';
    var capTxt = ($('captureJsonIn').value || '').trim();
    if (capTxt) {
      try {
        var capObj = JSON.parse(capTxt);
        if (capObj && typeof capObj === 'object') parsedCapture = capObj;
      } catch (e) {}
    }
    $('saveBadge').textContent = '已恢复上次保存的 ' + n + ' 项参数（仅本机）';
    return n;
  }

  document.addEventListener('input', scheduleSave, true);
  document.addEventListener('change', scheduleSave, true);
  $('clearSavedBtn').addEventListener('click', function () {
    clearTimeout(_saveTimer);
    if ($('prodConfirmChk')) $('prodConfirmChk').checked = false;
    try { localStorage.removeItem(FORM_STORE_KEY); } catch (e) {}
    $('saveBadge').textContent = '已清除本地记忆（刷新后恢复默认）';
    U.toast('已清除本地保存的参数记忆', 'info', 2000);
  });

  // ---------------- Boot ----------------
  async function boot() {
    restoreFormState();
    syncRaTypeUI();
    updateJitLabel();
    updateWanderLabel();
    updateAnchorStat();
    renderStartChips();
    U.syncAllRanges();

    if (mapMode !== 'vector_offline') {
      $('liveMapBox').classList.add('active');
      $('mapCanvas').style.display = 'none';
    }

    if (location.protocol === 'http:' || location.protocol === 'https:') {
      try {
        var info = await API.ping();
        if (info && info.ok && !info.pid) {
          backendStale = true;
          setEnginePill('is-warn', '旧版后端进程（建议重启）');
        } else if (info && info.ok) {
          backendMode = 'py';
          if (info.scenes) {
            Object.keys(info.scenes).forEach(function (k) {
              if (info.scenes[k].start_presets) scenePresetsMap[k] = info.scenes[k].start_presets;
            });
            renderStartChips();
          }
          if (info.amap_env && window.YZMapAdapter) {
            window.YZMapAdapter.injectEnvConfig(info.amap_env);
          }
          setEnginePill('is-ok', 'Python v4 已连接');
          API.sandboxStatus().then(function (sbx) { updateSandboxUI(sbx); }).catch(function () {});
        }
      } catch (e) {}
    }

    if (backendMode !== 'py' && !backendStale) {
      setEnginePill('is-info', '纯前端离线双模');
    }

    await Promise.all([runGenerate(), switchMapMode(mapMode)]);
    renderActiveMap(currentRes, true);
  }

  boot();
})();
