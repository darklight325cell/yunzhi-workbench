(function () {
  'use strict';
  var $ = function (id) { return document.getElementById(id); };
  var MODELS = {
    'HONOR(XXX-AN10)': { profile: 'honor_kirin', sys: '17' },
    'Xiaomi(2211133C)': { profile: 'xiaomi_snapdragon', sys: '14' },
    'HUAWEI(ALN-AL00)': { profile: 'huawei_harmony', sys: '12' },
    'OPPO(PGEM10)': { profile: 'bbk_dimensity', sys: '14' },
    'vivo(V2324A)': { profile: 'bbk_dimensity', sys: '14' },
    'Redmi(23117RK66C)': { profile: 'xiaomi_snapdragon', sys: '14' }
  };
  var DEFAULT_MODEL = 'HONOR(XXX-AN10)';
  var targetBase = 'http://210.45.246.53:8088/m-api/';
  var parsed = null;
  var parsedRaw = '';
  var parseTimer = null;
  var parseSeq = 0;
  var busy = false;
  var progressTimer = null;
  var jobStartMs = 0;

  fetch('/api/ping').then(function (r) { return r.json(); }).then(function (d) {
    if (d && d.targets && d.targets.hfut) {
      targetBase = d.targets.hfut;
      $('targetBase').textContent = targetBase;
    }
  }).catch(function () {});

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
  function randomHex(n) {
    var a = new Uint8Array(n / 2);
    crypto.getRandomValues(a);
    return Array.prototype.map.call(a, function (b) { return ('0' + b.toString(16)).slice(-2); }).join('');
  }
  function profileFor(name) {
    if (/Xiaomi|Redmi/i.test(name)) return 'xiaomi_snapdragon';
    if (/HUAWEI/i.test(name)) return 'huawei_harmony';
    if (/vivo|OPPO/i.test(name)) return 'bbk_dimensity';
    return 'honor_kirin';
  }
  function fmtElapsed(sec) {
    var m = Math.floor(sec / 60), s = sec % 60;
    return m + ' 分 ' + (s < 10 ? '0' : '') + s + ' 秒';
  }
  async function postJson(url, body) {
    var resp = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    var raw = await resp.text();
    try { return JSON.parse(raw); } catch (e) { throw new Error('后端返回非 JSON（HTTP ' + resp.status + '）：' + raw.slice(0, 120)); }
  }
  function addLine(html, cls) {
    var div = document.createElement('div');
    div.className = 'line' + (cls ? ' ' + cls : '');
    div.innerHTML = html;
    $('logBox').appendChild(div);
    return div;
  }
  function setProgress(pct, label) {
    var p = Math.max(0, Math.min(100, Math.round(pct || 0)));
    $('progressFill').style.width = p + '%';
    $('progressPct').textContent = p + '%';
    if (label != null) $('progressLabel').textContent = label;
  }
  function setParseBox(cls, html) {
    var box = $('parseBox');
    box.className = 'parse-box ' + cls;
    box.innerHTML = html;
  }
  function idleParseBox() {
    setParseBox('idle', '粘贴后会自动识别，不需要选择格式。');
  }
  function updateDeviceHint() {
    if (parsed && parsed.has_token && parsed.device_name) {
      $('deviceHint').textContent = '抓包已带机型：' + parsed.device_name + '（优先使用抓包设备信息）。';
      return;
    }
    var sel = $('modelSel').value || DEFAULT_MODEL;
    var m = MODELS[sel] || {};
    $('deviceHint').textContent = '将使用 ' + sel + (m.sys ? '（Android ' + m.sys + '）' : '') + ' + 随机生成的 deviceId。';
  }
  function updateButton() {
    var raw = ($('capIn').value || '').trim();
    var ready = !busy && !!raw && !!(parsed && parsed.has_token) && $('confirmChk').checked;
    $('goBtn').disabled = !ready;
    var hint;
    if (busy) hint = '正在处理中，请保持本页面打开…';
    else if (!raw) hint = '请先在第 1 步粘贴抓包内容或 ACCESS_TOKEN。';
    else if (!parsed || !parsed.has_token) hint = '还没有识别到 token，请检查粘贴内容（或只填 ACCESS_TOKEN）。';
    else if (!$('confirmChk').checked) hint = '请勾选上面的「我确认」后再开始。';
    else hint = '准备就绪，点击上方按钮开始。';
    $('hintBox').textContent = hint;
  }

  function renderSummary(r) {
    if (!r.has_token) {
      setParseBox('warn', '<b>⚠ 没找到 token</b><br>已识别到设备信息，但没有 token。请粘贴完整的请求头（需包含 <code>token:</code>），或者只填 <code>ACCESS_TOKEN</code>。');
      return;
    }
    var html = '<b>✅ 已识别</b><div class="kv">';
    html += '<span>token</span><span><code>' + esc(r.token_masked || '已读取') + '</code></span>';
    if (r.device_name) {
      html += '<span>机型</span><span>' + esc(r.device_name) + '（来自抓包）</span>';
    } else {
      html += '<span>机型</span><span>抓包未带机型 → 使用第 2 步所选机型</span>';
    }
    if (r.device_id) {
      html += '<span>deviceId</span><span><code>' + esc(String(r.device_id).slice(0, 12)) + '…</code>（来自抓包）</span>';
    } else {
      html += '<span>deviceId</span><span>抓包未带 → 自动随机生成 64 位设备 ID</span>';
    }
    html += '</div>';
    setParseBox('ok', html);
  }

  async function doParse(raw) {
    var seq = parseSeq + 1;
    parseSeq = seq;
    try {
      var r = await postJson('/api/quick/parse', { input: raw });
      if (seq !== parseSeq) return;
      if (!r.ok) {
        parsed = null; parsedRaw = '';
        setParseBox('err', '❌ ' + esc(r.error || '无法识别这段内容'));
      } else {
        parsed = r;
        parsedRaw = r.has_token ? raw : '';
        renderSummary(r);
      }
    } catch (e) {
      if (seq !== parseSeq) return;
      parsed = null; parsedRaw = '';
      setParseBox('err', '❌ ' + esc(e.message || '识别失败'));
    }
    updateDeviceHint();
    updateButton();
  }

  function scheduleParse() {
    clearTimeout(parseTimer);
    var raw = ($('capIn').value || '').trim();
    if (!raw) {
      parsed = null; parsedRaw = ''; parseSeq++;
      idleParseBox();
      updateDeviceHint();
      updateButton();
      return;
    }
    parsed = null; parsedRaw = '';
    setParseBox('idle', '正在识别…');
    updateButton();
    parseTimer = setTimeout(function () { doParse(raw); }, 350);
  }

  $('capIn').addEventListener('input', scheduleParse);
  $('modelSel').addEventListener('change', function () { updateDeviceHint(); });
  $('confirmChk').addEventListener('change', updateButton);
  $('clearBtn').addEventListener('click', function () {
    $('capIn').value = '';
    $('capIn').focus();
    scheduleParse();
  });

  function finishResult(data) {
    var box = document.createElement('div');
    var msg = data.finish_msg || data.error || '';
    if (data.qualified === 'Y') {
      box.className = 'result';
      box.innerHTML = '<div class="big">🎉 上传成功，已合格入库</div><div class="meta">' +
        'record_id：<code>' + esc(data.record_id || '-') + '</code><br>' +
        '记录时间：' + esc(data.record_start_time || '-') + ' → ' + esc(data.record_end_time || '-') +
        (msg ? '<br>' + esc(msg) : '') + '</div>';
      setProgress(100, '完成 ✓');
    } else {
      box.className = 'result err';
      box.innerHTML = '<div class="big">' + (data.error && data.qualified !== 'N' ? '❌ 上传失败' : '⚠ 已上传但未判定合格') + '</div><div class="meta">' +
        esc(msg || '服务器未返回合格结果') + (data.record_id ? '<br>record_id：' + esc(data.record_id) : '') + '</div>';
    }
    $('logBox').appendChild(box);
  }

  $('goBtn').addEventListener('click', async function () {
    if (busy) return;
    var raw = ($('capIn').value || '').trim();
    if (!raw) { updateButton(); return; }
    if (!$('confirmChk').checked) { updateButton(); return; }
    if (!window.confirm('确认向 HFUT 生产服务器新增一条跑步记录？记录不可删除。')) return;

    busy = true;
    updateButton();
    $('logBox').innerHTML = '';
    $('progressWrap').hidden = false;
    setProgress(1, '准备中…');
    $('goBtn').textContent = '⏳ 正在上传，请保持页面打开…';
    try {
      clearTimeout(parseTimer);
      if (!parsed || parsedRaw !== raw || !parsed.has_token) {
        setProgress(2, '正在识别抓包内容…');
        await doParse(raw);
        if (!parsed || !parsed.has_token) throw new Error('没有识别到 token：请粘贴完整请求头（包含 token），或只填 ACCESS_TOKEN');
      }
      var sel = $('modelSel').value;
      var picked = MODELS[sel] || {};
      var device_name = parsed.device_name || sel || DEFAULT_MODEL;
      var tableModel = MODELS[device_name] || {};
      var device_id = parsed.device_id || randomHex(64);
      var sys_version = parsed.sys_version || tableModel.sys || picked.sys || '17';
      var app_version = parsed.app_version || '3.6.8';
      var user_agent = parsed.user_agent || 'okhttp/4.9.1';
      var device_profile = profileFor(device_name);

      addLine('✅ 已识别 token（' + esc(parsed.token_masked || 'ok') + '） · 机型 ' + esc(device_name) +
        ' · deviceId ' + esc(device_id.slice(0, 10)) + '… ' + (parsed.device_id ? '（来自抓包）' : '（随机生成）'), 'ok');
      addLine('⏳ 正在生成 2.00 km 轨迹并提交上传任务…');
      setProgress(4, '正在生成轨迹…');

      var params = {
        scene: 'stadium', engine: 'real', ra_type: 'T3', distance_m: 2000,
        pace: 6.2, cadence: 155, sample_seconds: 2, pause_prob: 0.35,
        select_checkpoints: 5, card_range_m: 20, lane_mode: 'balanced',
        wander: 0.65, cp_eccentricity: 0.55, device_profile: device_profile,
        seed: String(Math.floor(Math.random() * 1000000000))
      };
      var target = {
        base: targetBase, token: parsed.token, key_profile: 'official', time_anchor: 'server',
        pace_mode: 'realtime', allow_non_test_target: true,
        device_id: device_id, device_name: device_name, app_version: app_version,
        sys_version: sys_version, user_agent: user_agent
      };
      var start = await postJson('/api/push/prod', Object.assign({}, params, { target: target, confirm: 'PRODUCTION_WRITE_CONFIRMED' }));
      if (!start.ok) throw new Error(start.error || '生产推送启动失败');
      var data = null;
      if (!start.job_id) {
        data = start;
      } else {
        var jobId = start.job_id;
        jobStartMs = Date.now();
        addLine('🚀 上传任务已启动（job=' + esc(jobId) + '），目标：' + esc(start.target_base || targetBase));
        setProgress(5, '开始实时上传… 已等待 0 分 00 秒 / 约 12 分钟');
        if (progressTimer) clearInterval(progressTimer);
        progressTimer = setInterval(function () {
          var elapsed = Math.floor((Date.now() - jobStartMs) / 1000);
          var pct = Math.min(99, Math.round(5 + elapsed / 720 * 94));
          setProgress(pct, '正在实时上传… 已等待 ' + fmtElapsed(elapsed) + ' / 约 12 分钟');
        }, 1000);
        for (var k = 0; k < 400; k++) {
          await sleep(3000);
          var stResp = await fetch('/api/push/prod/status?id=' + encodeURIComponent(jobId));
          var stRaw = await stResp.text();
          var st;
          try { st = JSON.parse(stRaw); } catch (e) { throw new Error('状态接口返回非 JSON（HTTP ' + stResp.status + '）'); }
          if (!st.ok) throw new Error(st.error || '查询上传状态失败');
          if (st.done) { data = st.result; break; }
        }
        clearInterval(progressTimer); progressTimer = null;
      }
      if (!data) throw new Error('等待超时：任务可能仍在后台执行，请稍后重新查看');
      finishResult(data);
    } catch (err) {
      addLine('❌ ' + esc(err && err.message ? err.message : err), 'err');
      setProgress(0, '未完成');
    } finally {
      if (progressTimer) { clearInterval(progressTimer); progressTimer = null; }
      busy = false;
      $('goBtn').textContent = '🚀 开始一键上传';
      updateButton();
    }
  });

  // initialize
  updateDeviceHint();
  updateButton();
})();
