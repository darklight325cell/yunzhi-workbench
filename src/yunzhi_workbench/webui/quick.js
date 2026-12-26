/* Yunzhi Workbench — Novice One-Click Upload Controller (quick.js) */
(function () {
  'use strict';

  var U = window.YZShared;
  var $ = function (id) { return document.getElementById(id); };

  var targetBase = 'http://210.45.246.53:8088/m-api/';
  var parsed = null;
  var parsedRaw = '';
  var parseTimer = null;
  var parseSeq = 0;
  var busy = false;
  var progressTimer = null;
  var jobStartMs = 0;
  var capturePollTimer = null;

  U.initThemeToggle($('themeBtn'));

  /* ---------- Build Selectable Model Card Grid ---------- */
  function renderModelGrid() {
    var grid = $('modelGrid');
    if (!grid) return;
    var selected = $('modelSel').value || '';
    var items = [
      { id: '', label: '自动匹配', model: '优先使用抓包信息', sys: '缺失默认 HONOR', tag: '推荐' },
    ].concat(U.DEVICE_MODELS);

    grid.innerHTML = '';
    for (var i = 0; i < items.length; i++) {
      var item = items[i];
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'model-card' + (selected === item.id ? ' active' : '');
      btn.setAttribute('role', 'radio');
      btn.setAttribute('aria-checked', selected === item.id ? 'true' : 'false');
      btn.dataset.modelId = item.id;
      var badgeHtml = item.tag ? '<span class="badge info">' + U.escHtml(item.tag) + '</span>' : '';
      var osText = item.id ? ('Android ' + item.sys) : item.sys;
      btn.innerHTML =
        '<div class="model-card-top">' +
          '<span class="model-brand">' + U.escHtml(item.label) + '</span>' +
          badgeHtml +
        '</div>' +
        '<span class="model-code">' + U.escHtml(item.model) + '</span>' +
        '<span class="model-os">' + U.escHtml(osText) + '</span>';
      btn.addEventListener('click', function () {
        $('modelSel').value = this.dataset.modelId;
        renderModelGrid();
        updateDeviceHint();
        updateStepper();
      });
      grid.appendChild(btn);
    }
  }

  /* ---------- Server Ping ---------- */
  function setServerPill(cls, text) {
    var pill = $('serverPill');
    if (!pill) return;
    pill.className = 'status-pill ' + cls;
    pill.innerHTML = '<span class="status-dot"></span><span>' + U.escHtml(text) + '</span>';
  }

  U.getJson('/api/ping', '后端 /api/ping').then(function (d) {
    if (d && d.ok) {
      if (d.targets && d.targets.hfut) {
        targetBase = d.targets.hfut;
        $('targetBase').textContent = targetBase;
      }
      if (!d.pid) {
        setServerPill('is-warn', '检测到旧版后端进程');
      } else {
        setServerPill('is-ok', '本机服务已就绪');
      }
    } else {
      setServerPill('is-warn', '服务响应异常');
    }
  }).catch(function () {
    setServerPill('is-warn', '未连接本机服务');
  });

  /* ---------- UI State Helpers ---------- */
  function setParseBox(cls, html) {
    var box = $('parseBox');
    box.className = 'parse-box ' + cls;
    box.innerHTML = html;
  }

  function idleParseBox() {
    setParseBox('idle', '等待粘贴内容，输入后会自动解析 token 与设备指纹。');
  }

  function updateStepper() {
    var step1Done = !!(parsed && parsed.has_token);
    var step2Done = step1Done;
    var step3Done = !busy && step1Done && $('confirmChk').checked;

    var nodes = document.querySelectorAll('#stepper .stepper-item');
    for (var i = 0; i < nodes.length; i++) {
      var n = Number(nodes[i].dataset.step);
      nodes[i].classList.remove('active', 'done');
      if (n === 1) {
        nodes[i].classList.add(step1Done ? 'done' : 'active');
      } else if (n === 2) {
        nodes[i].classList.add(step2Done ? 'done' : (step1Done ? 'active' : 'pending'));
      } else if (n === 3) {
        if (step3Done) nodes[i].classList.add('done');
        else if (step1Done) nodes[i].classList.add('active');
      }
    }
  }

  function updateDeviceHint() {
    var box = $('deviceHint');
    if (parsed && parsed.has_token && parsed.device_name) {
      box.className = 'device-hint is-override';
      box.textContent = '已从抓包识别机型：' + parsed.device_name + '（将优先使用抓包设备信息）。';
      return;
    }
    var sel = $('modelSel').value || U.DEFAULT_MODEL;
    var m = U.DEVICE_MODEL_MAP[sel] || {};
    box.className = 'device-hint';
    box.textContent = '当前将使用：' + sel + (m.sys ? '（Android ' + m.sys + '）' : '') + ' + 随机生成的 64 位 deviceId。';
  }

  function updateButton() {
    var raw = ($('capIn').value || '').trim();
    var ready = !busy && !!raw && !!(parsed && parsed.has_token) && $('confirmChk').checked;
    $('goBtn').disabled = !ready;

    var hint;
    if (busy) hint = '正在实时上传中，请保持本页面打开…';
    else if (!raw) hint = '请先在第 1 步粘贴抓包内容或 ACCESS_TOKEN。';
    else if (!parsed || !parsed.has_token) hint = '还没有识别到有效 token，请检查粘贴内容。';
    else if (!$('confirmChk').checked) hint = '请勾选上方「我确认」复选框后再开始上传。';
    else hint = '参数就绪，点击上方按钮并二次确认即可开始。';
    $('hintBox').textContent = hint;
    updateStepper();
  }

  function addLine(html, cls) {
    var div = document.createElement('div');
    div.className = 'log-line' + (cls ? ' ' + cls : '');
    div.innerHTML = html;
    $('logBox').appendChild(div);
    return div;
  }

  function setProgress(pct, label, meta) {
    var p = Math.max(0, Math.min(100, Math.round(pct || 0)));
    $('progressFill').style.width = p + '%';
    $('progressPct').textContent = p + '%';
    if (label != null) $('progressLabel').textContent = label;
    if (meta != null) $('progressMeta').textContent = meta;
  }

  /* ---------- Capture Parsing ---------- */
  function renderParseSummary(r) {
    if (!r.has_token) {
      setParseBox(
        'warn',
        '<div class="parse-head">未找到 token</div>' +
        '<div>已解析到部分设备字段，但缺少 <code>token</code>。请粘贴包含 token 的完整请求头，或直接粘贴单条 ACCESS_TOKEN。</div>'
      );
      return;
    }
    var modelVal = r.device_name || '将使用第 2 步所选机型';
    var modelSrc = r.device_name ? '<span class="badge ok">抓包</span>' : '<span class="badge">默认/自选</span>';
    var devVal = r.device_id ? (String(r.device_id).slice(0, 14) + '…') : '自动随机 64 位';
    var devSrc = r.device_id ? '<span class="badge ok">抓包</span>' : '<span class="badge">随机</span>';
    var verVal = (r.app_version || '3.6.8') + ' / Android ' + (r.sys_version || '默认');

    setParseBox(
      'ok',
      '<div class="parse-head">已自动识别凭据</div>' +
      '<div class="parse-grid">' +
        '<div class="parse-kv"><span class="parse-kv-k"><span>Token</span><span class="badge ok">就绪</span></span><span class="parse-kv-v">' + U.escHtml(r.token_masked || '已读取') + '</span></div>' +
        '<div class="parse-kv"><span class="parse-kv-k"><span>机型</span>' + modelSrc + '</span><span class="parse-kv-v">' + U.escHtml(modelVal) + '</span></div>' +
        '<div class="parse-kv"><span class="parse-kv-k"><span>Device ID</span>' + devSrc + '</span><span class="parse-kv-v">' + U.escHtml(devVal) + '</span></div>' +
        '<div class="parse-kv"><span class="parse-kv-k"><span>版本 / 系统</span><span class="badge">' + (r.sys_version ? '抓包' : '默认') + '</span></span><span class="parse-kv-v">' + U.escHtml(verVal) + '</span></div>' +
      '</div>'
    );
  }

  async function doParse(raw) {
    var seq = ++parseSeq;
    try {
      var r = await U.postJson('/api/quick/parse', { input: raw }, '抓包解析接口');
      if (seq !== parseSeq) return;
      if (!r.ok) {
        parsed = null;
        parsedRaw = '';
        setParseBox('err', '<div class="parse-head">识别失败</div><div>' + U.escHtml(r.error || '无法识别这段内容') + '</div>');
      } else {
        parsed = r;
        parsedRaw = r.has_token ? raw : '';
        renderParseSummary(r);
      }
    } catch (e) {
      if (seq !== parseSeq) return;
      parsed = null;
      parsedRaw = '';
      setParseBox('err', '<div class="parse-head">解析异常</div><div>' + U.escHtml(e.message || '识别失败') + '</div>');
    }
    updateDeviceHint();
    updateButton();
  }

  function scheduleParse(immediate) {
    clearTimeout(parseTimer);
    var raw = ($('capIn').value || '').trim();
    if (!raw) {
      parsed = null;
      parsedRaw = '';
      parseSeq++;
      idleParseBox();
      updateDeviceHint();
      updateButton();
      return;
    }
    parsed = null;
    parsedRaw = '';
    setParseBox('idle', '正在识别输入内容…');
    updateButton();
    if (immediate) doParse(raw);
    else parseTimer = setTimeout(function () { doParse(raw); }, 320);
  }

  /* ---------- Input / Paste / File Drop Events ---------- */
  $('capIn').addEventListener('input', function () { scheduleParse(false); });
  $('modelSel').addEventListener('change', function () {
    renderModelGrid();
    updateDeviceHint();
    updateStepper();
  });
  $('confirmChk').addEventListener('change', updateButton);

  $('clearBtn').addEventListener('click', function () {
    $('capIn').value = '';
    $('capIn').focus();
    scheduleParse(true);
    U.toast('已清空输入内容', 'info', 1800);
  });

  $('pasteBtn').addEventListener('click', async function () {
    if (!navigator.clipboard || !navigator.clipboard.readText) {
      U.toast('当前浏览器不支持自动读取剪贴板，请直接 Ctrl+V 粘贴', 'warn');
      $('capIn').focus();
      return;
    }
    try {
      var text = await navigator.clipboard.readText();
      if (!text || !text.trim()) {
        U.toast('剪贴板为空', 'warn', 1800);
        return;
      }
      $('capIn').value = text.trim();
      scheduleParse(true);
      U.toast('已从剪贴板粘贴', 'ok', 1800);
    } catch (e) {
      U.toast('未授予剪贴板权限，请直接 Ctrl+V 粘贴', 'warn');
      $('capIn').focus();
    }
  });

  async function importFile(file) {
    if (!file) return;
    if (file.size > 2 * 1024 * 1024) {
      U.toast('文件过大（超过 2 MB），请确认选择了抓包文本', 'err');
      return;
    }
    try {
      var text = await file.text();
      $('capIn').value = text.trim();
      scheduleParse(true);
      U.toast('已导入文件：' + file.name, 'ok', 2200);
    } catch (e) {
      U.toast('读取文件失败：' + e.message, 'err');
    }
  }

  $('fileBtn').addEventListener('click', function () { $('fileIn').click(); });
  $('fileIn').addEventListener('change', function () {
    if (this.files && this.files[0]) importFile(this.files[0]);
    this.value = '';
  });

  var dz = $('capDropzone');
  dz.addEventListener('dragover', function (e) {
    e.preventDefault();
    dz.classList.add('is-dragover');
  });
  dz.addEventListener('dragleave', function (e) {
    if (e.target === dz || !dz.contains(e.relatedTarget)) {
      dz.classList.remove('is-dragover');
    }
  });
  dz.addEventListener('drop', function (e) {
    e.preventDefault();
    dz.classList.remove('is-dragover');
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) {
      importFile(e.dataTransfer.files[0]);
    }
  });

  /* ---------- Upload Execution ---------- */
  function finishResult(data) {
    var box = document.createElement('div');
    var msg = data.finish_msg || data.error || '';
    if (data.qualified === 'Y') {
      box.className = 'result-card';
      box.innerHTML =
        '<div class="result-title">上传成功，已合格入库</div>' +
        '<div class="result-meta">' +
          'record_id：<code>' + U.escHtml(data.record_id || '-') + '</code><br>' +
          '记录时间：' + U.escHtml(data.record_start_time || '-') + ' → ' + U.escHtml(data.record_end_time || '-') +
          (msg ? '<br>' + U.escHtml(msg) : '') +
        '</div>';
      setProgress(100, '完成', '已收到服务端合格回执');
      U.toast('上传成功，已合格入库', 'ok', 4200);
    } else {
      var title = (data.error && data.qualified !== 'N') ? '上传失败' : '已上传但未判定合格';
      box.className = 'result-card err';
      box.innerHTML =
        '<div class="result-title">' + title + '</div>' +
        '<div class="result-meta">' +
          U.escHtml(msg || '服务器未返回合格结果') +
          (data.record_id ? '<br>record_id：<code>' + U.escHtml(data.record_id) + '</code>' : '') +
        '</div>';
      U.toast(title, 'err', 4200);
    }
    $('logBox').appendChild(box);
  }

  $('goBtn').addEventListener('click', async function () {
    if (busy) return;
    var raw = ($('capIn').value || '').trim();
    if (!raw || !$('confirmChk').checked) {
      updateButton();
      return;
    }

    var ok = await U.confirmModal({
      title: '确认向生产服务器上传',
      message: '即将生成一条 2.00 km、T3 随机打卡跑步记录并按实时节奏推送至校园服务端。提交后记录无法删除或回滚，是否继续？',
      detail: '目标：' + targetBase,
      confirmText: '确认开始上传',
      cancelText: '再检查一下',
      danger: true,
    });
    if (!ok) return;

    busy = true;
    updateButton();
    $('logBox').innerHTML = '';
    $('progressWrap').hidden = false;
    setProgress(2, '准备中…', '正在校验凭据与参数');
    $('goBtnLabel').textContent = '正在上传，请保持页面打开…';

    try {
      clearTimeout(parseTimer);
      if (!parsed || parsedRaw !== raw || !parsed.has_token) {
        setProgress(3, '正在识别抓包内容…', '调用本地解析接口');
        await doParse(raw);
        if (!parsed || !parsed.has_token) {
          throw new Error('没有识别到有效 token，请检查粘贴内容');
        }
      }

      var sel = $('modelSel').value;
      var picked = U.DEVICE_MODEL_MAP[sel] || {};
      var device_name = parsed.device_name || sel || U.DEFAULT_MODEL;
      var tableModel = U.DEVICE_MODEL_MAP[device_name] || {};
      var device_id = parsed.device_id || U.randomHex(64);
      var sys_version = parsed.sys_version || tableModel.sys || picked.sys || '17';
      var app_version = parsed.app_version || '3.6.8';
      var user_agent = parsed.user_agent || 'okhttp/4.9.1';
      var device_profile = U.profileForModel(device_name);

      addLine(
        '已识别 token（' + U.escHtml(parsed.token_masked || 'ok') + '） · 机型 ' + U.escHtml(device_name) +
        ' · deviceId ' + U.escHtml(device_id.slice(0, 10)) + '…' + (parsed.device_id ? '（来自抓包）' : '（随机生成）'),
        'ok'
      );
      addLine('正在生成 2.00 km 轨迹并提交后台上传任务…');
      setProgress(5, '正在生成轨迹…', '按物理流形与实时节奏初始化');

      var params = {
        scene: 'stadium',
        engine: 'real',
        ra_type: 'T3',
        distance_m: 2000,
        pace: 6.2,
        pace_jitter: 0.08,
        cadence: 150,
        cadence_jitter: 0.06,
        sample_seconds: 2,
        pause_prob: 0.42,
        select_checkpoints: 5,
        card_range_m: 20,
        lane_mode: 'balanced',
        wander: 0.65,
        cp_eccentricity: 0.55,
        device_profile: device_profile,
        seed: String(Math.floor(Math.random() * 1000000000)),
      };
      var target = {
        base: targetBase,
        token: parsed.token,
        key_profile: 'official',
        time_anchor: 'server',
        pace_mode: 'realtime',
        allow_non_test_target: true,
        device_id: device_id,
        device_name: device_name,
        app_version: app_version,
        sys_version: sys_version,
        user_agent: user_agent,
      };

      var payload = Object.assign({}, params, { target: target, confirm: 'PRODUCTION_WRITE_CONFIRMED' });
      var start = await U.postJson('/api/push/prod', payload, '生产推送接口');
      if (!start.ok) throw new Error(start.error || '生产推送启动失败');

      var data = null;
      if (!start.job_id) {
        data = start;
      } else {
        var jobId = start.job_id;
        var estTotalSec = Math.max(60, Number(start.estimated_duration_s) || 720);
        var latestBatchDone = 0;
        var latestBatchTotal = Number(start.total_batches) || 0;
        var lastLoggedBatch = 0;
        jobStartMs = Date.now();
        var estMin = Math.max(1, Math.round(estTotalSec / 60));
        addLine('上传任务已启动（job=' + U.escHtml(jobId) + '），目标：' + U.escHtml(start.target_base || targetBase));
        setProgress(
          6,
          latestBatchTotal > 0 ? ('正在实时上传（批次 0 / ' + latestBatchTotal + '）…') : '正在实时上传…',
          '已等待 0 分 00 秒 / 约 ' + estMin + ' 分钟'
        );
        if (progressTimer) clearInterval(progressTimer);
        progressTimer = setInterval(function () {
          var elapsed = Math.floor((Date.now() - jobStartMs) / 1000);
          var timePct = 6 + (elapsed / estTotalSec) * 93;
          var batchPct = latestBatchTotal > 0 ? (6 + (latestBatchDone / latestBatchTotal) * 90) : 0;
          var pct = Math.min(99, Math.round(Math.max(timePct, batchPct)));
          var remain = Math.max(0, estTotalSec - elapsed);
          var lbl = latestBatchTotal > 0
            ? ('正在实时上传（批次 ' + latestBatchDone + ' / ' + latestBatchTotal + '）…')
            : '正在实时上传…';
          setProgress(
            pct,
            lbl,
            '已等待 ' + U.fmtElapsed(elapsed) + ' · 预计剩余约 ' + U.fmtElapsed(remain)
          );
        }, 1000);

        for (var k = 0; k < 1200; k++) {
          await U.sleep(3000);
          var st = await U.getJson('/api/push/prod/status?id=' + encodeURIComponent(jobId), '上传状态接口');
          if (!st.ok) throw new Error(st.error || '查询上传状态失败');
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
              var cls = ls.error ? 'err' : (ls.business_error ? 'warn' : '');
              addLine(
                '批次 ' + latestBatchDone + '/' + (latestBatchTotal || '?') + ' 已上报（' +
                (ls.points || 0) + ' 点，HTTP ' + (ls.http == null ? '-' : ls.http) + '）',
                cls
              );
              lastLoggedBatch = latestBatchDone;
            }
          }
          if (st.done) {
            data = st.result;
            break;
          }
        }
        clearInterval(progressTimer);
        progressTimer = null;
      }

      if (!data) throw new Error('等待超时：任务可能仍在后台执行，请稍后刷新查看');
      finishResult(data);
    } catch (err) {
      var errMsg = err && err.message ? err.message : String(err);
      addLine('错误：' + U.escHtml(errMsg), 'err');
      setProgress(0, '未完成', errMsg.slice(0, 80));
      U.toast(errMsg, 'err', 4200);
    } finally {
      if (progressTimer) {
        clearInterval(progressTimer);
        progressTimer = null;
      }
      busy = false;
      $('goBtnLabel').textContent = '开始一键上传';
      updateButton();
    }
  });

  /* ---------- LAN Auto-Capture Proxy ---------- */
  function stopCapturePolling() {
    if (capturePollTimer) {
      clearInterval(capturePollTimer);
      capturePollTimer = null;
    }
  }

  function renderCaptureStatus(st) {
    var box = $('autoCapBox');
    var activeBox = $('autoCapActive');
    var startBtn = $('autoCapStartBtn');
    var hint = $('autoCapHint');
    if (!box || !activeBox) return;

    var isRunning = !!(st && st.active);
    box.classList.toggle('is-running', isRunning);
    activeBox.hidden = !isRunning;
    startBtn.hidden = isRunning;

    if (isRunning) {
      var ipSel = $('autoCapIpSel');
      var ips = (st.lan_ips && st.lan_ips.length) ? st.lan_ips : [st.primary_ip || '127.0.0.1'];
      var curVal = ipSel.value;
      ipSel.innerHTML = '';
      for (var i = 0; i < ips.length; i++) {
        var opt = document.createElement('option');
        opt.value = ips[i];
        opt.textContent = ips[i];
        ipSel.appendChild(opt);
      }
      if (curVal && ips.indexOf(curVal) >= 0) ipSel.value = curVal;
      $('autoCapPort').textContent = String(st.port || 8888);
      $('autoCapMeta').textContent =
        '监听中 · 剩余 ' + (st.remaining_s || 0) + 's · 已经过 ' + (st.requests_seen || 0) + ' 个请求';
      hint.textContent = '代理已开启：请在手机 Wi-Fi 中配置下方 IP 与端口，然后打开云运动 App 刷新首页。';
    } else if (st && st.captured && st.captured.has_token) {
      hint.textContent = '已自动抓到云运动凭据并关闭代理！请记得将手机 Wi-Fi 代理改回「无」。';
    } else {
      hint.innerHTML = '手机与电脑连同一 Wi-Fi，临时走本机 HTTP 代理刷新一下云运动 App，自动提取 HFUT <code>/m-api/</code> 凭据并立刻关闭代理（HTTPS 流量原样透传）。';
    }
  }

  async function pollCaptureStatus() {
    try {
      var st = await U.getJson('/api/capture/status', '自动抓包状态');
      if (!st.ok) return;
      renderCaptureStatus(st);
      if (st.captured && st.captured.has_token) {
        stopCapturePolling();
        var capObj = st.captured.capture_json || { headers: { token: st.captured.token }, url: st.captured.capture_url || '' };
        $('capIn').value = JSON.stringify(capObj, null, 2);
        await U.postJson('/api/capture/clear', {}, '清理抓包缓存').catch(function () {});
        await doParse($('capIn').value.trim());
        U.toast('已自动抓到凭据并关闭代理，请将手机代理改回「无」', 'ok', 5000);
      } else if (!st.active) {
        stopCapturePolling();
        U.toast('自动抓包已停止', 'info', 2200);
      }
    } catch (e) {
      stopCapturePolling();
    }
  }

  $('autoCapStartBtn').addEventListener('click', async function () {
    var btn = $('autoCapStartBtn');
    btn.disabled = true;
    try {
      var st = await U.postJson('/api/capture/start', { port: 8888, timeout_s: 180 }, '开启自动抓包');
      if (!st.ok) throw new Error(st.error || '无法启动自动抓包代理');
      renderCaptureStatus(st);
      stopCapturePolling();
      capturePollTimer = setInterval(pollCaptureStatus, 1200);
      U.toast('已开启局域网代理 ' + (st.primary_ip || '127.0.0.1') + ':' + st.port, 'ok', 3000);
    } catch (err) {
      U.toast(err.message || '启动自动抓包失败', 'err', 3500);
    } finally {
      btn.disabled = false;
    }
  });

  $('autoCapStopBtn').addEventListener('click', async function () {
    stopCapturePolling();
    try {
      var st = await U.postJson('/api/capture/stop', {}, '停止自动抓包');
      renderCaptureStatus(st);
      U.toast('已关闭自动抓包代理', 'info', 2000);
    } catch (err) {
      U.toast(err.message || '停止失败', 'err');
    }
  });

  $('copyCapHostBtn').addEventListener('click', async function () {
    var ok = await U.copyToClipboard($('autoCapIpSel').value || '');
    U.toast(ok ? '已复制代理 IP' : '复制失败', ok ? 'ok' : 'warn', 1600);
  });
  $('copyCapPortBtn').addEventListener('click', async function () {
    var ok = await U.copyToClipboard($('autoCapPort').textContent || '');
    U.toast(ok ? '已复制代理端口' : '复制失败', ok ? 'ok' : 'warn', 1600);
  });

  // Init
  renderModelGrid();
  updateDeviceHint();
  updateButton();
  U.getJson('/api/capture/status', '自动抓包状态').then(function (st) {
    if (st && st.ok && st.active) {
      renderCaptureStatus(st);
      capturePollTimer = setInterval(pollCaptureStatus, 1200);
    }
  }).catch(function () {});
})();
