/* Yunzhi Workbench — Studio Backend API Client (window.YZStudio.api) */
(function (global) {
  'use strict';

  var YZStudio = global.YZStudio = global.YZStudio || {};
  var U = global.YZShared;

  function buildPushCliCmd(target, seed, hasParsedCapture) {
    var t = target || {};
    var base = t.base || 'http://127.0.0.1:8766/m-api/';
    var tok = t.token || 'TEST_SERVER_TOKEN';
    var parts = [
      'yunzhi-workbench push',
      '--bundle "session_bundle_' + (seed || 'run') + '.json"',
      '--base "' + base + '"',
      '--token "' + tok + '"',
      '--key-profile ' + (t.key_profile || 'sandbox'),
      '--time-anchor ' + (t.time_anchor || 'server'),
      '--check-api "' + (t.check_api || 'AppSysMsgApi/getHaveReadNum') + '"',
    ];
    if (hasParsedCapture) parts.push('--request-json request.json');
    if (t.key_profile === 'custom' && t.pub_key) parts.push('--pub-key "' + t.pub_key + '"');
    if (t.auth_key) parts.push('--auth-key "' + t.auth_key + '"');
    parts.push('--send');
    return parts.join(' ');
  }

  YZStudio.api = {
    ping: function () { return U.getJson('/api/ping', '后端 /api/ping'); },
    generate: function (params) { return U.postJson('/api/generate', params, '轨迹生成接口'); },
    quickParse: function (input) { return U.postJson('/api/quick/parse', { input: input }, '抓包解析接口'); },
    sandboxStatus: function () { return U.getJson('/api/sandbox/status', '沙箱状态接口'); },
    sandboxCheck: function (target) { return U.postJson('/api/push/check', { target: target }, '沙箱自检接口'); },
    sandboxPush: function (payload) { return U.postJson('/api/push/send', payload, '沙箱推送接口'); },
    sandboxOneclick: function (params) { return U.postJson('/api/oneclick', params, '一键收发接口'); },
    sandboxReset: function () { return U.postJson('/api/sandbox/reset', {}, '沙箱重置接口'); },
    fetchRules: function () { return U.postJson('/api/rules', {}, '规则查询接口'); },
    fetchHistory: function (detailId) {
      return U.postJson('/api/history', detailId ? { detail: detailId } : {}, '历史查询接口');
    },
    prodPush: function (payload) { return U.postJson('/api/push/prod', payload, '生产推送接口'); },
    prodStatus: function (jobId) {
      return U.getJson('/api/push/prod/status?id=' + encodeURIComponent(jobId), '生产推送状态接口');
    },
    captureStatus: function () { return U.getJson('/api/capture/status', '自动抓包状态'); },
    captureStart: function (opts) { return U.postJson('/api/capture/start', opts || {}, '开启自动抓包'); },
    captureStop: function () { return U.postJson('/api/capture/stop', {}, '停止自动抓包'); },
    captureClear: function () { return U.postJson('/api/capture/clear', {}, '清理抓包缓存'); },
    buildPushCliCmd: buildPushCliCmd,
  };
})(window);
