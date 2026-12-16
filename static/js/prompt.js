// ═══ 提示词库（prompt.js）═══
// 数据来自后端 /api/prompts（7 个内置标准 JSON 来源 + 自定义来源，后端缓存）。
window.TuanboApp = window.TuanboApp || { api: {}, canvas: {}, ops: {}, project: {}, prompts: {}, workspace: {} };

const promptState = {
  sourceId: '', keyword: '', page: 1, pageSize: 24,
  items: [], total: 0, hasMore: false, sources: [],
  loading: false, initialized: false, tag: '',
};

function openPromptPanel() {
  const overlay = document.getElementById('prompt-panel');
  if (!overlay) return;
  overlay.classList.add('show');
  if (!promptState.initialized) {
    promptState.initialized = true;
    initPromptLibrary();
  }
}

function closePromptPanel() {
  const overlay = document.getElementById('prompt-panel');
  if (overlay) overlay.classList.remove('show');
}

async function initPromptLibrary() {
  await loadPromptSources();
  const hasCache = promptState.sources.some(s => s.item_count > 0);
  if (!hasCache) {
    // 首次打开：后端并行拉取 7 个来源（失败时保留空缓存并展示原因）
    setPromptStatus('首次加载，正在拉取提示词来源…');
    await refreshPrompts(true);
  } else {
    await loadPrompts(true);
  }
}

async function loadPromptSources() {
  try {
    const r = await _apiFetch('/api/prompts/sources');
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    promptState.sources = d.sources || [];
    renderPromptSources();
  } catch (e) {
    setPromptStatus('加载提示词来源失败：' + e.message);
  }
}

function renderPromptSources() {
  const sel = document.getElementById('prompt-source-select');
  if (!sel) return;
  const cur = promptState.sourceId;
  sel.innerHTML = '<option value="">全部来源</option>' + promptState.sources.map(s =>
    `<option value="${escapeHtml(s.id)}" ${s.id === cur ? 'selected' : ''}>${escapeHtml(s.name)}（${s.item_count || 0}）</option>`
  ).join('');
  const meta = document.getElementById('prompt-source-meta');
  if (meta) {
    const fetched = promptState.sources.filter(s => s.fetched_at).length;
    const errors = promptState.sources.filter(s => s.error && !s.item_count);
    meta.textContent = `${fetched}/${promptState.sources.length} 个来源已缓存` +
      (errors.length ? ` · ${errors.length} 个失败` : '');
    meta.title = errors.map(s => `${s.name}: ${s.error}`).join('\n');
  }
}

function setPromptStatus(text) {
  const el = document.getElementById('prompt-status');
  if (el) el.textContent = text || '';
}

async function refreshPrompts(silent) {
  const btn = document.getElementById('prompt-refresh-btn');
  if (btn) { btn.disabled = true; btn.textContent = '刷新中…'; }
  try {
    const r = await _apiFetch('/api/prompts/refresh', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_id: promptState.sourceId || '', force: true }),
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    const failed = (d.sources || []).filter(s => s.error);
    await loadPromptSources();
    await loadPrompts(true);
    if (!silent) {
      showToast(failed.length ? `刷新完成，${failed.length} 个来源失败（保留旧缓存）` : '提示词来源已刷新',
        failed.length ? 'info' : 'success');
    }
  } catch (e) {
    setPromptStatus('刷新失败：' + e.message);
    if (!silent) showToast('刷新提示词失败：' + e.message, 'error');
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = '刷新来源'; }
  }
}

async function loadPrompts(reset) {
  if (promptState.loading) return;
  if (reset) { promptState.page = 1; promptState.items = []; }
  promptState.loading = true;
  setPromptStatus('加载中…');
  try {
    const params = new URLSearchParams({
      keyword: promptState.keyword || '',
      source_id: promptState.sourceId || '',
      tag: promptState.tag || '',
      page: String(promptState.page),
      page_size: String(promptState.pageSize),
    });
    const r = await _apiFetch(`/api/prompts?${params}`);
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const d = await r.json();
    promptState.items = promptState.items.concat(d.items || []);
    promptState.total = d.total || 0;
    promptState.hasMore = !!d.has_more;
    if (d.sources) { promptState.sources = d.sources; renderPromptSources(); }
    renderPromptGrid();
    setPromptStatus(`共 ${promptState.total} 条` + (promptState.keyword ? ` · 关键词「${promptState.keyword}」` : ''));
  } catch (e) {
    setPromptStatus('加载失败：' + e.message);
  } finally {
    promptState.loading = false;
  }
}

function searchPrompts() {
  const input = document.getElementById('prompt-search-input');
  promptState.keyword = input ? input.value.trim() : '';
  loadPrompts(true);
}

