// ═══ 状态栏 + 自动平铺 + 初始化（init.js）═══
// ─── 自动平铺（保险层）：把各命名空间函数挂到 window，兼容 onclick ───
// 函数本身是声明式（已全局提升），此平铺确保 100% 覆盖 onclick 引用。
(function () {
  var mods = [TuanboApp.api, TuanboApp.canvas, TuanboApp.ops, TuanboApp.project,
              TuanboApp.prompts, TuanboApp.workspace];
  var seen = {};
  mods.forEach(function (mod) {
    if (!mod) return;
    Object.keys(mod).forEach(function (key) {
      if (typeof mod[key] === 'function' && !seen[key]) {
        window[key] = mod[key];
        seen[key] = true;
      }
    });
  });
})();

    function updateStatusbar(state) {
      document.getElementById('sb-nodes').textContent = canvasData.nodes.length;
      document.getElementById('sb-conns').textContent = canvasData.connections.length;
      const dot = document.getElementById('sb-dot'), st = document.getElementById('sb-status');
      dot.className = 'sb-dot';
      if (state === 'running') { dot.classList.add('running'); st.textContent = '运行中...'; }
      else if (state === 'done') { dot.classList.add('success'); st.textContent = '全部完成'; }
      else { st.textContent = '就绪'; }
      // 运行时任务计数
      let running = 0, success = 0, failed = 0;
      for (const nid in nodeRuntime) {
        const r = nodeRuntime[nid];
        if (!r) continue;
        if (r.status === 'running' || r.status === 'pending') running++;
        else if (r.status === 'success') success++;
        else if (['failed', 'blocked', 'interrupted', 'cancelled'].includes(r.status)) failed++;
      }
      const $r = document.getElementById('sb-running');
      const $s = document.getElementById('sb-success');
      const $f = document.getElementById('sb-failed');
      const $rd = document.getElementById('sb-dot-running');
      if ($r) $r.textContent = running;
      if ($s) $s.textContent = success;
      if ($f) $f.textContent = failed;
      if ($rd) $rd.style.display = running > 0 ? '' : 'none';
      if (typeof updateCanvasEmptyState === 'function') updateCanvasEmptyState();
    }

    // ═══════════════════════════════════════════════════════════════
    // 初始化：先加载后端模型目录/偏好，再恢复画布（避免硬编码模型）
    // ═══════════════════════════════════════════════════════════════
    async function bootstrapApp() {
      let modelsLoaded = false;
      try {
        const [mr, sr] = await Promise.all([
          _apiFetch('/api/models'),
          _apiFetch('/api/settings').catch(() => null),
        ]);
        if (mr.ok) {
          applyModelCatalog(await mr.json());
          modelsLoaded = Object.keys(AI_IMAGE_MODEL_CFG).length > 0;
        }
        if (sr && sr.ok) applySettings(await sr.json());
      } catch (e) {
        console.warn('加载模型目录失败', e);
      }
      if (!modelsLoaded) {
        applyModelCatalog({
          image: {
            'gpt-image-2': { label: 'GPT-image 2.0', sizes: ['auto', '1024x1024', '1536x1024', '1024x1536'], defaultSize: '1024x1024', cost: '' },
          },
        });
        showToast('模型目录加载失败，已使用离线兜底配置', 'error');
      }

      if (typeof opsState !== 'undefined' && APP_SETTINGS.candidates_per_streamer) {
        opsState.candidateNum = APP_SETTINGS.candidates_per_streamer;
        const numEl = document.getElementById('candidate-num');
        if (numEl) numEl.textContent = opsState.candidateNum;
      }
      if (typeof window.initShell === 'function') window.initShell();
      applyTransform();
      updateStatusbar();
      updateApprovalButton();

      // 从 localStorage 恢复自动保存的画布
      const saved = localStorage.getItem('autosave');
      if (saved) {
        try {
          const d = JSON.parse(saved);
          if (d.nodes && d.nodes.length > 0) {
            const normalized = window.CanvasOpsEngine
              ? CanvasOpsEngine.normalize({ nodes: d.nodes, connections: d.connections || [] })
              : d;
            canvasData = { nodes: normalized.nodes, connections: normalized.connections };
            canvasData.nodes.forEach(migrateNodeData);
            canvasData.nodes.forEach(renderNode);
            renderConnections();
            updateStatusbar();
            setTimeout(() => { if (typeof fitView === 'function') fitView(); }, 50);
          }
        } catch (e) { console.warn('恢复自动保存画布失败', e); }
      }

      // 空画布展示引导卡片；新建/清空后都不再自动塞示例节点
      if (typeof updateCanvasEmptyState === 'function') updateCanvasEmptyState();
      if (typeof setSaveState === 'function') setSaveState(activeCanvasId ? 'saved' : 'draft');

      window.addEventListener('resize', () => {
        renderConnections();
        if (typeof positionParamsPanel === 'function') positionParamsPanel();
      });
      window.addEventListener('beforeunload', () => {
        localStorage.setItem('autosave', JSON.stringify(canvasData));
      });

      if (typeof initWorkspace === 'function') initWorkspace();
      if (typeof switchMode === 'function') {
        let savedMode = 'canvas';
        try { savedMode = localStorage.getItem('ictb_mode') === 'ops' ? 'ops' : 'canvas'; } catch (e) {}
        switchMode(savedMode);
      }
    }

    bootstrapApp();
