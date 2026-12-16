// ═══ 工作台设置/存储/MCP 接入（workspace.js）═══
window.TuanboApp = window.TuanboApp || { api: {}, canvas: {}, ops: {}, project: {}, prompts: {}, workspace: {} };

let workspaceSystemInfo = null;
let workspaceStats = null;
let workspaceCleanupResult = null;
let workspaceMcpConfig = null;
let workspaceSettingsTab = 'prefs';

function initWorkspace() {
  loadSystemInfo();
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    const pp = document.getElementById('prompt-panel');
    if (pp && pp.classList.contains('show')) { closePromptPanel(); return; }
    const sm = document.getElementById('settings-modal');
    if (sm && sm.classList.contains('show')) closeSettingsModal();
  });
}

async function loadSystemInfo() {
  try {
    const r = await _apiFetch('/api/system/info');
    if (!r.ok) return;
    workspaceSystemInfo = await r.json();
    const el = document.getElementById('version-display');
    if (el) el.textContent = 'v' + (workspaceSystemInfo.version || '');
  } catch (e) { /* 非关键信息 */ }
}

function openSettingsModal(tab) {
  const modal = document.getElementById('settings-modal');
  if (!modal) return;
  modal.classList.add('show');
  switchSettingsTab(tab || workspaceSettingsTab || 'prefs');
}

function closeSettingsModal() {
  const modal = document.getElementById('settings-modal');
  if (modal) modal.classList.remove('show');
}

function switchSettingsTab(tab) {
  workspaceSettingsTab = tab;
  document.querySelectorAll('#settings-tabs .settings-tab').forEach(el => {
    el.classList.toggle('active', el.dataset.tab === tab);
  });
  const body = document.getElementById('settings-body');
  if (!body) return;
  if (tab === 'prefs') renderPrefsTab(body);
  else if (tab === 'storage') { body.innerHTML = '<div class="settings-loading">正在读取存储统计…</div>'; loadStorageStats(); }
  else if (tab === 'mcp') { body.innerHTML = '<div class="settings-loading">正在加载 MCP 配置…</div>'; loadMcpConfig(); }
  else if (tab === 'about') renderAboutTab(body);
}

// ───────────────────────── 偏好设置 ─────────────────────────

function renderPrefsTab(body) {
  const s = APP_SETTINGS || {};
  const imageModels = Object.entries(AI_IMAGE_MODEL_CFG || {}).map(([id, cfg]) =>
    `<option value="${escapeHtml(id)}" ${id === s.image_model ? 'selected' : ''}>${escapeHtml(cfg.label || id)}</option>`).join('');
  const videoChannels = Object.entries(VIDEO_CHANNEL_CFG || {}).map(([id, cfg]) =>
    `<option value="${escapeHtml(id)}" ${id === s.video_channel ? 'selected' : ''}>${escapeHtml(cfg.label || id)}</option>`).join('');
  body.innerHTML = `
    <div class="settings-section">
      <div class="settings-section-title">新建节点的默认生成偏好</div>
      <div class="settings-grid">
        <label class="settings-field">
          <span>默认图片模型</span>
          <select id="set-image-model">${imageModels}</select>
        </label>
        <label class="settings-field">
          <span>默认图片分辨率 / 尺寸</span>
          <input id="set-image-res" type="text" value="${escapeHtml(s.image_resolution || '1024x1024')}" placeholder="1024x1024 / 1k / 2k"/>
        </label>
        <label class="settings-field">
          <span>默认图片比例</span>
          <input id="set-image-ratio" type="text" value="${escapeHtml(s.image_aspect_ratio || '9:16')}" placeholder="9:16"/>
        </label>
        <label class="settings-field">
          <span>默认视频渠道</span>
          <select id="set-video-channel">${videoChannels || '<option value="official">官方稳定版</option>'}</select>
        </label>
        <label class="settings-field">
          <span>默认视频时长（秒）</span>
          <input id="set-video-duration" type="text" value="${escapeHtml(s.video_duration || '8')}"/>
        </label>
        <label class="settings-field">
          <span>默认视频分辨率</span>
          <input id="set-video-res" type="text" value="${escapeHtml(s.video_resolution || '480p')}" placeholder="480p / 720p / 1080p"/>
        </label>
        <label class="settings-field">
          <span>默认视频比例</span>
          <input id="set-video-ratio" type="text" value="${escapeHtml(s.video_aspect_ratio || '9:16')}"/>
        </label>
        <label class="settings-field">
          <span>批量候选数 / 主播（1-10）</span>
          <input id="set-candidates" type="number" min="1" max="10" value="${parseInt(s.candidates_per_streamer || 3, 10)}"/>
        </label>
      </div>
      <div class="settings-hint">保存后立即影响新建节点与运营台默认值；已有画布节点不受影响。</div>
      <div class="settings-actions">
        <button class="ops-btn primary" onclick="savePreferences()">保存偏好</button>
      </div>
    </div>
  `;
}