function onPromptSourceChange(sel) {
  promptState.sourceId = sel.value;
  loadPrompts(true);
}

function clearPromptFilters() {
  promptState.keyword = ''; promptState.sourceId = ''; promptState.tag = '';
  const input = document.getElementById('prompt-search-input');
  if (input) input.value = '';
  const sel = document.getElementById('prompt-source-select');
  if (sel) sel.value = '';
  loadPrompts(true);
}

function loadMorePrompts() {
  if (!promptState.hasMore || promptState.loading) return;
  promptState.page += 1;
  loadPrompts(false);
}

function renderPromptGrid() {
  const grid = document.getElementById('prompt-grid');
  if (!grid) return;
  if (promptState.items.length === 0) {
    grid.innerHTML = `<div class="prompt-empty">暂无提示词缓存。点击上方「刷新来源」从内置来源拉取，<br>或检查网络/代理设置（内置来源为 GitHub 标准 JSON）。</div>`;
    return;
  }
  grid.innerHTML = promptState.items.map((item, idx) => {
    const tags = (item.tags || []).slice(0, 4).map(t =>
      `<span class="prompt-tag" onclick="filterPromptByTag('${escapeHtml(t).replace(/'/g, "\\'")}')">${escapeHtml(t)}</span>`).join('');
    const cover = item.cover_url
      ? `<img class="prompt-cover" src="${escapeHtml(item.cover_url)}" loading="lazy" onerror="this.style.display='none'"/>`
      : '';
    return `<div class="prompt-card">
      ${cover}
      <div class="prompt-card-body">
        <div class="prompt-card-head">
          <span class="prompt-title" title="${escapeHtml(item.title)}">${escapeHtml(item.title || '未命名提示词')}</span>
          <span class="prompt-source">${escapeHtml(item.source_name || '')}</span>
        </div>
        <div class="prompt-text" title="${escapeHtml(item.prompt).slice(0, 500)}">${escapeHtml(item.prompt)}</div>
        <div class="prompt-card-foot">
          <div class="prompt-tags">${tags}</div>
          <div class="prompt-actions">
            <button class="ops-btn small" onclick="copyPromptItem(${idx})">复制</button>
            <button class="ops-btn small primary" onclick="applyPromptItem(${idx})">用于画布</button>
          </div>
        </div>
      </div>
    </div>`;
  }).join('') + (promptState.hasMore
    ? `<div class="prompt-load-more"><button class="ops-btn" onclick="loadMorePrompts()">加载更多</button></div>` : '');
}

function filterPromptByTag(tag) {
  promptState.tag = tag === promptState.tag ? '' : tag;
  loadPrompts(true);
}

async function copyPromptItem(idx) {
  const item = promptState.items[idx];
  if (!item) return;
  const ok = await copyText(item.prompt);
  showToast(ok ? '已复制提示词' : '复制失败，请手动选择复制', ok ? 'success' : 'error');
}

function applyPromptItem(idx) {
  const item = promptState.items[idx];
  if (!item || !item.prompt) return;
  applyPromptToCanvas(item.prompt);
  closePromptPanel();
}

function applyPromptToCanvas(prompt) {
  // 1) 当前选中了生成类节点 → 直接填入
  const selected = selectedNode && canvasData.nodes.find(n => n.id === selectedNode);
  if (selected && ['gpt_image', 'seedance_video'].includes(selected.type)) {
    selected.data.prompt = prompt;
    refreshNodePreview(selected.id);
    autoSave();
    if (typeof renderParamsPanel === 'function' && paramsPanelNodeId === selected.id) renderParamsPanel();
    showToast('已填入选中节点的提示词');
    return;
  }
  // 2) 否则在视口中心新建 AI 生图节点并填入提示词
  const r = document.getElementById('viewport').getBoundingClientRect();
  const c = screenToCanvas(r.width / 2, r.height / 2);
  addNodeAt('gpt_image', c.x, c.y);
  const node = canvasData.nodes[canvasData.nodes.length - 1];
  if (node) {
    node.data.prompt = prompt;
    refreshNodePreview(node.id);
    selectedNode = node.id;
    if (typeof openParamsPanel === 'function') openParamsPanel(node.id);
    autoSave();
  }
  showToast('已新建 AI 生图节点并填入提示词');
}

Object.assign(TuanboApp.prompts, {
  openPromptPanel, closePromptPanel, initPromptLibrary, loadPromptSources,
  refreshPrompts, loadPrompts, searchPrompts, onPromptSourceChange,
  clearPromptFilters, loadMorePrompts, copyPromptItem, applyPromptItem,
  applyPromptToCanvas, filterPromptByTag,
});
