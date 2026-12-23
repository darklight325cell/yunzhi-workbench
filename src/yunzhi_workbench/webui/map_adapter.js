(function (global) {
  'use strict';

  const LS_KEY = 'yz_amap_cfg';
  const PI = Math.PI;
  const A_AXIS = 6378245.0;
  const EE = 0.00669342162296594323;

  const SPEED_TABLE = [
    [0, 2, 0xE9, 0x40, 0x32, 0xFF], [2, 3, 0xE9, 0x40, 0x32, 0xCC],
    [3, 4, 0xE9, 0x40, 0x32, 0x99], [4, 6, 0xE9, 0x40, 0x32, 0x66],
    [6, 7, 0xF8, 0xD8, 0x48, 0x66], [7, 8, 0xF8, 0xD8, 0x48, 0x99],
    [8, 9, 0xF8, 0xD8, 0x48, 0xCC], [9, 10, 0xF8, 0xD8, 0x48, 0xFF],
    [10, 12, 0x3B, 0xE6, 0x68, 0x4D], [12, 15, 0x3B, 0xE6, 0x68, 0x99],
    [15, 20, 0x3B, 0xE6, 0x68, 0xCC], [20, 1e9, 0x3B, 0xE6, 0x68, 0xFF],
  ];

  function paceColor(pace) {
    const val = Math.max(0.1, Number(pace) || 6.5);
    for (const [lo, hi, r, g, b, a] of SPEED_TABLE) {
      if (val >= lo && val < hi) return `rgba(${r},${g},${b},${(a / 255).toFixed(3)})`;
    }
    return 'rgba(248,216,72,0.85)';
  }

  function outOfChina(lon, lat) {
    return lon < 72.004 || lon > 137.8347 || lat < 0.8293 || lat > 55.8271;
  }

  function _dLat(x, y) {
    let r = -100.0 + 2.0 * x + 3.0 * y + 0.2 * y * y + 0.1 * x * y + 0.2 * Math.sqrt(Math.abs(x));
    r += (20.0 * Math.sin(6.0 * x * PI) + 20.0 * Math.sin(2.0 * x * PI)) * 2.0 / 3.0;
    r += (20.0 * Math.sin(y * PI) + 40.0 * Math.sin(y / 3.0 * PI)) * 2.0 / 3.0;
    r += (160.0 * Math.sin(y / 12.0 * PI) + 320.0 * Math.sin(y * PI / 30.0)) * 2.0 / 3.0;
    return r;
  }

  function _dLon(x, y) {
    let r = 300.0 + x + 2.0 * y + 0.1 * x * x + 0.1 * x * y + 0.1 * Math.sqrt(Math.abs(x));
    r += (20.0 * Math.sin(6.0 * x * PI) + 20.0 * Math.sin(2.0 * x * PI)) * 2.0 / 3.0;
    r += (20.0 * Math.sin(x * PI) + 40.0 * Math.sin(x / 3.0 * PI)) * 2.0 / 3.0;
    r += (150.0 * Math.sin(x / 12.0 * PI) + 300.0 * Math.sin(x / 30.0 * PI)) * 2.0 / 3.0;
    return r;
  }

  function wgs84ToGcj02(lon, lat) {
    if (outOfChina(lon, lat)) return [lon, lat];
    let dl = _dLat(lon - 105.0, lat - 35.0);
    let dg = _dLon(lon - 105.0, lat - 35.0);
    const radLat = (lat / 180.0) * PI;
    let magic = Math.sin(radLat);
    magic = 1.0 - EE * magic * magic;
    const sqrtM = Math.sqrt(magic);
    dl = (dl * 180.0) / ((A_AXIS * (1.0 - EE)) / (magic * sqrtM) * PI);
    dg = (dg * 180.0) / (A_AXIS / sqrtM * Math.cos(radLat) * PI);
    return [lon + dg, lat + dl];
  }

  function gcj02ToWgs84(lon, lat) {
    if (outOfChina(lon, lat)) return [lon, lat];
    let wLon = lon, wLat = lat;
    for (let i = 0; i < 3; i++) {
      const [gLon, gLat] = wgs84ToGcj02(wLon, wLat);
      wLon += lon - gLon;
      wLat += lat - gLat;
    }
    return [wLon, wLat];
  }

  function isWgsMode(mode) {
    return mode === 'osm_vec';
  }

  function toDisplayLonLat(lonGcj, latGcj, mode) {
    return isWgsMode(mode) ? gcj02ToWgs84(lonGcj, latGcj) : [lonGcj, latGcj];
  }

  function fromDisplayLonLat(lonDisp, latDisp, mode) {
    return isWgsMode(mode) ? wgs84ToGcj02(lonDisp, latDisp) : [lonDisp, latDisp];
  }

  function buildStadiumCoreRing() {
    const cLon = 117.206314, cLat = 31.773920, hs = 42.2, rCore = 24.5, th = 0.000387;
    const kx = 111422.8 * Math.cos(cLat * PI / 180);
    const ring = [];
    for (let i = 0; i < 48; i++) {
      let u, w;
      if (i < 16) {
        const a = (i / 15) * PI;
        u = rCore * Math.cos(a);
        w = hs + rCore * Math.sin(a);
      } else if (i < 32) {
        const a = ((i - 16) / 15) * PI;
        u = -rCore * Math.cos(a);
        w = -hs - rCore * Math.sin(a);
      } else {
        break;
      }
      const rx = u * Math.cos(th) + w * Math.sin(th);
      const ry = -u * Math.sin(th) + w * Math.cos(th);
      ring.push([cLon + rx / kx, cLat + ry / 110884.0]);
    }
    return ring;
  }

  function injectSharedStyles() {
    if (document.getElementById('yz-map-adapter-css')) return;
    const st = document.createElement('style');
    st.id = 'yz-map-adapter-css';
    st.textContent = `
      .yz-map-host{position:relative;width:100%;height:100%;overflow:hidden;background:#e6ebf0}
      .yz-lf-pane,.yz-amap-pane{position:absolute;inset:0;width:100%;height:100%;display:none}
      .yz-lf-pane.active,.yz-amap-pane.active{display:block}
      .yz-pick-active .leaflet-container,.yz-pick-active .amap-container{cursor:crosshair !important}
      .yz-pin-badge{width:28px;height:28px;border-radius:50%;display:flex;align-items:center;justify-content:center;
        color:#fff;font:700 12.5px/1 "Inter","Noto Sans SC",sans-serif;border:2.5px solid #fff;
        box-shadow:0 4px 12px rgba(0,0,0,.38);user-select:none}
      .yz-pin-start{background:#10b981}
      .yz-pin-start.editable{cursor:grab}
      .yz-pin-start.editable:active{cursor:grabbing}
      .yz-pin-end{background:#ef4444}
      .yz-pin-via{width:24px;height:24px;font-size:11px;background:#3b82f6;border-width:2px}
      .yz-pin-via.editable{cursor:pointer}
      .yz-cp-pin{width:16px;height:16px;border-radius:50%;background:#fff;display:flex;align-items:center;justify-content:center;
        box-shadow:0 2px 6px rgba(0,0,0,.34)}
      .yz-cp-pin i{display:block;width:9px;height:9px;border-radius:50%;background:#ef4444}
      .yz-key-mask{position:fixed;inset:0;background:rgba(5,8,14,.68);z-index:9999;display:flex;align-items:center;
        justify-content:center;padding:16px;backdrop-filter:blur(6px);font-family:var(--font-sans,"Noto Sans SC",system-ui,sans-serif)}
      .yz-key-dlg{width:410px;max-width:94vw;background:var(--surface,#121926);color:var(--text,#eef2f7);
        border:1px solid var(--border-strong,rgba(148,163,184,.26));border-radius:var(--radius-lg,16px);
        padding:20px 22px;box-shadow:var(--shadow-lg,0 24px 64px rgba(0,0,0,.55))}
      .yz-key-dlg h3{margin:0 0 8px;font-size:16px;font-weight:700}
      .yz-key-dlg p{margin:0 0 12px;font-size:12.5px;color:var(--muted,#7f90a7);line-height:1.55}
      .yz-key-dlg label{display:block;font-size:12px;font-weight:500;color:var(--text-secondary,#b9c5d6);margin:10px 0 4px}
      .yz-key-dlg input{width:100%;box-sizing:border-box;background:var(--surface-inset,#0a0f18);
        border:1px solid var(--border,rgba(148,163,184,.18));color:var(--text,#eef2f7);
        border-radius:8px;padding:8px 10px;font-size:12.5px;font-family:var(--font-mono,ui-monospace,Consolas,monospace)}
      .yz-key-dlg input:focus{outline:none;border-color:var(--accent,#3b82f6);box-shadow:0 0 0 3px var(--accent-soft,rgba(59,130,246,.16))}
      .yz-key-acts{display:flex;gap:8px;justify-content:flex-end;margin-top:16px}
      .yz-key-acts button{padding:7px 13px;border-radius:8px;border:1px solid var(--border,rgba(148,163,184,.22));
        background:var(--surface-2,#172030);color:var(--text,#eef2f7);cursor:pointer;font-size:12.5px;font-weight:600}
      .yz-key-acts button.primary{background:var(--accent,#3b82f6);border-color:var(--accent,#3b82f6);color:#fff}
    `;
    document.head.appendChild(st);
  }

  function loadCss(url, timeoutMs) {
    return new Promise((resolve, reject) => {
      const link = document.createElement('link');
      link.rel = 'stylesheet';
      link.href = url;
      let done = false;
      const timer = setTimeout(() => { if (!done) { done = true; link.remove(); reject(new Error('css timeout: ' + url)); } }, timeoutMs);
      link.onload = () => { if (!done) { done = true; clearTimeout(timer); resolve(); } };
      link.onerror = () => { if (!done) { done = true; clearTimeout(timer); link.remove(); reject(new Error('css err: ' + url)); } };
      document.head.appendChild(link);
    });
  }

  function loadScript(url, timeoutMs) {
    return new Promise((resolve, reject) => {
      const sc = document.createElement('script');
      sc.src = url;
      sc.async = true;
      let done = false;
      const timer = setTimeout(() => { if (!done) { done = true; sc.remove(); reject(new Error('js timeout: ' + url)); } }, timeoutMs);
      sc.onload = () => { if (!done) { done = true; clearTimeout(timer); resolve(); } };
      sc.onerror = () => { if (!done) { done = true; clearTimeout(timer); sc.remove(); reject(new Error('js err: ' + url)); } };
      document.head.appendChild(sc);
    });
  }

  const LEAFLET_CDNS = [
    ['https://registry.npmmirror.com/leaflet/1.9.4/files/dist/leaflet.css', 'https://registry.npmmirror.com/leaflet/1.9.4/files/dist/leaflet.js'],
    ['https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.css', 'https://cdn.jsdelivr.net/npm/leaflet@1.9.4/dist/leaflet.js'],
    ['https://unpkg.com/leaflet@1.9.4/dist/leaflet.css', 'https://unpkg.com/leaflet@1.9.4/dist/leaflet.js'],
  ];

  let leafletPromise = null;
  function ensureLeaflet() {
    if (global.L && typeof global.L.map === 'function') return Promise.resolve(global.L);
    if (leafletPromise) return leafletPromise;
    leafletPromise = (async () => {
      let lastErr = null;
      for (const [cssUrl, jsUrl] of LEAFLET_CDNS) {
        try {
          await loadCss(cssUrl, 2800);
          await loadScript(jsUrl, 2800);
          if (global.L && typeof global.L.map === 'function') return global.L;
        } catch (err) {
          lastErr = err;
        }
      }
      leafletPromise = null;
      throw lastErr || new Error('Leaflet CDN unavailable');
    })();
    return leafletPromise;
  }

  let amapLoadedKey = null;
  let amapPromise = null;
  function ensureAMapJS(key, securityJsCode) {
    const k = String(key || '').trim();
    if (!k) return Promise.reject(new Error('Missing AMap JS API Key'));
    if (global.AMap && amapLoadedKey === k) return Promise.resolve(global.AMap);
    if (amapPromise && amapLoadedKey === k) return amapPromise;
    amapLoadedKey = k;
    global._AMapSecurityConfig = { securityJsCode: String(securityJsCode || '').trim() };
    amapPromise = loadScript(
      `https://webapi.amap.com/maps?v=2.0&key=${encodeURIComponent(k)}`,
      6500
    ).then(() => {
      if (!global.AMap) throw new Error('AMap global unavailable');
      return global.AMap;
    }).catch(err => {
      amapPromise = null;
      throw err;
    });
    return amapPromise;
  }

  let envAmapCfg = { key: '', security_code: '' };
  function injectEnvConfig(cfg) {
    if (!cfg) return;
    if (cfg.key) envAmapCfg.key = String(cfg.key).trim();
    if (cfg.security_code) envAmapCfg.security_code = String(cfg.security_code).trim();
  }

  function getKeyConfig() {
    let stored = {};
    try {
      stored = JSON.parse(localStorage.getItem(LS_KEY) || '{}') || {};
    } catch (e) {}
    return {
      key: String(stored.key || envAmapCfg.key || '').trim(),
      security_code: String(stored.security_code || envAmapCfg.security_code || '').trim(),
    };
  }

  function setKeyConfig(key, securityCode) {
    try {
      if (!key) {
        localStorage.removeItem(LS_KEY);
      } else {
        localStorage.setItem(LS_KEY, JSON.stringify({
          key: String(key).trim(),
          security_code: String(securityCode || '').trim(),
        }));
      }
    } catch (e) {}
  }

  function openKeyModal(onSaved, onCancel) {
    injectSharedStyles();
    document.querySelectorAll('.yz-key-mask').forEach(el => el.remove());
    const cur = getKeyConfig();
    const mask = document.createElement('div');
    mask.className = 'yz-key-mask';
    mask.innerHTML = `
      <div class="yz-key-dlg">
        <h3>🧭 高德地图 JS API 2.0 配置</h3>
        <p>默认「高德标准 / 卫星影像 / OSM」均已<b>免 Key</b>直接呈现。<br>如需切换到高德官方 <code>AMap.Map</code> 2.0 矢量引擎，请填入高德开放平台 Web 端（JS API）Key：</p>
        <label>Web 端 Key (AMap Key)</label>
        <input id="yzAmapKeyIn" type="text" placeholder="例如 3a1b2c..." value="${cur.key.replace(/"/g, '&quot;')}">
        <label>安全密钥 (securityJsCode，可选)</label>
        <input id="yzAmapSecIn" type="text" placeholder="高德控制台安全密钥" value="${cur.security_code.replace(/"/g, '&quot;')}">
        <div class="yz-key-acts">
          <button type="button" id="yzKeyClear">清除</button>
          <button type="button" id="yzKeyCancel">取消</button>
          <button type="button" class="primary" id="yzKeySave">保存并启用</button>
        </div>
      </div>`;
    document.body.appendChild(mask);
    const close = () => mask.remove();
    mask.querySelector('#yzKeyCancel').onclick = () => { close(); if (onCancel) onCancel(); };
    mask.querySelector('#yzKeyClear').onclick = () => { setKeyConfig('', ''); close(); if (onCancel) onCancel(); };
    mask.querySelector('#yzKeySave').onclick = () => {
      const k = mask.querySelector('#yzAmapKeyIn').value.trim();
      const sec = mask.querySelector('#yzAmapSecIn').value.trim();
      setKeyConfig(k, sec);
      close();
      if (!k) { if (onCancel) onCancel(); return; }
      if (onSaved) onSaved({ key: k, security_code: sec });
    };
  }

  function splitRgbaColor(col) {
    const m = String(col || '').match(/^rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*([\d.]+)\s*\)$/i);
    if (!m) return { strokeColor: col || '#3be668', strokeOpacity: 1 };
    return { strokeColor: `rgb(${m[1]},${m[2]},${m[3]})`, strokeOpacity: Math.max(0, Math.min(1, parseFloat(m[4]) || 1)) };
  }

  function buildSegments(points) {
    const segs = [];
    if (!points || points.length < 2) return segs;
    let curColor = paceColor(points[0][3]);
    let curPts = [points[0]];
    for (let i = 1; i < points.length; i++) {
      const c = paceColor(points[i - 1][3]);
      if (c === curColor) {
        curPts.push(points[i]);
      } else {
        if (curPts.length >= 2) segs.push({ color: curColor, pts: curPts });
        curColor = c;
        curPts = [points[i - 1], points[i]];
      }
    }
    if (curPts.length >= 2) segs.push({ color: curColor, pts: curPts });
    return segs;
  }

  function create(hostEl, opts = {}) {
    injectSharedStyles();
    hostEl.classList.add('yz-map-host');
    const lfEl = document.createElement('div');
    lfEl.className = 'yz-lf-pane';
    const amapEl = document.createElement('div');
    amapEl.className = 'yz-amap-pane';
    hostEl.appendChild(lfEl);
    hostEl.appendChild(amapEl);

    const state = {
      mode: opts.initialMode || 'amap_vec',
      lastData: null,
      showFence: opts.showFence !== false,
      showObs: opts.showObs !== false,
      editableStart: !!opts.editableStart,
      pickMode: false,
      lfMap: null,
      lfRenderer: null,
      lfLayerGroup: null,
      lfTileLayers: [],
      lfHoverDot: null,
      lfPtsCache: [],
      amap: null,
      amapOverlays: [],
      amapHoverDot: null,
      amapPtsCache: [],
      lastDatumWgs: false,
      lfHasFitted: false,
      amapHasFitted: false,
      modeGen: 0,
    };

    function applyPaneVisibility() {
      const isJsApi = state.mode === 'amap_jsapi';
      const isOff = state.mode === 'vector_offline';
      lfEl.classList.toggle('active', !isOff && !isJsApi);
      amapEl.classList.toggle('active', !isOff && isJsApi);
    }

    function computeDataBoundsGcj(data) {
      const pts = [];
      for (const p of (data.points || [])) pts.push([p[0], p[1]]);
      for (const p of (data.fence || [])) pts.push([p[0], p[1]]);
      for (const p of (data.checkpoints || [])) pts.push([p[0], p[1]]);
      return pts;
    }

    function updateLfTiles(L) {
      for (const tl of state.lfTileLayers) {
        if (state.lfMap && state.lfMap.hasLayer(tl)) state.lfMap.removeLayer(tl);
      }
      state.lfTileLayers = [];
      if (state.mode === 'amap_sat') {
        const sat = L.tileLayer('https://webst0{s}.is.autonavi.com/appmaptile?style=6&x={x}&y={y}&z={z}', {
          subdomains: ['1', '2', '3', '4'], maxNativeZoom: 18, maxZoom: 20, attribution: '© 高德卫星',
        });
        const lbl = L.tileLayer('https://webst0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}', {
          subdomains: ['1', '2', '3', '4'], maxNativeZoom: 18, maxZoom: 20, opacity: 0.85,
        });
        sat.addTo(state.lfMap);
        lbl.addTo(state.lfMap);
        state.lfTileLayers.push(sat, lbl);
      } else if (state.mode === 'osm_vec') {
        const osm = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
          subdomains: ['a', 'b', 'c'], maxNativeZoom: 19, maxZoom: 20, attribution: '© OpenStreetMap',
        });
        osm.addTo(state.lfMap);
        state.lfTileLayers.push(osm);
      } else {
        const vec = L.tileLayer('https://webrd0{s}.is.autonavi.com/appmaptile?lang=zh_cn&size=1&scale=1&style=8&x={x}&y={y}&z={z}', {
          subdomains: ['1', '2', '3', '4'], maxNativeZoom: 18, maxZoom: 20, attribution: '© 高德地图',
        });
        vec.addTo(state.lfMap);
        state.lfTileLayers.push(vec);
      }
    }

    function bindLfEvents(L) {
      state.lfMap.on('click', ev => {
        const orig = ev.originalEvent || {};
        if (!state.pickMode && !orig.shiftKey && !orig.altKey) return;
        const [lonGcj, latGcj] = fromDisplayLonLat(ev.latlng.lng, ev.latlng.lat, state.mode);
        if (opts.onPickStart) opts.onPickStart(lonGcj, latGcj, { altKey: !!orig.altKey, shiftKey: !!orig.shiftKey });
      });
      state.lfMap.on('mousemove', ev => {
        if (!opts.onHoverPoint || !state.lfPtsCache.length) return;
        const ptMouse = state.lfMap.latLngToContainerPoint(ev.latlng);
        let best = null, bd = 18 * 18;
        for (const item of state.lfPtsCache) {
          const cp = state.lfMap.latLngToContainerPoint(item.latlng);
          const d2 = (cp.x - ptMouse.x) ** 2 + (cp.y - ptMouse.y) ** 2;
          if (d2 < bd) { bd = d2; best = item; }
        }
        if (best) {
          if (!state.lfHoverDot) {
            state.lfHoverDot = L.circleMarker(best.latlng, {
              radius: 5, color: '#fff', weight: 2, fillColor: '#2563eb', fillOpacity: 1, interactive: false,
            }).addTo(state.lfMap);
          } else {
            state.lfHoverDot.setLatLng(best.latlng);
          }
          opts.onHoverPoint(best, { x: ev.containerPoint.x, y: ev.containerPoint.y });
        } else {
          if (state.lfHoverDot) { state.lfMap.removeLayer(state.lfHoverDot); state.lfHoverDot = null; }
          opts.onHoverPoint(null, null);
        }
      });
      state.lfMap.on('mouseout', () => {
        if (state.lfHoverDot) { state.lfMap.removeLayer(state.lfHoverDot); state.lfHoverDot = null; }
        if (opts.onHoverPoint) opts.onHoverPoint(null, null);
      });
    }

    function renderLeafletData(data, doFit) {
      const L = global.L;
      if (!state.lfMap || !L) return;
      state.lfLayerGroup.clearLayers();
      state.lfPtsCache = [];
      if (state.lfHoverDot) { state.lfMap.removeLayer(state.lfHoverDot); state.lfHoverDot = null; }

      const mode = state.mode;
      const dispLL = (lon, lat) => {
        const [lo, la] = toDisplayLonLat(lon, lat, mode);
        return [la, lo];
      };

      if (state.showObs) {
        const obsList = (data.obstacles && data.obstacles.length) ? data.obstacles : [buildStadiumCoreRing()];
        const isCore = !(data.obstacles && data.obstacles.length);
        for (const ring of obsList) {
          if (!ring || ring.length < 3) continue;
          L.polygon(ring.map(p => dispLL(p[0], p[1])), {
            renderer: state.lfRenderer,
            color: isCore ? 'rgba(235,80,60,0.85)' : 'rgba(220,68,55,0.8)',
            weight: 2,
            dashArray: isCore ? '7,5' : null,
            fillColor: '#dc4437',
            fillOpacity: isCore ? 0.08 : 0.22,
            interactive: false,
          }).addTo(state.lfLayerGroup);
        }
      }

      if (state.showFence && data.fence && data.fence.length >= 3) {
        L.polygon(data.fence.map(p => dispLL(p[0], p[1])), {
          renderer: state.lfRenderer,
          color: '#22964a',
          weight: 2.2,
          dashArray: '8,6',
          fill: false,
          interactive: false,
        }).addTo(state.lfLayerGroup);
      }

      if (data.series_tracks && data.series_tracks.length > 1) {
        const sCols = ['rgba(47,124,246,0.52)', 'rgba(232,120,24,0.58)', 'rgba(139,92,246,0.62)'];
        for (let s = 0; s < data.series_tracks.length - 1; s++) {
          const tr = data.series_tracks[s].map(p => dispLL(p[0], p[1]));
          L.polyline(tr, {
            renderer: state.lfRenderer, color: sCols[s % sCols.length], weight: 4.5, interactive: false,
          }).addTo(state.lfLayerGroup);
        }
      }

      const rawPts = data.points || [];
      if (rawPts.length >= 2) {
        const fullLL = rawPts.map(p => dispLL(p[0], p[1]));
        L.polyline(fullLL, {
          renderer: state.lfRenderer, color: 'rgba(255,255,255,0.62)', weight: 8.5, lineCap: 'round', lineJoin: 'round', interactive: false,
        }).addTo(state.lfLayerGroup);
        for (const seg of buildSegments(rawPts)) {
          L.polyline(seg.pts.map(p => dispLL(p[0], p[1])), {
            renderer: state.lfRenderer, color: seg.color, weight: 5.5, lineCap: 'round', lineJoin: 'round', interactive: false,
          }).addTo(state.lfLayerGroup);
        }
        state.lfPtsCache = rawPts.map((p, idx) => ({ idx, raw: p, latlng: L.latLng(fullLL[idx][0], fullLL[idx][1]) }));
      }

      if (state.showFence && data.checkpoints) {
        const radM = data.card_range_m || 20;
        for (const cp of data.checkpoints) {
          const ll = dispLL(cp[0], cp[1]);
          L.circle(ll, {
            radius: radM, color: 'rgba(235,68,54,0.68)', weight: 1.5, dashArray: '5,4',
            fillColor: '#e94032', fillOpacity: 0.08, interactive: false,
          }).addTo(state.lfLayerGroup);
          L.marker(ll, {
            icon: L.divIcon({ className: '', html: '<div class="yz-cp-pin"><i></i></div>', iconSize: [16, 16], iconAnchor: [8, 8] }),
            interactive: false,
          }).addTo(state.lfLayerGroup);
        }
      }

      if (data.via_points && data.via_points.length) {
        const canRemoveVia = !!(state.editableStart && opts.onRemoveVia);
        data.via_points.forEach((vp, vIdx) => {
          const llV = dispLL(vp[0], vp[1]);
          const mkVia = L.marker(llV, {
            icon: L.divIcon({
              className: '',
              html: `<div class="yz-pin-badge yz-pin-via ${canRemoveVia ? 'editable' : ''}" title="途经锚点 ${vIdx + 1}${canRemoveVia ? '（点击移除）' : ''}">途${vIdx + 1}</div>`,
              iconSize: [24, 24], iconAnchor: [12, 12],
            }),
            interactive: canRemoveVia, zIndexOffset: 240,
          }).addTo(state.lfLayerGroup);
          if (canRemoveVia) {
            mkVia.on('click', ev => {
              L.DomEvent.stopPropagation(ev);
              opts.onRemoveVia(vIdx);
            });
          }
        });
      }
      if (data.end_point && data.end_point.length >= 2) {
        L.circle(dispLL(data.end_point[0], data.end_point[1]), {
          radius: 10, color: '#f24e3e', weight: 1.8, dashArray: '4,4', fill: false, interactive: false,
        }).addTo(state.lfLayerGroup);
      }

      if (rawPts.length >= 2) {
        const llEnd = dispLL(rawPts[rawPts.length - 1][0], rawPts[rawPts.length - 1][1]);
        L.marker(llEnd, {
          icon: L.divIcon({ className: '', html: '<div class="yz-pin-badge yz-pin-end">终</div>', iconSize: [28, 28], iconAnchor: [14, 14] }),
          interactive: false, zIndexOffset: 200,
        }).addTo(state.lfLayerGroup);

        const llStart = dispLL(rawPts[0][0], rawPts[0][1]);
        const startMk = L.marker(llStart, {
          draggable: state.editableStart,
          icon: L.divIcon({
            className: '',
            html: `<div class="yz-pin-badge yz-pin-start ${state.editableStart ? 'editable' : ''}" title="${state.editableStart ? '拖拽调整起跑点' : '起点'}">始</div>`,
            iconSize: [28, 28], iconAnchor: [14, 14],
          }),
          zIndexOffset: 300,
        }).addTo(state.lfLayerGroup);
        if (state.editableStart && opts.onPickStart) {
          startMk.on('dragend', ev => {
            const p = ev.target.getLatLng();
            const [lonGcj, latGcj] = fromDisplayLonLat(p.lng, p.lat, state.mode);
            opts.onPickStart(lonGcj, latGcj, { forceMode: 'start' });
          });
        }
      }

      if (doFit) {
        const allGcj = computeDataBoundsGcj(data);
        if (allGcj.length) {
          const b = L.latLngBounds(allGcj.map(p => dispLL(p[0], p[1])));
          state.lfMap.fitBounds(b, { padding: [32, 32], maxZoom: 18 });
          state.lfHasFitted = true;
        }
      }
    }

    function renderAMapData(data, doFit) {
      const AMap = global.AMap;
      if (!state.amap || !AMap) return;
      if (state.amapOverlays.length) { state.amap.remove(state.amapOverlays); state.amapOverlays = []; }
      state.amapPtsCache = [];
      if (state.amapHoverDot) { state.amap.remove(state.amapHoverDot); state.amapHoverDot = null; }

      if (state.showObs) {
        const obsList = (data.obstacles && data.obstacles.length) ? data.obstacles : [buildStadiumCoreRing()];
        const isCore = !(data.obstacles && data.obstacles.length);
        for (const ring of obsList) {
          if (!ring || ring.length < 3) continue;
          state.amapOverlays.push(new AMap.Polygon({
            path: ring.map(p => [p[0], p[1]]),
            strokeColor: '#dc4437', strokeWeight: 2, strokeStyle: isCore ? 'dashed' : 'solid',
            fillColor: '#dc4437', fillOpacity: isCore ? 0.08 : 0.22, bubble: true,
          }));
        }
      }

      if (state.showFence && data.fence && data.fence.length >= 3) {
        state.amapOverlays.push(new AMap.Polygon({
          path: data.fence.map(p => [p[0], p[1]]),
          strokeColor: '#22964a', strokeWeight: 2.2, strokeStyle: 'dashed', fillOpacity: 0, bubble: true,
        }));
      }

      if (data.series_tracks && data.series_tracks.length > 1) {
        const sCols = [['#2f7cf6', 0.52], ['#e87818', 0.58], ['#8b5cf6', 0.62]];
        for (let s = 0; s < data.series_tracks.length - 1; s++) {
          const [sc, so] = sCols[s % sCols.length];
          state.amapOverlays.push(new AMap.Polyline({
            path: data.series_tracks[s].map(p => [p[0], p[1]]),
            strokeColor: sc, strokeOpacity: so, strokeWeight: 4.5, lineCap: 'round', lineJoin: 'round', bubble: true,
          }));
        }
      }

      const rawPts = data.points || [];
      if (rawPts.length >= 2) {
        state.amapOverlays.push(new AMap.Polyline({
          path: rawPts.map(p => [p[0], p[1]]),
          strokeColor: '#ffffff', strokeOpacity: 0.65, strokeWeight: 8.5, lineCap: 'round', lineJoin: 'round', bubble: true,
        }));
        for (const seg of buildSegments(rawPts)) {
          const { strokeColor, strokeOpacity } = splitRgbaColor(seg.color);
          state.amapOverlays.push(new AMap.Polyline({
            path: seg.pts.map(p => [p[0], p[1]]),
            strokeColor, strokeOpacity, strokeWeight: 5.5, lineCap: 'round', lineJoin: 'round', bubble: true,
          }));
        }
        state.amapPtsCache = rawPts.map((p, idx) => ({ idx, raw: p, lnglat: new AMap.LngLat(p[0], p[1]) }));
      }

      if (state.showFence && data.checkpoints) {
        const radM = data.card_range_m || 20;
        for (const cp of data.checkpoints) {
          state.amapOverlays.push(new AMap.Circle({
            center: [cp[0], cp[1]], radius: radM, strokeColor: '#eb4436', strokeWeight: 1.5,
            strokeStyle: 'dashed', fillColor: '#e94032', fillOpacity: 0.08, bubble: true,
          }));
          state.amapOverlays.push(new AMap.Marker({
            position: [cp[0], cp[1]], content: '<div class="yz-cp-pin"><i></i></div>', offset: new AMap.Pixel(-8, -8),
          }));
        }
      }

      if (data.via_points && data.via_points.length) {
        const canRemoveVia = !!(state.editableStart && opts.onRemoveVia);
        data.via_points.forEach((vp, vIdx) => {
          const mkVia = new AMap.Marker({
            position: [vp[0], vp[1]],
            content: `<div class="yz-pin-badge yz-pin-via ${canRemoveVia ? 'editable' : ''}" title="途经锚点 ${vIdx + 1}${canRemoveVia ? '（点击移除）' : ''}">途${vIdx + 1}</div>`,
            offset: new AMap.Pixel(-12, -12), zIndex: 130,
          });
          if (canRemoveVia) mkVia.on('click', () => opts.onRemoveVia(vIdx));
          state.amapOverlays.push(mkVia);
        });
      }
      if (data.end_point && data.end_point.length >= 2) {
        state.amapOverlays.push(new AMap.Circle({
          center: [data.end_point[0], data.end_point[1]], radius: 10,
          strokeColor: '#f24e3e', strokeWeight: 1.8, strokeStyle: 'dashed', fillOpacity: 0, bubble: true,
        }));
      }

      if (rawPts.length >= 2) {
        const pEnd = rawPts[rawPts.length - 1];
        state.amapOverlays.push(new AMap.Marker({
          position: [pEnd[0], pEnd[1]],
          content: '<div class="yz-pin-badge yz-pin-end">终</div>',
          offset: new AMap.Pixel(-14, -14), zIndex: 120,
        }));
        const pStart = rawPts[0];
        const mkStart = new AMap.Marker({
          position: [pStart[0], pStart[1]],
          draggable: state.editableStart,
          content: `<div class="yz-pin-badge yz-pin-start ${state.editableStart ? 'editable' : ''}">始</div>`,
          offset: new AMap.Pixel(-14, -14), zIndex: 140,
        });
        if (state.editableStart && opts.onPickStart) {
          mkStart.on('dragend', ev => {
            opts.onPickStart(ev.lnglat.getLng(), ev.lnglat.getLat(), { forceMode: 'start' });
          });
        }
        state.amapOverlays.push(mkStart);
      }

      if (state.amapOverlays.length) state.amap.add(state.amapOverlays);
      if (doFit && state.amapOverlays.length) {
        state.amap.setFitView(state.amapOverlays, false, [36, 36, 36, 36], 18);
        state.amapHasFitted = true;
      }
    }

    async function setMode(nextMode) {
      const myGen = ++state.modeGen;
      const prevMode = state.mode;
      const nextWgs = isWgsMode(nextMode);

      if (nextMode === 'vector_offline') {
        state.mode = 'vector_offline';
        applyPaneVisibility();
        return true;
      }

      if (nextMode === 'amap_jsapi') {
        const cfg = getKeyConfig();
        if (!cfg.key) throw new Error('NO_AMAP_KEY');
        let AMap;
        try {
          AMap = await ensureAMapJS(cfg.key, cfg.security_code);
        } catch (err) {
          if (myGen === state.modeGen) {
            state.mode = prevMode;
            applyPaneVisibility();
          }
          throw err;
        }
        if (myGen !== state.modeGen) return false;
        state.mode = nextMode;
        applyPaneVisibility();
        if (!state.amap) {
          state.amap = new AMap.Map(amapEl, {
            center: [117.206314, 31.773920], zoom: 17, zooms: [11, 20],
            viewMode: '2D', animateEnable: false,
          });
          state.amap.on('click', ev => {
            const orig = ev.originEvent || {};
            if (!state.pickMode && !orig.shiftKey && !orig.altKey) return;
            if (opts.onPickStart) opts.onPickStart(ev.lnglat.getLng(), ev.lnglat.getLat(), { altKey: !!orig.altKey, shiftKey: !!orig.shiftKey });
          });
          state.amap.on('mousemove', ev => {
            if (!opts.onHoverPoint || !state.amapPtsCache.length) return;
            const mp = ev.pixel;
            let best = null, bd = 18 * 18;
            for (const item of state.amapPtsCache) {
              const cp = state.amap.lngLatToContainer(item.lnglat);
              const d2 = (cp.x - mp.x) ** 2 + (cp.y - mp.y) ** 2;
              if (d2 < bd) { bd = d2; best = item; }
            }
            if (best) {
              if (!state.amapHoverDot) {
                state.amapHoverDot = new AMap.CircleMarker({
                  center: best.lnglat, radius: 5, strokeColor: '#fff', strokeWeight: 2,
                  fillColor: '#2563eb', fillOpacity: 1, zIndex: 200,
                });
                state.amap.add(state.amapHoverDot);
              } else {
                state.amapHoverDot.setCenter(best.lnglat);
              }
              opts.onHoverPoint(best, { x: mp.x, y: mp.y });
            } else {
              if (state.amapHoverDot) { state.amap.remove(state.amapHoverDot); state.amapHoverDot = null; }
              opts.onHoverPoint(null, null);
            }
          });
          state.amap.on('mouseout', () => {
            if (state.amapHoverDot) { state.amap.remove(state.amapHoverDot); state.amapHoverDot = null; }
            if (opts.onHoverPoint) opts.onHoverPoint(null, null);
          });
        } else {
          state.amap.resize();
        }
        if (state.lastData) renderAMapData(state.lastData, !state.amapHasFitted);
        return true;
      }

      let L;
      try {
        L = await ensureLeaflet();
      } catch (err) {
        if (myGen === state.modeGen) {
          state.mode = prevMode;
          applyPaneVisibility();
        }
        throw err;
      }
      if (myGen !== state.modeGen) return false;
      state.mode = nextMode;
      applyPaneVisibility();
      if (!state.lfMap) {
        const centerInit = toDisplayLonLat(117.206314, 31.773920, nextMode);
        state.lfMap = L.map(lfEl, {
          center: [centerInit[1], centerInit[0]], zoom: 17, zoomControl: true, attributionControl: true,
        });
        state.lfRenderer = L.canvas({ padding: 0.5 });
        state.lfLayerGroup = L.layerGroup().addTo(state.lfMap);
        state.lastDatumWgs = nextWgs;
        bindLfEvents(L);
      } else if (state.lastDatumWgs !== nextWgs) {
        const c = state.lfMap.getCenter();
        const shifted = nextWgs ? gcj02ToWgs84(c.lng, c.lat) : wgs84ToGcj02(c.lng, c.lat);
        state.lfMap.setView([shifted[1], shifted[0]], state.lfMap.getZoom(), { animate: false });
      }
      state.lastDatumWgs = nextWgs;
      updateLfTiles(L);
      state.lfMap.invalidateSize(false);
      if (state.lastData) renderLeafletData(state.lastData, !state.lfHasFitted);
      return true;
    }

    function setData(data, options = {}) {
      state.lastData = data;
      if (typeof options.showFence === 'boolean') state.showFence = options.showFence;
      if (typeof options.showObs === 'boolean') state.showObs = options.showObs;
      if (state.mode === 'vector_offline') return;
      if (state.mode === 'amap_jsapi') {
        renderAMapData(data, !!options.fit || !state.amapHasFitted);
      } else {
        renderLeafletData(data, !!options.fit || !state.lfHasFitted);
      }
    }

    function fitBounds() {
      if (!state.lastData || state.mode === 'vector_offline') return;
      if (state.mode === 'amap_jsapi' && state.amap && state.amapOverlays.length) {
        state.amap.setFitView(state.amapOverlays, false, [36, 36, 36, 36], 18);
      } else if (state.lfMap && global.L) {
        const allGcj = computeDataBoundsGcj(state.lastData);
        if (allGcj.length) {
          const b = global.L.latLngBounds(allGcj.map(p => {
            const d = toDisplayLonLat(p[0], p[1], state.mode);
            return [d[1], d[0]];
          }));
          state.lfMap.fitBounds(b, { padding: [32, 32], maxZoom: 18 });
        }
      }
    }

    function resize() {
      if (state.lfMap) state.lfMap.invalidateSize(false);
      if (state.amap) state.amap.resize();
    }

    function setPickMode(on) {
      state.pickMode = !!on;
      hostEl.classList.toggle('yz-pick-active', state.pickMode);
    }

    function destroy() {
      if (state.lfMap) { state.lfMap.remove(); state.lfMap = null; }
      if (state.amap) { state.amap.destroy(); state.amap = null; }
    }

    return {
      setMode,
      setData,
      fitBounds,
      resize,
      setPickMode,
      getMode: () => state.mode,
      destroy,
    };
  }

  global.YZMapAdapter = {
    create,
    paceColor,
    wgs84ToGcj02,
    gcj02ToWgs84,
    buildStadiumCoreRing,
    ensureLeaflet,
    ensureAMapJS,
    injectEnvConfig,
    getKeyConfig,
    setKeyConfig,
    openKeyModal,
  };
})(window);
