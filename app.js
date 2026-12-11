(function () {
  'use strict';

  const PRIORITY_STYLE = {
    0: 'bg-rose-100 text-rose-700 border-rose-200',
    1: 'bg-amber-100 text-amber-700 border-amber-200',
    2: 'bg-slate-100 text-slate-600 border-slate-200',
  };
  const LEVEL_STYLE = {
    '高危': 'risk-badge risk-high',
    '警戒': 'risk-badge risk-warn',
    '关注': 'risk-badge risk-info',
    '健康': 'risk-badge risk-ok',
  };
  const SNAPSHOT_KEY = 'repo-inspector.snapshots.v1';
  const THEME_KEY = 'repo-inspector.theme';

  const state = {
    report: null,
    redraws: {},
    debt: { page: 1, pageSize: 25, filtered: [] },
    depMode: 'all',
    depKeyword: '',
    fnLang: '',
    hotspotLevel: '',
    snapshot: null,
    projects: [],
    projectsError: '',
    scanRoot: '',
  };

  const el = (id) => document.getElementById(id);

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function fmt(value) {
    if (value == null || Number.isNaN(value)) return '-';
    return Number(value).toLocaleString('zh-CN');
  }

  function shortPath(path, max) {
    const limit = max || 42;
    if (!path || path.length <= limit) return path || '';
    return '…' + path.slice(path.length - limit + 1);
  }

  let toastTimer = null;
  function showToast(message) {
    const node = el('toast');
    node.textContent = message;
    node.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => node.classList.add('hidden'), 2600);
  }

  function setAlert(message, kind) {
    const box = el('alertBox');
    if (!message) {
      box.classList.add('hidden');
      box.textContent = '';
      return;
    }
    const styles = {
      error: 'border-rose-200 bg-rose-50 text-rose-700',
      info: 'border-indigo-200 bg-indigo-50 text-indigo-700',
      warn: 'border-amber-200 bg-amber-50 text-amber-800',
    };
    box.className = 'mb-4 rounded-lg border px-4 py-3 text-sm ' + (styles[kind] || styles.info);
    box.textContent = message;
  }

  function setLoading(active, text) {
    const box = el('loadingBox');
    el('scanBtn').disabled = active;
    el('demoBtn').disabled = active;
    if (active) {
      el('loadingText').textContent = text || '正在扫描仓库，请稍候…';
      box.classList.remove('hidden');
      box.classList.add('flex');
    } else {
      box.classList.add('hidden');
      box.classList.remove('flex');
    }
  }

  // ---------------------------------------------------------------- 主题切换
  function isDarkTheme() {
    return document.documentElement.getAttribute('data-theme') === 'dark';
  }

  function applyTheme(theme) {
    const dark = theme === 'dark';
    document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
    const icon = el('themeToggleIcon');
    const text = el('themeToggleText');
    if (icon) icon.textContent = dark ? '☀' : '☾';
    if (text) text.textContent = dark ? '浅色模式' : '深色模式';
    const toggle = el('themeToggle');
    if (toggle) toggle.setAttribute('aria-pressed', dark ? 'true' : 'false');
  }

  function initTheme() {
    let stored = '';
    try {
      stored = window.localStorage.getItem(THEME_KEY) || '';
    } catch (err) {
      stored = '';
    }
    if (stored !== 'dark' && stored !== 'light') {
      const prefersDark = !!(window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches);
      stored = prefersDark ? 'dark' : 'light';
    }
    applyTheme(stored);
  }

  function toggleTheme() {
    const next = isDarkTheme() ? 'light' : 'dark';
    applyTheme(next);
    try {
      window.localStorage.setItem(THEME_KEY, next);
    } catch (err) {
      // 浏览器禁用本地存储时仅本次会话生效
    }
    if (state.report) {
      renderHealth(state.report);
      redrawAllCharts();
    }
  }

  // ---------------------------------------------------------------- 体检快照
  function readSnapshots() {
    try {
      const raw = window.localStorage.getItem(SNAPSHOT_KEY);
      const parsed = raw ? JSON.parse(raw) : {};
      return parsed && typeof parsed === 'object' ? parsed : {};
    } catch (err) {
      return {};
    }
  }

  function writeSnapshots(map) {
    try {
      window.localStorage.setItem(SNAPSHOT_KEY, JSON.stringify(map));
      return true;
    } catch (err) {
      return false;
    }
  }

  function snapshotKeyOf(report) {
    return String((report.meta || {}).root || '').trim();
  }

  function metricsOf(report) {
    const s = report.summary || {};
    const h = report.health || {};
    return {
      score: Number(h.score || 0),
      files: Number(s.files || 0),
      lines_code: Number(s.lines_code || 0),
      lines_comment: Number(s.lines_comment || 0),
      function_count: Number(s.function_count || 0),
      max_complexity: Number(s.max_complexity || 0),
      max_depth: Number(s.max_depth || 0),
      large_files: Number(s.large_files || 0),
      debt_total: Number(s.debt_total || 0),
    };
  }

  function deltaBadge(current, previous, goodWhen) {
    if (previous == null || current == null) return '';
    const diff = Number(current) - Number(previous);
    if (!diff) {
      return '<span class="ml-1 text-[11px] font-medium text-slate-400">±0</span>';
    }
    let tone = 'text-slate-500';
    if (goodWhen === 'up') tone = diff > 0 ? 'text-emerald-600' : 'text-rose-600';
    else if (goodWhen === 'down') tone = diff < 0 ? 'text-emerald-600' : 'text-rose-600';
    const text = (diff > 0 ? '+' : '') + (Number.isInteger(diff) ? diff : diff.toFixed(1));
    return '<span class="ml-1 text-[11px] font-semibold ' + tone + '">' + text + '</span>';
  }

  // ---------------------------------------------------------------- 仓库下拉
  async function loadProjects() {
    try {
      const data = await request('/api/projects');
      state.projects = data.projects || [];
      state.projectsError = '';
      renderProjectPanel();
    } catch (err) {
      state.projects = [];
      state.projectsError = err.message;
      renderProjectPanel(err.message);
    }
  }

  async function loadHealth() {
    try {
      const data = await request('/api/health');
      const root = (data && data.scan_root) || '';
      if (root) {
        state.scanRoot = root;
        el('scanRootHint').textContent = root;
        el('pathInput').placeholder = '例如 ' + root + '\\my-project';
        renderProjectPanel(state.projectsError);
      }
    } catch (err) {
      el('scanRootHint').textContent = '服务未就绪';
    }
  }

  function renderProjectPanel(errorMessage) {
    const panel = el('projectPanel');
    const items = state.projects.map((project) => (
      '<button type="button" data-project-path="' + escapeHtml(project.path) + '"' +
        ' class="flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-sm text-slate-200 hover:bg-slate-700">' +
        '<span class="truncate font-medium">' + escapeHtml(project.name) + '</span>' +
        '<span class="shrink-0 text-[11px] text-slate-400">' + escapeHtml(project.path) + '</span>' +
      '</button>'
    )).join('');

    panel.innerHTML =
      '<div class="flex items-center justify-between border-b border-slate-700 px-3 py-2 text-[11px] text-slate-400">' +
        '<span>' + escapeHtml(state.scanRoot || '扫描根目录') + ' 下的子目录（' + state.projects.length + '）</span>' +
        '<button type="button" id="projectRefresh" class="text-indigo-300 hover:text-indigo-200">刷新</button>' +
      '</div>' +
      (items || '<p class="px-3 py-3 text-xs text-slate-400">' +
        escapeHtml(errorMessage || '没有可选择的子目录') + '</p>');
  }

  function toggleProjectPanel(force) {
    const panel = el('projectPanel');
    const show = force != null ? force : panel.classList.contains('hidden');
    panel.classList.toggle('hidden', !show);
  }

  // ---------------------------------------------------------------- 数据加载
  async function request(url, options) {
    const response = await fetch(url, options);
    let payload = null;
    try {
      payload = await response.json();
    } catch (err) {
      throw new Error('服务返回了非 JSON 响应（HTTP ' + response.status + '）');
    }
    if (!response.ok || !payload || payload.ok !== true) {
      throw new Error((payload && payload.error) || '请求失败（HTTP ' + response.status + '）');
    }
    return payload.data;
  }

  async function runScan(path) {
    setAlert('');
    setLoading(true, '正在扫描 ' + path + ' …');
    try {
      const report = await request('/api/scan', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path: path }),
      });
      renderReport(report);
      showToast('扫描完成：共 ' + fmt(report.summary.files) + ' 个文件');
    } catch (err) {
      setAlert(err.message, 'error');
    } finally {
      setLoading(false);
    }
  }

  async function loadDemo() {
    setAlert('');
    setLoading(true, '正在加载内置示例报告…');
    try {
      const report = await request('/api/demo');
      renderReport(report);
      setAlert('当前展示的是内置示例报告，点击「开始体检」可分析真实仓库。', 'info');
    } catch (err) {
      setAlert(err.message, 'error');
    } finally {
      setLoading(false);
    }
  }

  // ---------------------------------------------------------------- 渲染入口
  function renderReport(report) {
    state.report = report;
    state.debt.page = 1;
    state.redraws = {};

    const isDemo = !!(report.meta && report.meta.demo);
    const key = snapshotKeyOf(report);
    const previous = isDemo || !key ? null : (readSnapshots()[key] || null);
    state.snapshot = { key: key, previous: previous, isDemo: isDemo };

    el('emptyState').classList.add('hidden');
    el('reportRoot').classList.remove('hidden');
    el('exportBtn').disabled = false;

    renderMeta(report);
    renderSnapshotBar(report);
    renderKpis(report);
    renderHealth(report);
    renderTreemap(report);
    renderSunburst(report);
    renderDependency(report);
    renderHotspots(report);
    renderCoupling(report);
    renderPie(report);
    renderComplexityChart(report);
    renderLargeChart(report);
    renderFunctionTable(report);
    renderLargeTable(report);
    populateDebtFilters(report);
    applyDebtFilter();
    renderParseErrors(report);

    if (!isDemo && key) {
      const all = readSnapshots();
      all[key] = {
        savedAt: new Date().toISOString(),
        generatedAt: (report.meta || {}).generated_at || '',
        metrics: metricsOf(report),
      };
      if (!writeSnapshots(all)) {
        showToast('浏览器禁用了本地存储，无法保存体检快照');
      }
    }
  }

  function redrawAllCharts() {
    Object.keys(state.redraws).forEach((key) => {
      try {
        state.redraws[key]();
      } catch (err) {
        // 单个图表重绘失败不应影响其他图表
      }
    });
  }

  function renderSnapshotBar(report) {
    const bar = el('snapshotBar');
    const snap = state.snapshot || {};
    if (snap.isDemo) {
      bar.classList.add('hidden');
      bar.classList.remove('flex');
      return;
    }
    bar.classList.remove('hidden');
    bar.classList.add('flex');

    const current = metricsOf(report);
    const prev = snap.previous;
    if (!prev) {
      el('snapshotInfo').textContent = '已记录本次体检快照，同一仓库再次体检时会在指标卡片旁显示 Δ 变化。';
      el('clearSnapshotBtn').disabled = true;
      return;
    }
    const prevMetrics = prev.metrics || {};
    el('snapshotInfo').innerHTML =
      '上次体检：' + escapeHtml(prev.generatedAt || prev.savedAt || '未知') +
      ' · 健康分 ' + escapeHtml(prevMetrics.score) + ' → ' + escapeHtml(current.score) +
      deltaBadge(current.score, prevMetrics.score, 'up');
    el('clearSnapshotBtn').disabled = false;
  }

  function renderMeta(report) {
    const meta = report.meta || {};
    el('metaRoot').textContent = meta.root || '-';
    el('metaTime').textContent = meta.generated_at || '-';
    el('metaDuration').textContent = meta.duration_ms != null ? meta.duration_ms + ' ms' : '-';
    const badge = el('metaBadge');
    if (meta.demo) {
      badge.textContent = '内置示例数据';
      badge.className = 'rounded-full bg-indigo-50 px-2.5 py-0.5 text-indigo-600';
    } else {
      badge.textContent = meta.truncated ? '真实扫描（已达文件数上限，结果可能不完整）' : '真实扫描';
      badge.className = meta.truncated
        ? 'rounded-full bg-amber-50 px-2.5 py-0.5 text-amber-700'
        : 'rounded-full bg-emerald-50 px-2.5 py-0.5 text-emerald-600';
    }
  }

  function renderKpis(report) {
    const s = report.summary;
    const t = report.thresholds || {};
    const prev = ((state.snapshot || {}).previous || {}).metrics || null;
    const cards = [
      { label: '文件总数', value: fmt(s.files), sub: '代码文件 ' + fmt(s.code_files), metric: 'files', good: null },
      { label: '代码总行数', value: fmt(s.lines_code), sub: '总行数 ' + fmt(s.lines_total), metric: 'lines_code', good: null },
      { label: '注释行', value: fmt(s.lines_comment), sub: '空行 ' + fmt(s.lines_blank), metric: 'lines_comment', good: 'up' },
      {
        label: '函数总数',
        value: fmt(s.function_count),
        sub: 'Python ' + fmt(s.python_function_count || 0) + ' · JS/TS ' + fmt(s.js_function_count || 0),
        metric: 'function_count',
        good: null,
      },
      { label: '最大圈复杂度', value: fmt(s.max_complexity), sub: '平均 ' + s.avg_complexity, metric: 'max_complexity', good: 'down' },
      { label: '最大嵌套深度', value: fmt(s.max_depth), sub: '预警阈值 ' + (t.depth_warn || 4), metric: 'max_depth', good: 'down' },
      { label: '大文件预警', value: fmt(s.large_files), sub: '超过 ' + (t.large_file_lines || 500) + ' 行', metric: 'large_files', good: 'down' },
      { label: '债务项', value: fmt(s.debt_total), sub: '高优先级 ' + fmt(s.debt_high), metric: 'debt_total', good: 'down' },
    ];
    el('kpiGrid').innerHTML = cards.map((card) => (
      '<div class="rounded-xl border border-slate-200 bg-white p-3">' +
        '<p class="text-xs text-slate-500">' + escapeHtml(card.label) + '</p>' +
        '<p class="mt-1 text-xl font-bold text-slate-800">' + escapeHtml(card.value) +
          (prev ? deltaBadge(Number(s[card.metric]), prev[card.metric], card.good) : '') +
        '</p>' +
        '<p class="mt-0.5 text-[11px] text-slate-400">' + escapeHtml(card.sub) + '</p>' +
      '</div>'
    )).join('');
  }

  function renderHealth(report) {
    const health = report.health || {};
    const score = Number(health.score || 0);
    const prev = ((state.snapshot || {}).previous || {}).metrics || null;
    const color = score >= 80 ? '#10b981' : score >= 60 ? '#f59e0b' : '#ef4444';
    const track = isDarkTheme() ? '#1e293b' : '#e2e8f0';
    el('scoreRing').style.background =
      'conic-gradient(' + color + ' 0% ' + Math.max(0, Math.min(100, score)) + '%, ' + track + ' 0% 100%)';
    el('scoreValue').textContent = score.toFixed(1);
    el('scoreGrade').textContent = (health.grade || '-') + ' · ' + (health.grade_label || '');
    el('scoreDelta').innerHTML = prev
      ? '较上次 ' + deltaBadge(score, prev.score, 'up')
      : '';

    el('dimensionList').innerHTML = (health.dimensions || []).map((dim) => (
      '<li>' +
        '<div class="flex items-center justify-between">' +
          '<span class="text-slate-600">' + escapeHtml(dim.name) +
            ' <span class="text-[10px] text-slate-400">×' + Math.round(dim.weight * 100) + '%</span></span>' +
          '<span class="font-semibold text-slate-700">' + dim.score + '</span>' +
        '</div>' +
        '<div class="mt-1 h-1.5 w-full rounded-full bg-slate-100">' +
          '<div class="h-1.5 rounded-full" style="width:' + Math.max(2, dim.score) + '%;background:' + color + '"></div>' +
        '</div>' +
        '<p class="mt-0.5 text-[11px] text-slate-400">' + escapeHtml(dim.detail || '') + '</p>' +
      '</li>'
    )).join('');

    el('warningList').innerHTML = (health.warnings || []).map((text) => (
      '<li class="flex gap-2"><span class="text-indigo-500">•</span><span>' + escapeHtml(text) + '</span></li>'
    )).join('');

    state.redraws.radar = function () {
      Charts.radar(el('radarChart'), health.dimensions || []);
    };
    state.redraws.radar();
  }

  // ---------------------------------------------------------------- 图表
  function renderTreemap(report) {
    state.redraws.treemap = function () {
      Charts.treemap(el('treemapChart'), report.tree, {});
    };
    state.redraws.treemap();
  }

  function renderSunburst(report) {
    state.redraws.sunburst = function () {
      Charts.sunburst(el('sunburstChart'), report.sunburst || []);
    };
    state.redraws.sunburst();
  }

  function renderDependency(report) {
    const dep = report.dependency || {};
    const nodes = dep.nodes || [];
    const links = dep.links || [];
    const stats = dep.stats || {};
    const hubs = dep.hubs || {};
    const mode = state.depMode || 'all';

    let hint = nodes.length
      ? '共 ' + fmt(nodes.length) + ' 个文件、' + fmt(links.length) + ' 条仓库内部依赖边' +
        (stats.unresolved ? '（另有 ' + fmt(stats.unresolved) + ' 条外部或未解析引用未计入）' : '') +
        (stats.truncated ? '（已按度数截断）' : '')
      : '未发现仓库内部相对依赖（Python 相对/包内 import，JS/TS 相对路径 import / require，C/C++ 引号 #include）';

    const cycles = ((report.coupling || {}).cycles) || [];
    if (cycles.length) {
      hint += ' · 循环依赖 ' + cycles.length + ' 组（涉及 ' + fmt(cycles.reduce((sum, c) => sum + (c.size || 0), 0)) + ' 个文件）';
    }

    renderHubTable(hubs.in || [], 'hubInBody');
    renderHubTable(hubs.out || [], 'hubOutBody');

    const hubList = mode === 'all' ? [] : (mode === 'cycle' ? cycleNodes(report) : (hubs[mode] || []));
    const hubSet = new Set(hubList.map((hub) => hub.id));
    if (mode === 'cycle' && !hubSet.size) {
      hint += ' · 当前没有检测到循环依赖';
    }
    const keyword = (state.depKeyword || '').trim().toLowerCase();
    let matchSet = null;
    if (keyword) {
      matchSet = new Set(nodes
        .filter((node) => node.id.toLowerCase().indexOf(keyword) !== -1)
        .map((node) => node.id));
      hint += ' · 关键字「' + keyword + '」命中 ' + matchSet.size + ' 个节点';
    }
    el('dependencyHint').textContent = hint;

    state.redraws.dependency = function () {
      Charts.graph(el('dependencyChart'), nodes, links, {
        hubMode: state.depMode,
        hubSet: hubSet,
        matchSet: matchSet,
      });
    };
    state.redraws.dependency();
  }

  function cycleNodes(report) {
    const cycles = ((report || {}).coupling || {}).cycles || [];
    const ids = new Set();
    cycles.forEach((cycle) => (cycle.files || []).forEach((file) => ids.add(file)));
    return Array.from(ids).map((id) => ({ id: id }));
  }

  function renderHubTable(rows, bodyId) {
    if (!rows.length) {
      el(bodyId).innerHTML =
        '<tr><td colspan="4" class="px-2 py-4 text-center text-slate-400">暂无数据</td></tr>';
      return;
    }
    el(bodyId).innerHTML = rows.map((row) => (
      '<tr class="hover:bg-slate-50">' +
        '<td class="px-2 py-1.5 text-slate-700" title="' + escapeHtml(row.id) + '">' +
          escapeHtml(shortPath(row.id, 40)) + '</td>' +
        '<td class="px-2 py-1.5 text-slate-500">' + escapeHtml(row.language) + '</td>' +
        '<td class="px-2 py-1.5 text-right font-semibold text-indigo-600">' + fmt(row.in_degree) + '</td>' +
        '<td class="px-2 py-1.5 text-right text-slate-600">' + fmt(row.out_degree) + '</td>' +
      '</tr>'
    )).join('');
  }

  // ---------------------------------------------------------------- 热点与耦合
  function renderHotspots(report) {
    const hotspots = report.hotspots || {};
    const all = hotspots.items || [];
    const thresholds = hotspots.thresholds || {};
    const level = state.hotspotLevel || '';
    const list = level ? all.filter((item) => item.level === level) : all;

    const high = all.filter((item) => item.level === '高危').length;
    el('hotspotHint').textContent = all.length
      ? '共 ' + fmt(hotspots.total != null ? hotspots.total : all.length) + ' 个代码文件参与评估，高危 ' + fmt(high) +
        ' 个 · 风险分 = 0.4 × 圈复杂度 + 0.3 × 代码行数 + 0.3 ×（扇入 + 扇出）' +
        (hotspots.truncated ? '（榜单已截断）' : '')
      : '当前仓库没有可评估的代码文件';
    el('hotspotCount').textContent =
      '显示 ' + fmt(list.length) + ' / ' + fmt(all.length) +
      (thresholds.file_complexity ? ' · 复杂度阈值 ' + thresholds.file_complexity : '');

    state.redraws.hotspot = function () {
      Charts.hotspot(el('hotspotChart'), list, {
        emptyText: '没有符合筛选条件的热点文件',
        ariaLabel: '复杂度与异味热点散点图',
      });
    };
    state.redraws.hotspot();

    if (!list.length) {
      el('hotspotBody').innerHTML =
        '<tr><td colspan="8" class="px-2 py-6 text-center text-slate-400">没有符合筛选条件的热点文件</td></tr>';
      return;
    }

    el('hotspotBody').innerHTML = list.map((item, index) => (
      '<tr class="hover:bg-slate-50">' +
        '<td class="px-2 py-1.5 text-slate-400">' + (index + 1) + '</td>' +
        '<td class="px-2 py-1.5 font-medium text-slate-700" title="' + escapeHtml(item.file) + '">' +
          escapeHtml(shortPath(item.file, 30)) + '</td>' +
        '<td class="px-2 py-1.5">' +
          '<span class="' + (LEVEL_STYLE[item.level] || LEVEL_STYLE['健康']) + '">' +
            escapeHtml(item.level) + ' ' + escapeHtml(item.risk) + '</span></td>' +
        '<td class="px-2 py-1.5 text-right font-semibold text-slate-700">' + fmt(item.complexity) + '</td>' +
        '<td class="px-2 py-1.5 text-right text-slate-600">' + fmt(item.function_count) + ' / ' +
          fmt(item.max_function_lines) + '</td>' +
        '<td class="px-2 py-1.5 text-right text-slate-600">' + fmt(item.lines_code) + '</td>' +
        '<td class="px-2 py-1.5 text-right text-slate-600">' + fmt(item.fan_in) + ' / ' +
          fmt(item.fan_out) + '</td>' +
        '<td class="px-2 py-1.5 text-slate-600">' +
          ((item.smells && item.smells.length)
            ? item.smells.map((smell) => '<span class="hotspot-smell">' + escapeHtml(smell) + '</span>').join('')
            : '<span class="text-slate-400">—</span>') +
          '<p class="text-[11px] text-slate-400">' + escapeHtml(item.advice || '') + '</p>' +
        '</td>' +
      '</tr>'
    )).join('');
  }

  function renderCoupling(report) {
    const coupling = report.coupling || {};
    const cycles = coupling.cycles || [];
    const bidirectional = coupling.bidirectional || [];
    const godFiles = coupling.god_files || [];
    const stats = coupling.stats || {};
    const thresholds = coupling.thresholds || {};

    el('couplingHint').textContent =
      '循环依赖 ' + fmt(cycles.length) + ' 组 · 双向依赖 ' + fmt(bidirectional.length) + ' 对 · 上帝文件 ' +
      fmt(godFiles.length) + ' 个（入度 ≥ ' + (thresholds.fan_in || 8) + ' 或出度 ≥ ' +
      (thresholds.fan_out || 8) + '）';
    el('couplingBadge').textContent = cycles.length || godFiles.length
      ? '需要关注' : '结构健康';
    el('couplingBadge').className = 'rounded-full px-2.5 py-0.5 text-xs ' +
      (cycles.length || godFiles.length ? 'bg-rose-100 text-rose-700' : 'bg-emerald-50 text-emerald-600');

    if (!cycles.length && !bidirectional.length) {
      el('cycleList').innerHTML =
        '<li class="rounded-lg border border-dashed border-slate-300 px-3 py-4 text-center text-slate-400">' +
        '未检测到循环依赖或双向依赖</li>';
    } else {
      const items = cycles.map((cycle, index) => (
        '<li class="cycle-item">' +
          '<p class="font-semibold text-rose-700">循环依赖 #' + (index + 1) + '（' + fmt(cycle.size) + ' 个文件）</p>' +
          '<p class="cycle-path mt-1">' + escapeHtml((cycle.path || []).join(' → ')) + '</p>' +
          '<p class="mt-1 text-[11px] text-slate-500">成员：' +
            escapeHtml((cycle.files || []).join('、')) + '</p>' +
          '<p class="mt-1 text-[11px] text-slate-600">建议：' + escapeHtml(cycle.advice || '') + '</p>' +
        '</li>'
      ));
      if (!cycles.length) {
        bidirectional.forEach((pair) => {
          items.push(
            '<li class="cycle-item">' +
              '<p class="font-semibold text-rose-700">双向依赖</p>' +
              '<p class="cycle-path mt-1">' + escapeHtml(pair.a + ' ↔ ' + pair.b) + '</p>' +
            '</li>'
          );
        });
      }
      el('cycleList').innerHTML = items.join('');
    }

    if (!godFiles.length) {
      el('godBody').innerHTML =
        '<tr><td colspan="4" class="px-2 py-4 text-center text-slate-400">没有文件超过扇入 / 扇出阈值</td></tr>';
      return;
    }

    el('godBody').innerHTML = godFiles.map((item) => (
      '<tr class="hover:bg-slate-50">' +
        '<td class="px-2 py-1.5 font-medium text-slate-700" title="' + escapeHtml(item.id) + '">' +
          escapeHtml(shortPath(item.id, 34)) + '</td>' +
        '<td class="px-2 py-1.5 text-right font-semibold text-indigo-600">' + fmt(item.in_degree) + '</td>' +
        '<td class="px-2 py-1.5 text-right font-semibold text-indigo-600">' + fmt(item.out_degree) + '</td>' +
        '<td class="px-2 py-1.5 text-slate-600">' +
          escapeHtml((item.reasons || []).join('；')) +
          (item.in_cycle ? '；处于循环依赖环中' : '') +
          '<p class="text-[11px] text-slate-400">' + escapeHtml(item.advice || '') + '</p>' +
        '</td>' +
      '</tr>'
    )).join('');
  }

  function renderPie(report) {
    const list = (report.extensions || []).slice().sort((a, b) => b.files - a.files);
    const top = list.slice(0, 8);
    const rest = list.slice(8);
    const data = top.map((item) => ({ name: item.ext, value: item.files }));
    if (rest.length) {
      data.push({
        name: '其他 (' + rest.length + ' 类)',
        value: rest.reduce((sum, item) => sum + item.files, 0),
      });
    }
    state.redraws.pie = function () {
      Charts.donut(el('pieChart'), data);
    };
    state.redraws.pie();
  }

  function renderComplexityChart(report) {
    const warn = (report.thresholds || {}).complexity_warn || 10;
    const top = (report.functions || []).slice(0, 10);
    el('complexityHint').textContent = '预警阈值 ' + warn;
    const rows = top.map((fn) => ({
      label: fn.name.length > 18 ? fn.name.slice(0, 17) + '…' : fn.name,
      value: fn.complexity,
      color: fn.complexity > warn ? '#ef4444' : '#4f46e5',
      tip: '<b>' + escapeHtml(fn.name) + '</b><br>' +
        escapeHtml(fn.file) + ' : ' + fn.line + '<br>' +
        '语言：' + escapeHtml(fn.language || '') + '<br>' +
        '圈复杂度：' + fn.complexity + ' · 嵌套深度：' + fn.depth + '<br>' +
        '函数行数：' + fn.lines,
    }));
    state.redraws.complexity = function () {
      Charts.hbar(el('complexityChart'), rows, {
        threshold: warn,
        thresholdColor: '#f59e0b',
        emptyText: '未发现函数',
        ariaLabel: '高复杂度函数 Top 10 条形图',
      });
    };
    state.redraws.complexity();
  }

  function renderLargeChart(report) {
    const limit = (report.thresholds || {}).large_file_lines || 500;
    const top = (report.large_files || []).slice(0, 10);
    el('largeHint').textContent = '阈值 ' + limit + ' 行';
    const rows = top.map((item) => ({
      label: shortPath(item.file, 24),
      value: item.lines_total,
      color: '#f59e0b',
      tip: '<b>' + escapeHtml(item.file) + '</b><br>' +
        '语言：' + escapeHtml(item.language) + '<br>' +
        '总行数：' + fmt(item.lines_total) + '<br>' +
        '代码行数：' + fmt(item.lines_code),
    }));
    state.redraws.large = function () {
      Charts.hbar(el('largeChart'), rows, {
        threshold: limit,
        thresholdColor: '#ef4444',
        emptyText: '没有超过阈值的文件',
        ariaLabel: '大文件预警 Top 10 条形图',
      });
    };
    state.redraws.large();
  }

  // ---------------------------------------------------------------- 表格
  function renderFunctionTable(report) {
    const warn = (report.thresholds || {}).complexity_warn || 10;
    const depthWarn = (report.thresholds || {}).depth_warn || 4;
    const all = report.functions || [];
    const filtered = state.fnLang ? all.filter((fn) => fn.language === state.fnLang) : all;
    const list = filtered.slice(0, 30);
    el('functionCount').textContent =
      '共 ' + fmt(report.summary.function_count) + ' 个函数（Python ' +
      fmt(report.summary.python_function_count || 0) + ' · JS/TS ' +
      fmt(report.summary.js_function_count || 0) + '）' +
      (state.fnLang ? '，' + state.fnLang + ' 筛选后 ' + fmt(filtered.length) + ' 个' : '') +
      (report.function_truncated ? '（列表已截断）' : '') + '，显示前 ' + list.length + ' 个';

    if (!list.length) {
      el('functionBody').innerHTML =
        '<tr><td colspan="8" class="px-2 py-6 text-center text-slate-400">' +
        (state.fnLang ? '当前语言筛选下没有函数' : '未发现函数') + '</td></tr>';
      return;
    }

    el('functionBody').innerHTML = list.map((fn, index) => {
      const complexityClass = fn.complexity > warn ? 'text-rose-600 font-semibold' : 'text-slate-700';
      const depthClass = fn.depth > depthWarn ? 'text-amber-600 font-semibold' : 'text-slate-700';
      const isJs = fn.language === 'JavaScript' || fn.language === 'TypeScript';
      return (
        '<tr class="hover:bg-slate-50">' +
          '<td class="px-2 py-1.5 text-slate-400">' + (index + 1) + '</td>' +
          '<td class="px-2 py-1.5 font-medium text-slate-700">' + escapeHtml(fn.name) +
            (fn.docstring ? '' : ' <span class="text-[10px] text-slate-400">无文档</span>') + '</td>' +
          '<td class="px-2 py-1.5">' +
            '<span class="rounded px-1.5 py-0.5 text-[10px] ' +
            (isJs ? 'bg-sky-50 text-sky-600' : 'bg-indigo-50 text-indigo-600') + '">' +
            escapeHtml(fn.language || '') + '</span></td>' +
          '<td class="px-2 py-1.5 text-slate-500" title="' + escapeHtml(fn.file) + '">' +
            escapeHtml(shortPath(fn.file, 34)) + ' : ' + fn.line + '</td>' +
          '<td class="px-2 py-1.5 text-right ' + complexityClass + '">' + fn.complexity + '</td>' +
          '<td class="px-2 py-1.5 text-right ' + depthClass + '">' + fn.depth + '</td>' +
          '<td class="px-2 py-1.5 text-right text-slate-600">' + fn.lines + '</td>' +
          '<td class="px-2 py-1.5 text-right text-slate-600">' + fn.params + '</td>' +
        '</tr>'
      );
    }).join('');
  }

  function renderLargeTable(report) {
    const list = (report.large_files || []).slice(0, 30);
    el('largeCount').textContent =
      '共 ' + fmt(report.summary.large_files) + ' 个' + (report.large_truncated ? '（列表已截断）' : '');

    if (!list.length) {
      el('largeBody').innerHTML =
        '<tr><td colspan="4" class="px-2 py-6 text-center text-slate-400">没有超过阈值的文件</td></tr>';
      return;
    }

    el('largeBody').innerHTML = list.map((item) => (
      '<tr class="hover:bg-slate-50">' +
        '<td class="px-2 py-1.5 text-slate-700" title="' + escapeHtml(item.file) + '">' +
          escapeHtml(shortPath(item.file, 40)) + '</td>' +
        '<td class="px-2 py-1.5 text-slate-500">' + escapeHtml(item.language) + '</td>' +
        '<td class="px-2 py-1.5 text-right font-semibold text-amber-600">' + fmt(item.lines_total) + '</td>' +
        '<td class="px-2 py-1.5 text-right text-slate-600">' + fmt(item.lines_code) + '</td>' +
      '</tr>'
    )).join('');
  }

  // ---------------------------------------------------------------- 债务表
  function populateDebtFilters(report) {
    const fileSelect = el('filterFile');
    const tagSelect = el('filterTag');
    const stats = report.debt_stats || {};

    fileSelect.innerHTML = '<option value="">全部文件</option>' +
      (stats.files || []).map((item) => (
        '<option value="' + escapeHtml(item.file) + '">' +
        escapeHtml(item.file) + '（' + item.count + '）</option>'
      )).join('');

    tagSelect.innerHTML = '<option value="">全部标签</option>' +
      Object.keys(stats.by_tag || {}).map((tag) => (
        '<option value="' + escapeHtml(tag) + '">' +
        escapeHtml(tag) + '（' + stats.by_tag[tag] + '）</option>'
      )).join('');

    el('filterPriority').value = '';
    el('filterKeyword').value = '';
    el('debtSummary').textContent =
      '共 ' + fmt(report.summary.debt_total) + ' 条债务：' +
      '高 ' + fmt((stats.by_priority || {})['高'] || 0) + ' · ' +
      '中 ' + fmt((stats.by_priority || {})['中'] || 0) + ' · ' +
      '低 ' + fmt((stats.by_priority || {})['低'] || 0) +
      (report.debt_truncated ? '（清单已截断）' : '');
  }

  function applyDebtFilter() {
    const report = state.report;
    if (!report) return;
    const file = el('filterFile').value;
    const priority = el('filterPriority').value;
    const tag = el('filterTag').value;
    const keyword = el('filterKeyword').value.trim().toLowerCase();

    state.debt.filtered = (report.debt || []).filter((item) => {
      if (file && item.file !== file) return false;
      if (priority !== '' && String(item.priority) !== priority) return false;
      if (tag && item.tag !== tag) return false;
      if (keyword) {
        const haystack = (item.text + ' ' + (item.owner || '') + ' ' + item.file).toLowerCase();
        if (haystack.indexOf(keyword) === -1) return false;
      }
      return true;
    });
    state.debt.page = 1;
    renderDebtTable();
  }

  function renderDebtTable() {
    const list = state.debt.filtered;
    const pageSize = state.debt.pageSize;
    const totalPages = pageSize > 0 ? Math.max(1, Math.ceil(list.length / pageSize)) : 1;
    if (state.debt.page > totalPages) state.debt.page = totalPages;
    const start = pageSize > 0 ? (state.debt.page - 1) * pageSize : 0;
    const rows = pageSize > 0 ? list.slice(start, start + pageSize) : list;

    if (!rows.length) {
      el('debtBody').innerHTML =
        '<tr><td colspan="6" class="px-2 py-8 text-center text-slate-400">没有符合筛选条件的债务项</td></tr>';
    } else {
      el('debtBody').innerHTML = rows.map((item) => (
        '<tr class="hover:bg-slate-50">' +
          '<td class="px-2 py-1.5">' +
            '<span class="rounded border px-1.5 py-0.5 text-[11px] ' +
            (PRIORITY_STYLE[item.priority] || PRIORITY_STYLE[2]) + '">' +
            escapeHtml(item.priority_label) + '</span>' +
          '</td>' +
          '<td class="px-2 py-1.5 font-mono text-[11px] text-slate-600">' + escapeHtml(item.tag) + '</td>' +
          '<td class="px-2 py-1.5 text-slate-600" title="' + escapeHtml(item.file) + '">' +
            escapeHtml(shortPath(item.file, 38)) + ' : ' + item.line + '</td>' +
          '<td class="px-2 py-1.5 text-slate-700">' + escapeHtml(item.text || '（无描述）') + '</td>' +
          '<td class="px-2 py-1.5 text-slate-600">' + escapeHtml(item.owner || '—') + '</td>' +
          '<td class="px-2 py-1.5 text-slate-400">' + escapeHtml(item.priority_reason || '') + '</td>' +
        '</tr>'
      )).join('');
    }

    el('debtPageInfo').textContent =
      '筛选结果 ' + fmt(list.length) + ' 条 · 第 ' + state.debt.page + ' / ' + totalPages + ' 页';
    el('prevPage').disabled = state.debt.page <= 1;
    el('nextPage').disabled = state.debt.page >= totalPages;
  }

  function renderParseErrors(report) {
    const parseErrors = report.parse_errors || [];
    const skipped = report.skipped || [];
    const section = el('parseErrorSection');
    if (!parseErrors.length && !skipped.length) {
      section.classList.add('hidden');
      return;
    }
    section.classList.remove('hidden');
    const items = [];
    parseErrors.slice(0, 20).forEach((item) => {
      items.push('<li>解析失败：' + escapeHtml(item.file) + ' — ' + escapeHtml(item.error) + '</li>');
    });
    skipped.slice(0, 20).forEach((item) => {
      items.push('<li>已跳过：' + escapeHtml(item.file) + ' — ' + escapeHtml(item.reason) + '</li>');
    });
    if (parseErrors.length + skipped.length > 40) {
      items.push('<li>…其余条目已省略</li>');
    }
    el('parseErrorList').innerHTML = items.join('');
  }

  // ---------------------------------------------------------------- 导出
  async function exportMarkdown() {
    const report = state.report;
    if (!report) return;
    const button = el('exportBtn');
    button.disabled = true;
    try {
      const response = await fetch('/api/report.md', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ report: report }),
      });
      if (!response.ok) {
        let message = '导出失败（HTTP ' + response.status + '）';
        try {
          const payload = await response.json();
          if (payload && payload.error) message = payload.error;
        } catch (err) {
          // 响应不是 JSON 时沿用默认提示
        }
        throw new Error(message);
      }
      const content = await response.text();
      const blob = new Blob([content], { type: 'text/markdown;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = '工程代码健康度体检报告.md';
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      showToast('已导出《工程代码健康度体检报告.md》');
    } catch (err) {
      setAlert(err.message, 'error');
    } finally {
      button.disabled = !state.report;
    }
  }

  // ---------------------------------------------------------------- 事件绑定
  function bindEvents() {
    el('scanForm').addEventListener('submit', function (event) {
      event.preventDefault();
      const path = el('pathInput').value.trim();
      if (!path) {
        setAlert('请输入要体检的本地目录路径。', 'warn');
        return;
      }
      toggleProjectPanel(false);
      runScan(path);
    });

    el('projectToggle').addEventListener('click', function (event) {
      event.stopPropagation();
      toggleProjectPanel();
    });

    el('projectPanel').addEventListener('click', function (event) {
      const refresh = event.target.closest('#projectRefresh');
      if (refresh) {
        loadProjects();
        return;
      }
      const item = event.target.closest('[data-project-path]');
      if (!item) return;
      el('pathInput').value = item.getAttribute('data-project-path');
      toggleProjectPanel(false);
    });

    document.addEventListener('click', function (event) {
      const panel = el('projectPanel');
      if (!panel.classList.contains('hidden') && !panel.contains(event.target)
          && event.target !== el('projectToggle')) {
        toggleProjectPanel(false);
      }
    });

    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') toggleProjectPanel(false);
    });

    el('demoBtn').addEventListener('click', loadDemo);
    el('exportBtn').addEventListener('click', exportMarkdown);
    el('themeToggle').addEventListener('click', toggleTheme);

    el('hotspotLevel').addEventListener('change', function () {
      state.hotspotLevel = el('hotspotLevel').value;
      if (state.report) renderHotspots(state.report);
    });

    Array.prototype.forEach.call(document.querySelectorAll('.dep-mode-btn'), (button) => {
      button.addEventListener('click', function () {
        state.depMode = button.getAttribute('data-dep-mode') || 'all';
        Array.prototype.forEach.call(document.querySelectorAll('.dep-mode-btn'), (other) => {
          const active = other === button;
          other.className = 'dep-mode-btn rounded-lg border px-2.5 py-1.5 ' +
            (active
              ? 'border-indigo-300 bg-indigo-50 text-indigo-700'
              : 'border-slate-300 text-slate-600 hover:bg-slate-50');
        });
        if (state.report) renderDependency(state.report);
      });
    });

    el('clearSnapshotBtn').addEventListener('click', function () {
      const snap = state.snapshot || {};
      if (!snap.key) return;
      const all = readSnapshots();
      delete all[snap.key];
      writeSnapshots(all);
      snap.previous = null;
      renderSnapshotBar(state.report);
      renderKpis(state.report);
      renderHealth(state.report);
      showToast('已清除当前仓库的体检快照');
    });

    el('clearAllSnapshotsBtn').addEventListener('click', function () {
      writeSnapshots({});
      if (state.snapshot) state.snapshot.previous = null;
      if (state.report) {
        renderSnapshotBar(state.report);
        renderKpis(state.report);
        renderHealth(state.report);
      }
      showToast('已清空全部体检快照');
    });

    ['filterFile', 'filterPriority', 'filterTag'].forEach((id) => {
      el(id).addEventListener('change', applyDebtFilter);
    });
    el('filterKeyword').addEventListener('input', applyDebtFilter);

    el('resetFilterBtn').addEventListener('click', function () {
      el('filterFile').value = '';
      el('filterPriority').value = '';
      el('filterTag').value = '';
      el('filterKeyword').value = '';
      applyDebtFilter();
    });

    el('prevPage').addEventListener('click', function () {
      if (state.debt.page > 1) {
        state.debt.page -= 1;
        renderDebtTable();
      }
    });

    el('nextPage').addEventListener('click', function () {
      state.debt.page += 1;
      renderDebtTable();
    });

    el('pageSize').addEventListener('change', function () {
      state.debt.pageSize = Number(el('pageSize').value);
      state.debt.page = 1;
      renderDebtTable();
    });

    el('depKeyword').addEventListener('input', function () {
      state.depKeyword = el('depKeyword').value;
      if (state.report) renderDependency(state.report);
    });

    el('functionLang').addEventListener('change', function () {
      state.fnLang = el('functionLang').value;
      if (state.report) renderFunctionTable(state.report);
    });

    let resizeTimer = null;
    window.addEventListener('resize', function () {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(redrawAllCharts, 120);
    });
  }

  function start() {
    initTheme();
    bindEvents();
    loadProjects();
    loadHealth();
    loadDemo();
  }

  start();
})();
