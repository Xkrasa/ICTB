// ═══ API 请求封装（api.js）═══
    function _apiHeaders(headers = {}) {
      if (_apiKey) headers['X-API-Key'] = _apiKey;
      return headers;
    }
    async function _apiFetch(url, opts = {}) {
      opts.headers = Object.assign(opts.headers || {}, _apiHeaders());
      const r = await fetch(url, opts);
      if (r.status === 401 && !localStorage.getItem('api_key')) {
        const key = prompt('请输入 API Key：');
        if (key) { localStorage.setItem('api_key', key); location.reload(); }
      }
      return r;
    }

    // 本地 /assets 图片走缩略图接口（WebP 缓存），其余 URL 原样返回
    function thumbUrl(url, size = 320) {
      if (!url || typeof url !== 'string') return '';
      if (!url.startsWith('/assets/')) return url;
      if (!/\.(png|jpe?g|webp|gif)(\?|$)/i.test(url)) return url;
      let out = `/api/thumbnail?url=${encodeURIComponent(url)}&size=${size || 320}`;
      if (_apiKey) out += `&api_key=${encodeURIComponent(_apiKey)}`;
      return out;
    }

    function formatBytes(n) {
      n = Number(n) || 0;
      if (n < 1024) return n + ' B';
      if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
      if (n < 1024 * 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB';
      return (n / 1024 / 1024 / 1024).toFixed(2) + ' GB';
    }

    async function copyText(text) {
      try {
        if (navigator.clipboard && window.isSecureContext) {
          await navigator.clipboard.writeText(text);
          return true;
        }
      } catch (e) { /* fallback below */ }
      try {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        const ok = document.execCommand('copy');
        ta.remove();
        return ok;
      } catch (e) {
        return false;
      }
    }

    function downloadBlob(blob, filename) {
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename || 'download';
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }

// ─── 命名空间挂载：把本模块声明式函数挂到 TuanboApp.api 做索引 ───
Object.assign(TuanboApp.api, {
  _apiHeaders: _apiHeaders,
  _apiFetch: _apiFetch,
  thumbUrl: thumbUrl,
  formatBytes: formatBytes,
  copyText: copyText,
  downloadBlob: downloadBlob,
});
