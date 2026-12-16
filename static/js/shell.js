// ═══ 应用外壳（shell.js）：主题 / 侧栏 / 顶栏 / 快捷键 ═══
window.TuanboApp = window.TuanboApp || { api: {}, canvas: {}, ops: {}, project: {}, prompts: {}, workspace: {} };

(function applyEarlyShellState() {
  try {
    if (localStorage.getItem('ictb_sidebar_collapsed') === '1') {
      document.body.classList.add('sidebar-collapsed');
    }
    document.documentElement.classList.remove('pre-collapsed');
  } catch (e) { /* ignore */ }
})();

function currentTheme() {
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
}

function syncThemeLabel() {
  const label = document.getElementById('theme-label');
  if (label) label.textContent = currentTheme() === 'dark' ? '浅色模式' : '深色模式';
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', currentTheme() === 'dark' ? '#181715' : '#f4f1ea');
}

function toggleTheme() {
  const next = currentTheme() === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem('ictb_theme', next); } catch (e) { /* ignore */ }
  syncThemeLabel();
  if (typeof scheduleMinimap === 'function') scheduleMinimap();
}

function toggleSidebar() {
  const collapsed = document.body.classList.toggle('sidebar-collapsed');
  try { localStorage.setItem('ictb_sidebar_collapsed', collapsed ? '1' : '0'); } catch (e) { /* ignore */ }
  if (typeof renderConnections === 'function') renderConnections();
  if (typeof positionParamsPanel === 'function') positionParamsPanel();
}

function setSaveState(state, text) {
  const el = document.getElementById('save-status');
  if (!el) return;
  el.dataset.state = state || 'draft';
  const label = el.querySelector('.save-text');
  if (label) {
    label.textContent = text || ({ dirty: '未保存更改', saved: '已保存', draft: '草稿' }[state] || '草稿');
  }
}

function refreshTopbar() {
  const title = document.getElementById('topbar-title');
  const subtitle = document.getElementById('topbar-subtitle');
  if (!title || !subtitle) return;
  const mode = document.body.dataset.mode === 'ops' ? 'ops' : 'canvas';
  if (mode === 'ops') {
    title.textContent = '运营生产台';
    subtitle.textContent = '选模板 → 选主播 → 批量候选 → 采用 → 出片';
    return;
  }
  let name = '未命名画布';
  if (typeof canvasData !== 'undefined' && canvasData && canvasData.name) name = canvasData.name;
  title.textContent = name;
  subtitle.textContent = (typeof activeCanvasId !== 'undefined' && activeCanvasId)
    ? ('画布 · 项目 ' + activeCanvasId)
    : '画布 · 本地草稿';
}

function openShortcutsModal() {
  const modal = document.getElementById('shortcuts-modal');
  if (modal) modal.classList.add('show');
}

function closeShortcutsModal() {
  const modal = document.getElementById('shortcuts-modal');
  if (modal) modal.classList.remove('show');
}

function initShell() {
  syncThemeLabel();
  refreshTopbar();
  document.addEventListener('keydown', (e) => {
    const el = e.target;
    const tag = el && el.tagName;
    const isTyping = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (el && el.isContentEditable);

    if (e.key === 'Escape') {
      closeShortcutsModal();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && (e.key === 's' || e.key === 'S')) {
      e.preventDefault();
      if (document.body.dataset.mode !== 'ops' && typeof saveCanvas === 'function') saveCanvas();
      return;
    }
    if (isTyping) return;
    if ((e.ctrlKey || e.metaKey) && (e.key === 'a' || e.key === 'A')) {
      if (document.body.dataset.mode === 'ops') return;
      e.preventDefault();
      if (typeof selectAllNodes === 'function') selectAllNodes();
      return;
    }
    if (e.key === '?' || (e.shiftKey && e.key === '/')) {
      e.preventDefault();
      openShortcutsModal();
      return;
    }
    if ((e.ctrlKey || e.metaKey) && ['=', '+', '-', '_'].includes(e.key)) {
      if (document.body.dataset.mode === 'ops') return;
      e.preventDefault();
      if (typeof zoomBy === 'function') zoomBy(['=', '+'].includes(e.key) ? 1.2 : 0.8);
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key === '0') {
      if (document.body.dataset.mode === 'ops') return;
      e.preventDefault();
      if (typeof resetView === 'function') resetView();
      return;
    }
    if ((e.key === 'f' || e.key === 'F') && !e.ctrlKey && !e.metaKey && !e.altKey) {
      if (document.body.dataset.mode === 'ops') return;
      e.preventDefault();
      if (typeof fitView === 'function') fitView();
    }
  });
}

Object.assign(TuanboApp.workspace, {
  initShell,
  toggleTheme,
  toggleSidebar,
  syncThemeLabel,
  currentTheme,
  refreshTopbar,
  setSaveState,
  openShortcutsModal,
  closeShortcutsModal,
});

window.toggleTheme = toggleTheme;
window.toggleSidebar = toggleSidebar;
window.openShortcutsModal = openShortcutsModal;
window.closeShortcutsModal = closeShortcutsModal;
window.refreshTopbar = refreshTopbar;
window.setSaveState = setSaveState;