async function savePreferences() {
  const getVal = (id) => {
    const el = document.getElementById(id);
    return el ? String(el.value).trim() : '';
  };
  const payload = {
    image_model: getVal('set-image-model'),
    image_resolution: getVal('set-image-res'),
    image_aspect_ratio: getVal('set-image-ratio'),
    video_channel: getVal('set-video-channel'),
    video_duration: getVal('set-video-duration'),
    video_resolution: getVal('set-video-res'),
    video_aspect_ratio: getVal('set-video-ratio'),
    candidates_per_streamer: parseInt(getVal('set-candidates') || '3', 10),
  };
  try {
    const r = await _apiFetch('/api/settings', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!r.ok) {
      const d = await r.json().catch(() => ({}));
      throw new Error(d.detail || ('HTTP ' + r.status));
    }
    const updated = await r.json();
    applySettings(updated);
    if (typeof opsState !== 'undefined') {
      opsState.candidateNum = updated.candidates_per_streamer || 3;
      const numEl = document.getElementById('candidate-num');
      if (numEl) numEl.textContent = opsState.candidateNum;
      if (typeof updateTotalCands === 'function') updateTotalCands();
    }
    showToast('生成偏好已保存', 'success');
  } catch (e) {
    showToast('保存失败：' + e.message, 'error');
  }
}

// ───────────────────────── 存储管理 ─────────────────────────

async function loadStorageStats() {
  const body = document.getElementById('settings-body');
  if (!body) return;
  try {
    const r = await _apiFetch('/api/storage/stats');
    if (!r.ok) throw new Error('HTTP ' + r.status);
    workspaceStats = await r.json();
    renderStorageTab(body);
  } catch (e) {
    body.innerHTML = `<div class="settings-error">读取存储统计失败：${escapeHtml(e.message)}</div>`;
  }
}

function renderStorageTab(body) {
  const stats = workspaceStats || {};
  const assets = stats.assets || {};
  const records = stats.records || {};
  const months = Object.entries(assets.by_month || {}).reverse().slice(0, 6).map(([m, v]) =>
    `<span class="storage-chip">${escapeHtml(m)} · ${v.files} 个 · ${formatBytes(v.bytes)}</span>`).join('') || '<span class="settings-hint">暂无素材</span>';
  const recordRows = Object.entries(records).map(([name, v]) => {
    const labels = { canvases: '画布', templates: '模板', streamers: '主播', materials: '素材', batches: '批次' };
    return `<div class="storage-row"><span>${labels[name] || name}</span><span>${v.files} 份 · ${formatBytes(v.bytes)}</span></div>`;
  }).join('');
  const cleanup = workspaceCleanupResult;
  let cleanupHtml = '';
  if (cleanup) {
    cleanupHtml = `<div class="storage-cleanup-result">
      <div>扫描素材 ${cleanup.scanned_files} 个，被引用 ${cleanup.referenced} 处，发现可清理孤儿文件
        <b>${cleanup.orphan_count}</b> 个（${formatBytes(cleanup.orphan_bytes)}）</div>
      ${cleanup.orphan_count > 0
        ? `<div class="storage-orphan-list">${cleanup.orphans.slice(0, 6).map(o =>
            `<div class="storage-orphan-item"><span>${escapeHtml(o.url)}</span><span>${formatBytes(o.bytes)}</span></div>`).join('')}
            ${cleanup.orphan_count > 6 ? `<div class="settings-hint">… 其余 ${cleanup.orphan_count - 6} 个不再列出</div>` : ''}</div>
           <button class="ops-btn danger" onclick="confirmStorageCleanup()">确认删除这 ${cleanup.orphan_count} 个文件</button>`
        : `<div class="settings-hint">没有需要清理的文件（保护期 1 小时内新文件不会列入）。</div>`}
    </div>`;
  }
  body.innerHTML = `
    <div class="settings-section">
      <div class="settings-section-title">素材存储</div>
      <div class="storage-summary">
        <div class="storage-stat"><div class="num">${assets.files || 0}</div><div class="label">素材文件</div></div>
        <div class="storage-stat"><div class="num">${formatBytes(assets.bytes || 0)}</div><div class="label">占用空间</div></div>
        <div class="storage-stat"><div class="num">${stats.referenced_assets || 0}</div><div class="label">被引用路径</div></div>
      </div>
      <div class="storage-months">${months}</div>
      <div class="settings-subtitle">业务记录</div>
      <div class="storage-rows">${recordRows}</div>
      <div class="settings-actions">
        <button class="ops-btn" onclick="checkStorageCleanup()">检查可清理孤儿文件</button>
        <button class="ops-btn" onclick="loadStorageStats()">刷新统计</button>
      </div>
      ${cleanupHtml}
      <div class="settings-hint">清理仅删除「任何画布/模板/主播/素材/批次/任务记录都未引用」且创建超过 1 小时的文件，用于回收废弃产物，不影响已有作品。</div>
    </div>
  `;
}

async function checkStorageCleanup() {
  const body = document.getElementById('settings-body');
  const btn = body ? body.querySelector('.ops-btn') : null;
  try {
    const r = await _apiFetch('/api/storage/cleanup', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ dry_run: true, min_age_hours: 1 }),
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    workspaceCleanupResult = await r.json();
    renderStorageTab(body);
  } catch (e) {
    showToast('检查失败：' + e.message, 'error');
  }
}

