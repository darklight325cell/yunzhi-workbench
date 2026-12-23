/* Yunzhi Workbench — Shared Frontend Utilities (window.YZShared) */
(function (global) {
  'use strict';

  var THEME_KEY = 'yz_theme';

  var DEVICE_MODELS = [
    { id: 'HONOR(XXX-AN10)', label: 'HONOR', model: 'XXX-AN10', sys: '17', profile: 'honor_kirin', tag: '默认' },
    { id: 'Xiaomi(2211133C)', label: 'Xiaomi 13', model: '2211133C', sys: '14', profile: 'xiaomi_snapdragon', tag: '' },
    { id: 'HUAWEI(ALN-AL00)', label: 'HUAWEI', model: 'ALN-AL00', sys: '12', profile: 'huawei_harmony', tag: '' },
    { id: 'OPPO(PGEM10)', label: 'OPPO', model: 'PGEM10', sys: '14', profile: 'bbk_dimensity', tag: '' },
    { id: 'vivo(V2324A)', label: 'vivo', model: 'V2324A', sys: '14', profile: 'bbk_dimensity', tag: '' },
    { id: 'Redmi(23117RK66C)', label: 'Redmi', model: '23117RK66C', sys: '14', profile: 'xiaomi_snapdragon', tag: '' },
  ];

  var DEVICE_MODEL_MAP = {};
  for (var i = 0; i < DEVICE_MODELS.length; i++) {
    DEVICE_MODEL_MAP[DEVICE_MODELS[i].id] = DEVICE_MODELS[i];
  }

  var DEFAULT_MODEL = 'HONOR(XXX-AN10)';

  function profileForModel(name) {
    var s = String(name || '');
    if (/Xiaomi|Redmi/i.test(s)) return 'xiaomi_snapdragon';
    if (/HUAWEI/i.test(s)) return 'huawei_harmony';
    if (/vivo|OPPO/i.test(s)) return 'bbk_dimensity';
    return 'honor_kirin';
  }

  function escHtml(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function sleep(ms) {
    return new Promise(function (resolve) { setTimeout(resolve, ms); });
  }

  function randomHex(n) {
    var bytes = new Uint8Array(Math.ceil((n || 64) / 2));
    crypto.getRandomValues(bytes);
    return Array.prototype.map.call(bytes, function (b) {
      return ('0' + b.toString(16)).slice(-2);
    }).join('').slice(0, n || 64);
  }

  async function parseJsonResponse(resp, label) {
    var raw = await resp.text();
    try {
      return JSON.parse(raw);
    } catch (e) {
      var ct = (resp.headers && resp.headers.get('content-type')) || '?';
      var snip = String(raw).replace(/\s+/g, ' ').slice(0, 160);
      throw new Error(
        (label || '接口') + ' 返回了非 JSON（HTTP ' + resp.status + '，' + ct + '）：' + snip +
        ' ← 常见原因：旧版 yunzhi-workbench web 进程仍占用端口；请结束旧进程后重启'
      );
    }
  }

  async function getJson(url, label) {
    var resp = await fetch(url, { cache: 'no-store' });
    return parseJsonResponse(resp, label || url);
  }

  async function postJson(url, body, label) {
    var resp = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body == null ? {} : body),
    });
    return parseJsonResponse(resp, label || url);
  }

  function fmtDur(s) {
    var total = Math.max(0, Math.round(Number(s) || 0));
    var h = String(Math.floor(total / 3600)).padStart(2, '0');
    var m = String(Math.floor((total % 3600) / 60)).padStart(2, '0');
    var sec = String(total % 60).padStart(2, '0');
    return h + ':' + m + ':' + sec;
  }

  function fmtElapsed(sec) {
    var s = Math.max(0, Math.floor(Number(sec) || 0));
    var m = Math.floor(s / 60);
    var r = s % 60;
    return m + ' 分 ' + (r < 10 ? '0' : '') + r + ' 秒';
  }

  function fmtEpLocal(ep) {
    var d = new Date((Number(ep) || 0) * 1000);
    var p = function (n) { return String(n).padStart(2, '0'); };
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) +
      ' ' + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }

  function fmtEpInput(ep) {
    var d = new Date((Number(ep) || 0) * 1000);
    var p = function (n) { return String(n).padStart(2, '0'); };
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) +
      'T' + p(d.getHours()) + ':' + p(d.getMinutes());
  }

  async function copyToClipboard(text) {
    var s = String(text == null ? '' : text);
    if (navigator.clipboard && navigator.clipboard.writeText) {
      try {
        await navigator.clipboard.writeText(s);
        return true;
      } catch (e) {}
    }
    var ta = document.createElement('textarea');
    ta.value = s;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    ta.style.left = '-9999px';
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    ta.remove();
    return ok;
  }

  function downloadJson(name, obj) {
    var blob = new Blob([JSON.stringify(obj, null, 2)], { type: 'application/json;charset=utf-8' });
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 1500);
  }

  /* ---------- Toast Stack ---------- */
  var toastStack = null;
  function ensureToastStack() {
    if (toastStack && document.body.contains(toastStack)) return toastStack;
    toastStack = document.createElement('div');
    toastStack.className = 'yz-toast-stack';
    toastStack.setAttribute('aria-live', 'polite');
    document.body.appendChild(toastStack);
    return toastStack;
  }

  function toast(message, tone, durationMs) {
    var stack = ensureToastStack();
    var el = document.createElement('div');
    var cls = tone === 'ok' || tone === 'warn' || tone === 'err' || tone === 'info' ? tone : 'info';
    el.className = 'yz-toast ' + cls;
    el.innerHTML = '<span class="yz-toast-dot"></span><span>' + escHtml(message) + '</span>';
    stack.appendChild(el);
    var ms = typeof durationMs === 'number' ? durationMs : 2600;
    setTimeout(function () {
      el.classList.add('is-out');
      setTimeout(function () { el.remove(); }, 260);
    }, ms);
  }

  /* ---------- Accessible Confirmation Modal ---------- */
  function confirmModal(opts) {
    var o = opts || {};
    return new Promise(function (resolve) {
      var backdrop = document.createElement('div');
      backdrop.className = 'yz-modal-backdrop';
      var isDanger = !!o.danger;
      var iconSvg = isDanger
        ? '<svg class="ico ico-lg" viewBox="0 0 24 24"><path d="M12 9v4m0 4h.01M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0Z"/></svg>'
        : '<svg class="ico ico-lg" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 8v4m0 4h.01"/></svg>';
      var detailHtml = o.detail
        ? '<div class="yz-modal-detail">' + escHtml(o.detail) + '</div>'
        : '';
      backdrop.innerHTML =
        '<div class="yz-modal' + (isDanger ? ' is-danger' : '') + '" role="dialog" aria-modal="true" aria-labelledby="yzModalTitle">' +
          '<div class="yz-modal-head">' +
            '<div class="yz-modal-ico">' + iconSvg + '</div>' +
            '<h3 class="yz-modal-title" id="yzModalTitle">' + escHtml(o.title || '请确认操作') + '</h3>' +
          '</div>' +
          '<p class="yz-modal-body">' + escHtml(o.message || '') + '</p>' +
          detailHtml +
          '<div class="yz-modal-actions">' +
            '<button type="button" class="btn" data-act="cancel">' + escHtml(o.cancelText || '取消') + '</button>' +
            '<button type="button" class="btn ' + (isDanger ? 'btn-danger' : 'btn-primary') + '" data-act="ok">' + escHtml(o.confirmText || '确认') + '</button>' +
          '</div>' +
        '</div>';

      var settled = false;
      function close(val) {
        if (settled) return;
        settled = true;
        document.removeEventListener('keydown', onKey);
        backdrop.remove();
        resolve(val);
      }
      function onKey(e) {
        if (e.key === 'Escape') { e.preventDefault(); close(false); }
        else if (e.key === 'Enter' && document.activeElement && document.activeElement.dataset.act === 'cancel') {
          e.preventDefault(); close(false);
        }
      }
      backdrop.addEventListener('click', function (e) {
        if (e.target === backdrop) close(false);
      });
      backdrop.querySelector('[data-act="cancel"]').addEventListener('click', function () { close(false); });
      backdrop.querySelector('[data-act="ok"]').addEventListener('click', function () { close(true); });
      document.addEventListener('keydown', onKey);
      document.body.appendChild(backdrop);
      var focusBtn = backdrop.querySelector(isDanger ? '[data-act="cancel"]' : '[data-act="ok"]');
      if (focusBtn) focusBtn.focus();
    });
  }

  /* ---------- Theme Toggle (Dark Telemetry / Light Lab) ---------- */
  var SUN_SVG = '<svg class="ico" viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M4.93 19.07l1.41-1.41m11.32-11.32 1.41-1.41"/></svg>';
  var MOON_SVG = '<svg class="ico" viewBox="0 0 24 24"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79Z"/></svg>';

  function getSavedTheme() {
    try {
      var t = localStorage.getItem(THEME_KEY);
      if (t === 'light' || t === 'dark') return t;
    } catch (e) {}
    return 'dark';
  }

  function applyTheme(theme, buttonEl) {
    var next = theme === 'light' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    if (buttonEl) {
      buttonEl.innerHTML = next === 'light' ? MOON_SVG : SUN_SVG;
      buttonEl.title = next === 'light' ? '切换深色遥测主题' : '切换浅色实验室主题';
      buttonEl.setAttribute('aria-label', buttonEl.title);
    }
    return next;
  }

  function initThemeToggle(buttonEl, onChange) {
    applyTheme(getSavedTheme(), buttonEl);
    if (!buttonEl) return;
    buttonEl.addEventListener('click', function () {
      var cur = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
      var next = cur === 'light' ? 'dark' : 'light';
      applyTheme(next, buttonEl);
      try { localStorage.setItem(THEME_KEY, next); } catch (e) {}
      if (typeof onChange === 'function') onChange(next);
    });
  }

  /* ---------- Range Slider Dynamic Fill ---------- */
  function syncRangeFill(el) {
    if (!el || el.type !== 'range') return;
    var min = el.min === '' ? 0 : Number(el.min);
    var max = el.max === '' ? 100 : Number(el.max);
    var val = Number(el.value);
    var pct = max > min ? ((val - min) / (max - min)) * 100 : 0;
    pct = Math.max(0, Math.min(100, pct));
    el.style.setProperty('--pct', pct.toFixed(2) + '%');
  }

  function syncAllRanges(root) {
    var scope = root || document;
    var nodes = scope.querySelectorAll('input[type="range"]');
    for (var i = 0; i < nodes.length; i++) syncRangeFill(nodes[i]);
  }

  // Apply saved theme immediately so pages never flash wrong theme before init.
  applyTheme(getSavedTheme(), null);

  global.YZShared = {
    DEVICE_MODELS: DEVICE_MODELS,
    DEVICE_MODEL_MAP: DEVICE_MODEL_MAP,
    DEFAULT_MODEL: DEFAULT_MODEL,
    profileForModel: profileForModel,
    escHtml: escHtml,
    sleep: sleep,
    randomHex: randomHex,
    parseJsonResponse: parseJsonResponse,
    getJson: getJson,
    postJson: postJson,
    fmtDur: fmtDur,
    fmtElapsed: fmtElapsed,
    fmtEpLocal: fmtEpLocal,
    fmtEpInput: fmtEpInput,
    copyToClipboard: copyToClipboard,
    downloadJson: downloadJson,
    toast: toast,
    confirmModal: confirmModal,
    initThemeToggle: initThemeToggle,
    getSavedTheme: getSavedTheme,
    syncRangeFill: syncRangeFill,
    syncAllRanges: syncAllRanges,
  };
})(window);