async function confirmStorageCleanup() {
  if (!workspaceCleanupResult || !workspaceCleanupResult.orphan_count) return;
  if (!confirm(`确认删除 ${workspaceCleanupResult.orphan_count} 个未被引用的素材文件（${formatBytes(workspaceCleanupResult.orphan_bytes)}）？此操作不可恢复。`)) return;
  try {
    const r = await _apiFetch('/api/storage/cleanup', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ dry_run: false, min_age_hours: 1 }),
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const result = await r.json();
    workspaceCleanupResult = null;
    showToast(`已清理 ${result.deleted_count} 个文件，释放 ${formatBytes(result.orphan_bytes)}`, 'success');
    await loadStorageStats();
  } catch (e) {
    showToast('清理失败：' + e.message, 'error');
  }
}

// ───────────────────────── MCP 接入 ─────────────────────────

async function loadMcpConfig() {
  const body = document.getElementById('settings-body');
  if (!body) return;
  try {
    const r = await _apiFetch('/api/system/mcp-config');
    if (!r.ok) throw new Error('HTTP ' + r.status);
    workspaceMcpConfig = await r.json();
    const cfgText = JSON.stringify(workspaceMcpConfig.config, null, 2);
    body.innerHTML = `
      <div class="settings-section">
        <div class="settings-section-title">MCP 接入（Claude Code / Codex 等外部 Agent）</div>
        <div class="settings-hint">先把下面的配置粘贴到 MCP 客户端的配置文件（如 Claude Code 的 <code>.mcp.json</code>），确认本地服务已启动后即可让 Agent 查询/编辑画布、创建生成流程与查询运行状态。</div>
        <pre class="mcp-config-pre" id="mcp-config-pre">${escapeHtml(cfgText)}</pre>
        <div class="settings-actions">
          <button class="ops-btn primary" onclick="copyMcpConfig()">复制 MCP 配置</button>
          <button class="ops-btn" onclick="copyMcpConfigOnly()">仅复制 mcpServers 配置</button>
        </div>
        <div class="settings-subtitle">可用工具</div>
        <div class="mcp-tools">
          <span>canvas_list</span><span>canvas_get_state</span><span>canvas_get_nodes</span>
          <span>canvas_list_models</span><span>canvas_apply_ops</span><span>canvas_create_generation_flow</span>
          <span>generation_get_status</span><span>prompts_search</span><span>assets_list</span>
          <span>batch_list</span><span>batch_get</span>
        </div>
        <div class="settings-hint">若服务开启了 API_KEY，配置中的 ICTB_API_KEY 已自动填入；更换端口后请更新 ICTB_API_URL。</div>
      </div>
    `;
  } catch (e) {
    body.innerHTML = `<div class="settings-error">加载 MCP 配置失败：${escapeHtml(e.message)}</div>`;
  }
}

async function copyMcpConfig() {
  if (!workspaceMcpConfig) return;
  const ok = await copyText(JSON.stringify(workspaceMcpConfig.config, null, 2));
  showToast(ok ? '已复制 MCP 配置' : '复制失败，请手动复制', ok ? 'success' : 'error');
}

async function copyMcpConfigOnly() {
  if (!workspaceMcpConfig) return;
  const cfg = workspaceMcpConfig.config;
  const ok = await copyText(JSON.stringify(cfg.mcpServers || cfg, null, 2));
  showToast(ok ? '已复制 mcpServers 配置' : '复制失败，请手动复制', ok ? 'success' : 'error');
}

// ───────────────────────── 关于 ─────────────────────────

function renderAboutTab(body) {
  const info = workspaceSystemInfo || {};
  body.innerHTML = `
    <div class="settings-section">
      <div class="settings-about-title">AI 团播资产画布 <span>${escapeHtml(info.version || '')}</span></div>
      <div class="settings-hint">模板化批量生产主播素材：选主播 → 选模板 → 批量候选 → 单选采用 → 出片。Web 端与桌面端共用同一服务与数据格式。</div>
      <div class="storage-rows">
        <div class="storage-row"><span>运行形态</span><span>Web + 桌面端</span></div>
        <div class="storage-row"><span>图片模型</span><span>${(info.models && info.models.image) || 0} 个</span></div>
        <div class="storage-row"><span>视频渠道</span><span>${(info.models && info.models.video) || 0} 个</span></div>
        <div class="storage-row"><span>运行时长</span><span>${Math.round(info.uptime || 0)} 秒</span></div>
      </div>
    </div>
  `;
}

Object.assign(TuanboApp.workspace, {
  initWorkspace, loadSystemInfo, openSettingsModal, closeSettingsModal,
  switchSettingsTab, renderPrefsTab, savePreferences,
  loadStorageStats, checkStorageCleanup, confirmStorageCleanup,
  loadMcpConfig, copyMcpConfig, copyMcpConfigOnly,
  renderStorageTab, renderAboutTab,
});
