import { api, ApiError, setToken, hasToken, loadImage, download, filePayload } from './api.js';

const $ = (selector, root = document) => root.querySelector(selector);
const app = $('#app');
const dialog = $('#dialog');
const state = { projects: [], providers: [], projectId: '', data: null, page: 'assets', query: '', filter: 'all', category: 'all', loading: false, detail: null, dialogKind: '', refreshId: 0, connection: true };
const pages = {
  assets: { title: '资产工作台', subtitle: '让每一次创作，都沿着同一个美术方向。', icon: 'grid' },
  direction: { title: '美术方向', subtitle: '保存判断依据，发布团队共享的风格版本。', icon: 'palette' },
  review: { title: '评审与比较', subtitle: '先检查文件，再判断视觉，保留每一次修改理由。', icon: 'eye' },
  delivery: { title: '引擎交付', subtitle: '从已批准素材构建可追溯的资产包。', icon: 'box' },
  activity: { title: '项目记录', subtitle: '风格、生成与交付的每一步，都有据可查。', icon: 'clock' },
};
const statusLabels = { planned: '待制作', generating: '制作中', needs_review: '待评审', approved: '已批准', changes_requested: '待修改', failed: '失败', stale: '需要更新', queued: '已排队', running: '生成中', pending: '等待结果', awaiting_input: '待上传', unknown: '结果待核实', ready: '文件已就绪' };
const categoryLabels = { character: '角色', prop: '道具', tile: '地块', background: '场景', ui: '界面', vfx: '特效' };
const scopeLabels = { project: '全项目', category: '资产类别', family: '资产家族', entity: '单个实体' };
const roleLabels = { style: '风格参考', identity: '身份参考', composition: '构图参考', context: '场景参考' };
const activeStates = new Set(['queued', 'running', 'pending', 'generating']);
const paths = {
  grid: ['M3 3h7v7H3z', 'M14 3h7v7h-7z', 'M3 14h7v7H3z', 'M14 14h7v7h-7z'],
  palette: ['M12 3a9 9 0 1 0 0 18h1a2 2 0 0 0 1-3.7 1.6 1.6 0 0 1 1-3H18a3 3 0 0 0 3-3A9 9 0 0 0 12 3Z', 'M7 10h.01M10 6.5h.01M15 7h.01M6.5 14h.01'],
  eye: ['M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z', 'M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z'],
  box: ['m12 3 9 5v8l-9 5-9-5V8Z', 'm3 8 9 5 9-5', 'M12 13v8', 'm7.5 5.5 9 5'],
  clock: ['M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z', 'M12 7v5l3 2'],
  plus: ['M12 5v14M5 12h14'],
  chevron: ['m9 5 7 7-7 7'],
  down: ['m6 9 6 6 6-6'],
  refresh: ['M20 7v5h-5', 'M4 17v-5h5', 'M6 7a7 7 0 0 1 11.5-2L20 8', 'M18 17a7 7 0 0 1-11.5 2L4 16'],
  check: ['m5 12 4 4L19 6'],
  x: ['m6 6 12 12M6 18 18 6'],
  search: ['M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0Z', 'm14.5 14.5 5 5'],
  image: ['M3 3h18v18H3z', 'm3 16 5-5 4 4 3-3 6 6', 'M16 7h.01'],
  bolt: ['m13 2-9 12h7l-1 8 10-12h-7Z'],
  download: ['M12 3v12m-5-5 5 5 5-5', 'M4 16v5h16v-5'],
  upload: ['M12 16V4m-5 5 5-5 5 5', 'M4 16v5h16v-5'],
  file: ['M14 2H5v20h14V7Z', 'M14 2v5h5', 'M8 12h8M8 16h6'],
  sliders: ['M4 7h8m4 0h4M4 17h2m4 0h10', 'M12 4v6M6 14v6'],
  link: ['m10 13 4-4', 'M8 16 6 18a4 4 0 0 1-6-6l4-4a4 4 0 0 1 6 0', 'm16 8 2-2a4 4 0 0 1 6 6l-4 4a4 4 0 0 1-6 0'],
  flag: ['M5 21V3', 'M5 3c4-3 8 3 13 0v10c-5 3-9-3-13 0'],
  arrow: ['M4 12h16m-6-6 6 6-6 6'],
  info: ['M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z', 'M12 11v6M12 7h.01'],
  shield: ['m12 2 9 4v6c0 5-9 10-9 10S3 17 3 12V6Z', 'm8 12 3 3 5-6'],
};
function h(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith('on')) node.addEventListener(key.slice(2).toLowerCase(), value);
    else if (key === 'class') node.className = value;
    else if (key === 'text') node.textContent = value;
    else if (key === 'value' || key === 'checked' || key === 'disabled' || key === 'selected') node[key] = value;
    else if (key === 'dataset') Object.assign(node.dataset, value);
    else node.setAttribute(key, value === true ? '' : value);
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}
function icon(name, size = 20) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  for (const [key, value] of Object.entries({ viewBox: '0 0 24 24', width: size, height: size, fill: 'none', stroke: 'currentColor', 'stroke-width': 1.7, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' })) node.setAttribute(key, value);
  for (const d of paths[name] || paths.file) {
    const path = document.createElementNS('http://www.w3.org/2000/svg', 'path'); path.setAttribute('d', d); node.append(path);
  }
  return node;
}
function button(label, task, kind = 'secondary', symbol = null, extra = {}) {
  const node = h('button', { type: 'button', class: `button ${kind}`, ...extra }, symbol && icon(symbol, 17), h('span', {}, label));
  if (task) node.addEventListener('click', async () => {
    if (node.disabled) return;
    node.disabled = true; node.setAttribute('aria-busy', 'true');
    try { await task(node); } catch (error) { report(error); }
    finally { node.disabled = false; node.removeAttribute('aria-busy'); }
  });
  return node;
}
function badge(status, label = null) { return h('span', { class: `badge status-${status}` }, h('span', { class: 'badge-dot' }), label || statusLabels[status] || status); }
function stamp(label, value) { return h('div', { class: 'stamp' }, h('span', {}, label), h('strong', {}, value)); }
function truncate(value = '', length = 12) { return String(value).length > length ? String(value).slice(0, length) + '…' : String(value); }
function when(value) { if (!value) return '—'; const date = new Date(value); return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(date); }
function money(value) { return '$' + Number(value || 0).toFixed(2); }
function values(value) { return Array.isArray(value) ? value : []; }
function json(value) { return JSON.stringify(value, null, 2); }
function parseJSON(value, label) { try { return JSON.parse(value || '{}'); } catch { throw new Error(`${label}不是有效的 JSON，请检查括号、引号和逗号。`); } }
function objectURL(hash) { return hash ? `/api/objects/${encodeURIComponent(hash)}` : ''; }
function currentAttempt(asset) { return values(asset?.attempts).find(a => a.id === asset.current_attempt_id) || values(asset?.attempts)[0] || null; }
function art(imageUrl, name, className = '') {
  const wrap = h('div', { class: `art ${className}` }, h('div', { class: 'art-placeholder', 'aria-hidden': 'true' }, icon('image', 28)));
  if (imageUrl) {
    const img = h('img', { alt: name || '素材预览', loading: 'lazy', decoding: 'async' });
    img.addEventListener('load', () => wrap.classList.add('loaded'));
    img.addEventListener('error', () => { img.remove(); wrap.classList.add('image-error'); wrap.title = '图片无法加载'; });
    loadImage(imageUrl).then(src => { img.src = src; }).catch(() => { img.remove(); wrap.classList.add('image-error'); });
    wrap.append(img);
  }
  return wrap;
}
function assetImage(asset) { const attempt = currentAttempt(asset); return asset.image_url || objectURL(attempt?.output_hash || asset.output_hash); }
function toast(message, error = false) {
  const node = h('div', { class: `toast ${error ? 'error' : ''}`, role: error ? 'alert' : 'status' }, icon(error ? 'info' : 'check', 18), h('span', {}, message));
  const host = $('#toasts'); host.append(node);
  while (host.children.length > 2) host.firstElementChild.remove();
  setTimeout(() => node.remove(), error ? 10000 : 4500);
}
function report(error) {
  const message = error?.message || '操作未完成，请稍后重试。';
  toast(message, true);
  if (error instanceof ApiError && error.status === 401 && state.dialogKind !== 'connection') openConnection(message);
}
function openDialog(title, subtitle, content, { wide = false, kind = '', footer = null } = {}) {
  state.dialogKind = kind;
  dialog.className = wide ? 'wide' : '';
  dialog.replaceChildren(h('div', { class: 'dialog-header' }, h('div', {}, h('h2', { id: 'dialog-title' }, title), subtitle && h('p', {}, subtitle)), button('关闭', closeDialog, 'icon-button', 'x', { 'aria-label': '关闭对话框' })), h('div', { class: 'dialog-body' }, content), footer && h('div', { class: 'dialog-footer' }, footer));
  if (!dialog.open) dialog.showModal();
  return dialog;
}
function closeDialog() { state.dialogKind = ''; state.detail = null; dialog.close(); }
let fieldSequence = 0;
function field(label, input, help = '', extra = {}) {
  if (!input.hasAttribute('aria-label')) input.setAttribute('aria-label', label);
  const helpId = `field-help-${++fieldSequence}`;
  if (help) input.setAttribute('aria-describedby', helpId);
  return h('label', { class: 'field', ...extra }, h('span', { class: 'field-label' }, label), input, help && h('span', { id: helpId, class: 'field-help' }, help));
}
function input(name, value = '', attrs = {}) { return h('input', { name, value, ...attrs }); }
function textArea(name, value = '', rows = 4, attrs = {}) { return h('textarea', { name, rows, ...attrs }, value); }
function select(name, entries, value, attrs = {}) { return h('select', { name, ...attrs }, entries.map(([v, label]) => h('option', { value: v, selected: v === value }, label))); }
function check(label, name, checked = false) { return h('label', { class: 'check-label' }, input(name, 'on', { type: 'checkbox', checked }), h('span', {}, label)); }
function formFooter(label) { return h('div', { class: 'form-footer' }, button('取消', closeDialog, 'ghost'), h('button', { type: 'submit', class: 'button primary' }, label, icon('arrow', 17))); }
function form(handler, ...children) {
  const node = h('form', {}, children);
  node.addEventListener('submit', async event => {
    event.preventDefault(); if (node.dataset.busy) return;
    node.dataset.busy = '1'; const submits = [...node.querySelectorAll('[type=submit]')];
    const disabledBefore = submits.map(b => b.disabled);
    submits.forEach(b => { b.disabled = true; b.setAttribute('aria-busy', 'true'); });
    try { await handler(new FormData(node), node); }
    catch (error) { const box = $('.form-error', node) || h('p', { class: 'form-error', role: 'alert' }); box.textContent = error?.message || '操作未完成'; node.append(box); report(error); }
    finally { delete node.dataset.busy; submits.forEach((b, index) => { b.disabled = disabledBefore[index]; b.removeAttribute('aria-busy'); }); }
  });
  return node;
}
function empty(title, description, action = null, symbol = 'image') { return h('div', { class: 'empty-state' }, h('div', { class: 'empty-icon' }, icon(symbol, 28)), h('h3', {}, title), h('p', {}, description), action); }
function note(text, symbol = 'info') { return h('div', { class: 'notice' }, icon(symbol, 18), h('p', {}, text)); }
function sectionHeading(title, description = '', action = null) { return h('div', { class: 'section-heading' }, h('div', {}, h('h2', {}, title), description && h('p', {}, description)), action); }
function readRoute() { const match = location.hash.match(/^#p\/([^/]+)\/(assets|direction|review|delivery|activity)$/); return match ? { projectId: decodeURIComponent(match[1]), page: match[2] } : { projectId: '', page: 'assets' }; }
function navigate(page) { state.page = page; if (state.projectId) history.replaceState(null, '', `#p/${encodeURIComponent(state.projectId)}/${page}`); render(); }

async function boot() {
  try {
    const [projects, providers] = await Promise.all([api('/api/projects'), api('/api/providers')]);
    state.projects = values(projects); state.providers = values(providers); state.connection = true;
    const route = readRoute(); state.page = route.page;
    state.projectId = state.projects.some(p => p.id === route.projectId) ? route.projectId : state.projects[0]?.id || '';
    if (state.projectId) await refreshProject(); else render();
  } catch (error) { state.connection = false; render(); report(error); }
}
async function refreshProject(silent = false) {
  if (!state.projectId) return render();
  const id = ++state.refreshId; const projectId = state.projectId;
  try {
    const data = await api(`/api/projects/${encodeURIComponent(projectId)}`);
    if (id !== state.refreshId || projectId !== state.projectId) return;
    state.data = data; state.connection = true;
    const index = state.projects.findIndex(p => p.id === data.project.id);
    if (index >= 0) state.projects[index] = data.project;
    if (silent) {
      const editingMain = document.activeElement?.closest('#main') && ['INPUT', 'SELECT', 'TEXTAREA'].includes(document.activeElement.tagName);
      if (editingMain) { updateGrid(); const stats = $('.stats'); if (stats) stats.replaceWith(renderStats()); }
      else renderMain();
    } else render();
  } catch (error) { if (!silent) throw error; state.connection = false; }
}
async function switchProject(id) {
  if (id === state.projectId) return;
  closeDialog(); state.projectId = id; state.data = null; state.filter = 'all'; state.query = ''; state.category = 'all';
  history.replaceState(null, '', `#p/${encodeURIComponent(id)}/${state.page}`); render(); await refreshProject();
}
function render() {
  app.removeAttribute('aria-busy');
  const sidebar = h('aside', { class: 'sidebar' },
    h('a', { href: '#', class: 'brand', 'aria-label': 'AI Game Art 首页', onclick: e => { e.preventDefault(); navigate('assets'); } }, h('span', { class: 'brand-mark', 'aria-hidden': 'true' }, 'a'), h('span', {}, h('strong', {}, 'AI GAME ART'), h('small', {}, '美术生产工作台'))),
    h('div', { class: 'workspace-label' }, '工作空间', button('新建项目', openNewProject, 'icon-button', 'plus', { 'aria-label': '新建项目', title: '新建项目' })),
    state.projects.length ? h('label', { class: 'project-switcher' }, icon('box', 18), h('select', { 'aria-label': '切换项目', onchange: e => switchProject(e.target.value).catch(report) }, state.projects.map(p => h('option', { value: p.id, selected: p.id === state.projectId }, p.name)))) : h('div', { class: 'no-project' }, '还没有项目'),
    h('nav', { class: 'navigation', 'aria-label': '工作区导航' }, Object.entries(pages).map(([id, page]) => button(page.title, () => navigate(id), `nav-button ${state.page === id ? 'active' : ''}`, page.icon, { 'aria-current': state.page === id ? 'page' : null }))),
    h('div', { class: 'sidebar-bottom' }, h('div', { class: 'local-note' }, icon('shield', 18), h('div', {}, h('strong', {}, '项目记忆，保存在本地'), h('span', {}, '风格版本 · 素材来源 · 审核记录'))), button(hasToken() ? '已使用访问令牌' : '连接设置', () => openConnection(), 'connection-button', 'sliders')));
  const topbar = h('header', { class: 'topbar' }, h('div', { class: 'breadcrumb' }, h('span', {}, '工作空间'), icon('chevron', 13), h('strong', {}, state.data?.project?.name || (state.projectId ? '正在加载…' : '欢迎使用'))), h('div', { class: 'topbar-right' }, h('button', { type: 'button', class: `connection ${state.connection ? '' : 'offline'}`, onclick: () => openConnection(), title: '连接设置' }, h('span', {}), state.connection ? '工作台已连接' : '连接未完成'), state.projectId && button('项目设置', openProjectSettings, 'icon-button', 'sliders', { 'aria-label': '项目设置', title: '项目设置' }), button('刷新', async () => { state.providers = values(await api('/api/providers')); if (state.projectId) await refreshProject(); else await boot(); }, 'icon-button', 'refresh', { 'aria-label': '刷新工作台', title: '刷新工作台' })));
  app.replaceChildren(sidebar, h('div', { class: 'shell' }, topbar, h('main', { id: 'main', tabindex: '-1' })));
  renderMain();
}
function renderMain() {
  const main = $('#main'); if (!main) return;
  if (!state.connection && !state.data) {
    main.replaceChildren(empty('连接工作台服务', '启动本地服务后重试。远程运行时，请先填写访问令牌。', h('div', { class: 'inline-actions' }, button('重试连接', boot, 'primary', 'refresh'), button('连接设置', () => openConnection(), 'secondary', 'sliders')), 'link'));
    return;
  }
  if (!state.projectId) { main.replaceChildren(welcome()); return; }
  if (!state.data) { main.replaceChildren(h('div', { class: 'loading-panel', role: 'status' }, h('span', { class: 'spinner' }), '正在加载项目…')); return; }
  const page = pages[state.page];
  const action = state.page === 'assets' ? button('新建资产', openNewAsset, 'primary', 'plus') : state.page === 'direction' ? button('发布风格版本', () => openPublishStyle(), 'primary', 'plus') : state.page === 'review' ? button('新建盲评', openEvaluationCreate, 'primary', 'plus') : state.page === 'delivery' ? button('创建资产包', () => openExport(), 'primary', 'box') : null;
  main.replaceChildren(h('div', { class: 'page-heading' }, h('div', {}, h('div', { class: 'eyebrow' }, 'PROJECT / ' + String(state.data.project.target_engine || 'generic').toUpperCase()), h('h1', {}, page.title), h('p', {}, page.subtitle)), action), ({ assets: renderAssets, direction: renderDirection, review: renderReview, delivery: renderDelivery, activity: renderActivity })[state.page]());
}
function welcome() {
  return h('div', { class: 'welcome' }, h('div', { class: 'welcome-copy' }, h('span', { class: 'eyebrow' }, 'FROM DIRECTION TO DELIVERY'), h('h1', {}, '一间有记忆的', h('br'), h('em', {}, '游戏美术工作室。')), h('p', { class: 'welcome-intro' }, '把参考、判断与创作放进同一个项目。让风格能够延续，让资产能够交付。'), h('div', { class: 'inline-actions' }, button('创建第一个项目', openNewProject, 'primary', 'plus'), button('打开本地示例', createDemo, 'secondary', 'arrow')), h('p', { class: 'fine-print' }, '示例使用可复现的程序化素材，无需模型密钥。')),
    h('div', { class: 'welcome-board', 'aria-hidden': 'true' }, h('div', { class: 'board-label' }, 'THE ART OF CONSISTENCY', h('span', {}, '01 / 03')), h('div', { class: 'board-shapes' }, h('div', { class: 'shape-sun' }), h('div', { class: 'shape-arch' }), h('div', { class: 'shape-leaf' })), h('div', { class: 'board-swatches' }, ['#243b30', '#67856a', '#c4e5b4', '#d6b57d', '#f3efe3'].map(color => h('i', { style: `background:${color}` }))), h('div', { class: 'board-caption' }, '一个方向，无数次一致的创作。')),
    h('div', { class: 'welcome-steps' }, [['01', '定下方向', '参考图、色板与可执行的美术规则。'], ['02', '组织创作', '生成、上传、检查与独立评审。'], ['03', '交付游戏', '带来源记录的资产包与引擎验证。']].map(([number, title, text]) => h('div', {}, h('span', {}, number), h('h3', {}, title), h('p', {}, text)))));
}
async function createDemo() {
  const result = await api('/api/demo', {}); const project = result.project || result;
  state.projects = values(await api('/api/projects')); state.projectId = project.id; state.page = 'assets'; await refreshProject(); toast('本地示例已就绪，素材等待你的评审。');
}
function renderStats() {
  const assets = values(state.data.assets); const project = state.data.project;
  const approved = assets.filter(a => a.status === 'approved' && !a.stale).length;
  const waiting = assets.filter(a => ['needs_review', 'changes_requested'].includes(a.status)).length;
  return h('div', { class: 'stats' },
    h('div', { class: 'stat' }, h('div', {}, h('span', {}, '全部资产'), icon('grid', 18)), h('strong', {}, assets.length), h('small', {}, '同一个项目中的创作')),
    h('div', { class: 'stat' }, h('div', {}, h('span', {}, '等待评审'), icon('eye', 18)), h('strong', {}, waiting), h('small', {}, '等待判断与修改意见')),
    h('div', { class: 'stat' }, h('div', {}, h('span', {}, '可以交付'), icon('check', 18)), h('strong', {}, approved), h('small', {}, '技术检查通过且已批准')),
    h('div', { class: 'stat budget-stat' }, h('div', {}, h('span', {}, '已计入费用'), icon('bolt', 18)), h('strong', {}, money(project.spent_usd)), project.estimated_spend_usd > 0 && h('small', { class: 'cost-estimate' }, `其中 ${money(project.estimated_spend_usd)} 尚为估算`), h('small', {}, `已预留 ${money(project.reserved_usd)} / 预算 ${money(project.budget_usd)}`)));
}
function renderAssets() {
  const root = h('div', {}, renderStats());
  const search = input('search', state.query, { type: 'search', placeholder: '搜索名称、家族或素材标识…', 'aria-label': '搜索资产', oninput: e => { state.query = e.target.value; updateGrid(); } });
  const filters = h('div', { class: 'filter-tabs', 'aria-label': '按状态筛选' }, [['all', '全部资产'], ['needs_review', '待评审'], ['approved', '已批准'], ['planned', '待制作']].map(([value, label]) => button(label, () => { state.filter = value; $('.filter-tabs .selected')?.classList.remove('selected'); renderMain(); }, `filter-tab ${state.filter === value ? 'selected' : ''}`, null, { 'aria-pressed': state.filter === value })));
  root.append(h('div', { class: 'asset-toolbar' }, filters, h('div', { class: 'toolbar-right' }, h('div', { class: 'search-field' }, icon('search', 17), search), select('category-filter', [['all', '所有类别'], ...Object.entries(categoryLabels)], state.category, { 'aria-label': '资产类别', onchange: e => { state.category = e.target.value; updateGrid(); } }))));
  root.append(h('div', { id: 'asset-grid', class: 'asset-grid' }));
  queueMicrotask(updateGrid);
  return root;
}
function updateGrid() {
  const grid = $('#asset-grid'); if (!grid || !state.data) return;
  const allAssets = values(state.data.assets);
  const assets = allAssets.filter(asset => (state.filter === 'all' || asset.status === state.filter) && (state.category === 'all' || asset.category === state.category) && `${asset.name} ${asset.slug} ${asset.family} ${asset.entity}`.toLowerCase().includes(state.query.toLowerCase()));
  if (!assets.length) {
    grid.replaceChildren(empty(allAssets.length ? '没有匹配的资产' : '从第一件素材开始', allAssets.length ? '试试其他名称，或清除筛选条件。' : '先确定美术方向，再建立角色、道具或界面素材。', allAssets.length ? button('清除筛选', () => { state.filter = 'all'; state.category = 'all'; state.query = ''; renderMain(); }) : button(state.data.project.active_style_id ? '新建资产' : '建立美术方向', () => state.data.project.active_style_id ? openNewAsset() : navigate('direction'), 'primary', 'plus')));
    return;
  }
  grid.replaceChildren(...assets.map(assetCard));
}
function assetCard(asset) {
  const preview = art(assetImage(asset), asset.name, asset.spec?.pixel_art ? 'pixel-art' : '');
  const card = h('button', { type: 'button', class: 'asset-card', onclick: () => openAsset(asset.id).catch(report), 'aria-label': `${asset.name}，${statusLabels[asset.status] || asset.status}，打开详情` }, h('div', { class: 'asset-preview' }, preview, badge(asset.stale ? 'stale' : asset.status), h('span', { class: 'card-open' }, icon('arrow', 17))), h('div', { class: 'asset-card-info' }, h('div', { class: 'asset-title-row' }, h('h3', {}, asset.name), h('span', { class: 'category-dot' }, categoryLabels[asset.category] || asset.category)), h('p', {}, asset.family || asset.slug), h('div', { class: 'asset-card-meta' }, h('span', {}, `${asset.spec?.width || '—'} × ${asset.spec?.height || '—'}`), h('span', {}, `风格 v${asset.style_version || values(state.data.styles).find(s => s.id === asset.style_id)?.version || '—'}`))));
  return card;
}
function renderDirection() {
  const styles = values(state.data.styles);
  if (!styles.length) return empty('为项目建立第一份美术方向', '记录色板、形状、材质和参考图。发布后，新增资产会固定使用这个版本。', button('建立美术方向', () => openPublishStyle(), 'primary', 'palette'), 'palette');
  const selected = styles.find(s => s.id === state.selectedStyleId) || styles.find(s => s.id === state.data.project.active_style_id) || styles[0];
  const spec = selected.spec || {};
  return h('div', { class: 'direction-layout' }, h('div', { class: 'direction-main' }, h('section', { class: 'direction-hero panel' }, h('div', { class: 'direction-top' }, h('span', { class: 'eyebrow' }, 'STYLE MEMORY'), badge('approved', selected.id === state.data.project.active_style_id ? '当前默认版本' : '历史版本')), h('h2', {}, selected.name), h('p', {}, spec.summary || '此版本未填写概述。'), h('div', { class: 'palette-row' }, values(spec.palette).map(color => h('div', { class: 'palette-swatch' }, h('span', { style: /^#[0-9a-fA-F]{6}$/.test(color) ? `background:${color}` : '' }), h('code', {}, color)))), h('div', { class: 'direction-foot' }, h('span', {}, `版本 ${selected.version} · ${when(selected.created_at)}`), h('code', { title: selected.fingerprint || '' }, truncate(selected.fingerprint, 16)))),
    h('section', { class: 'panel' }, sectionHeading('设计规则', '将可复用的判断写清楚，供创作者执行与评审。'), values(spec.rules).length ? h('div', { class: 'rule-list' }, values(spec.rules).map((rule, index) => h('article', { class: 'rule' }, h('span', { class: 'rule-number' }, String(index + 1).padStart(2, '0')), h('div', {}, h('div', { class: 'rule-tags' }, h('span', { class: 'tag' }, scopeLabels[rule.scope] || rule.scope, rule.target && rule.target !== '*' ? ` / ${rule.target}` : ''), h('span', { class: `tag ${rule.strength === 'must' ? 'required' : ''}` }, rule.strength === 'must' ? '必须遵守' : '建议遵守')), h('h3', {}, rule.instruction), rule.reason && h('p', {}, rule.reason))))) : h('p', { class: 'muted' }, '这个版本尚未记录规则。')),
    h('section', { class: 'panel' }, sectionHeading('参考图', '风格、身份、构图与使用场景分别记录。'), values(spec.references).length ? h('div', { class: 'reference-grid' }, values(spec.references).map(ref => h('div', { class: 'reference-card' }, art(objectURL(ref.object_hash), ref.label), h('strong', {}, ref.label || '未命名参考'), h('span', {}, roleLabels[ref.role] || ref.role)))) : h('p', { class: 'muted' }, '尚未添加参考图。可在下一个版本中上传。'))),
    h('aside', { class: 'direction-aside' }, h('section', { class: 'panel' }, sectionHeading('版本历史'), h('div', { class: 'version-list' }, styles.slice().sort((a, b) => b.version - a.version).map(style => button(`v${style.version} · ${style.name}`, () => { state.selectedStyleId = style.id; renderMain(); }, `version-button ${style.id === selected.id ? 'selected' : ''}`, style.id === state.data.project.active_style_id ? 'flag' : 'clock')))), note('发布新版本会更新默认方向。已有资产仍固定原版本，需在资产详情中明确切换。'), button('基于此版本继续完善', () => openPublishStyle(selected), 'secondary', 'plus')));
}
function renderReview() {
  const assets = values(state.data.assets).filter(a => ['needs_review', 'changes_requested'].includes(a.status));
  const evaluations = values(state.data.evaluations);
  return h('div', {}, h('section', {}, sectionHeading('视觉评审队列', '技术检查不能代替美术判断。点击素材，查看真实尺寸并给出意见。', h('span', { class: 'count-chip' }, assets.length)), assets.length ? h('div', { class: 'asset-grid' }, assets.map(assetCard)) : empty('当前评审队列已清空', '新生成或收到修改意见的资产会出现在这里。', button('返回资产工作台', () => navigate('assets'), 'secondary', 'grid'), 'check')),
    h('section', { class: 'section-spaced' }, sectionHeading('独立盲评', '隐藏生成者与工具名称，在相同标准下比较候选结果。', button('新建比较', openEvaluationCreate, 'secondary', 'plus')), evaluations.length ? h('div', { class: 'evaluation-list' }, evaluations.map(evaluation => h('button', { class: 'evaluation-row', type: 'button', onclick: () => openEvaluation(evaluation.id).catch(report) }, h('div', { class: 'row-icon' }, icon('eye')), h('div', {}, h('h3', {}, evaluation.name), h('p', {}, when(evaluation.created_at))), badge(evaluation.state === 'completed' || evaluation.status === 'completed' || evaluation.completed_at ? 'approved' : 'needs_review', evaluation.state === 'completed' || evaluation.status === 'completed' || evaluation.completed_at ? '已完成' : '等待评判'), icon('chevron', 18)))) : h('div', { class: 'panel soft-panel' }, h('h3', {}, '先产出候选，再独立比较'), h('p', {}, '选取至少两份已就绪的结果，冻结比较材料，并为评审者隐藏来源。评分只记录判断，不自动证明某种方法更好。'))));
}
function renderDelivery() {
  const exports = values(state.data.exports);
  const targets = [['godot', 'Godot', '原生纹理与可运行预览项目', 'box'], ['phaser', 'Phaser', '图集、帧定义与 Web 游戏素材', 'grid'], ['generic', '通用资产包', 'PNG、来源清单与离线预览', 'file']];
  return h('div', {}, h('div', { class: 'export-targets' }, targets.map(([target, title, text, symbol]) => h('section', { class: 'export-target panel' }, h('div', { class: `target-logo target-${target}` }, icon(symbol, 26)), h('h2', {}, title), h('p', {}, text), button('创建资产包', () => openExport(target), 'secondary', 'arrow')))), h('section', { class: 'section-spaced' }, sectionHeading('交付记录', '打包和引擎验收分别记录；下载包内包含素材与完整来源。'), exports.length ? h('div', { class: 'export-list' }, exports.map(record => h('article', { class: 'panel export-record' }, h('div', { class: 'export-summary' }, h('div', { class: 'row-icon' }, icon('box')), h('div', {}, h('h3', {}, `${String(record.target).toUpperCase()} 资产包`), h('p', {}, `${when(record.created_at)} · ${truncate(record.id, 14)}`)), badge(record.status === 'failed' ? 'failed' : 'ready', record.status === 'failed' ? '打包失败' : '已打包')), h('div', { class: 'export-validation' }, h('span', {}, '交付验收'), validationBadge(record.validation), record.validation?.log && h('details', {}, h('summary', {}, '查看验收日志'), h('pre', {}, typeof record.validation.log === 'string' ? record.validation.log : json(record.validation.log)))), h('div', { class: 'inline-actions' }, button('下载资产包', () => download(record.download_url || `/api/exports/${encodeURIComponent(record.id)}/download`, `${state.data.project.name}-${record.target}.zip`), 'primary small', 'download'), button('执行验收', async () => { await api(`/api/exports/${encodeURIComponent(record.id)}/validate`, {}); await refreshProject(); toast('验收结果已更新。'); }, 'secondary small', 'check'), button('查看来源清单', () => openJSON('资产包来源清单', record.manifest || {}), 'ghost small', 'file'))))) : empty('还没有交付记录', '先批准素材，再为目标引擎创建资产包。', button('查看待评审素材', () => navigate('review'), 'secondary', 'eye'), 'box')));
}
function validationBadge(validation) {
  const status = validation?.status;
  return status === 'passed' ? badge('approved', '验收通过') : status === 'failed' ? badge('failed', '验收失败') : status === 'unavailable' ? badge('planned', '当前环境不可验证') : badge('planned', '尚未验收');
}
function renderActivity() {
  const events = values(state.data.events);
  return h('section', { class: 'panel activity-panel' }, sectionHeading('发生在这个项目中', '系统记录与声明的操作者信息。'), events.length ? h('ol', { class: 'timeline' }, events.slice().sort((a, b) => String(b.created_at).localeCompare(String(a.created_at))).map(event => h('li', {}, h('span', { class: 'timeline-dot' }), h('div', { class: 'timeline-content' }, h('div', {}, h('h3', {}, eventLabel(event.kind || event.type || event.action)), h('time', {}, when(event.created_at))), h('p', {}, event.actor ? `操作者：${event.actor}` : event.message || '项目事件'), h('details', {}, h('summary', {}, '查看记录'), h('pre', {}, json(event.data || event.details || event.payload || event))))))) : h('p', { class: 'muted' }, '暂时没有记录。'));
}
function eventLabel(value) { return ({ project_created: '创建项目', style_published: '发布风格版本', asset_created: '建立资产任务', generation_queued: '提交生成任务', attempt_completed: '生成结果已归档', review_submitted: '提交视觉评审', asset_rebased: '资产切换风格版本', export_created: '创建引擎资产包', export_validated: '执行引擎验收', evaluation_created: '创建独立盲评', evaluation_completed: '完成独立盲评' })[value] || String(value || '项目记录').replaceAll('_', ' '); }
function openJSON(title, value) { openDialog(title, '结构化记录', h('pre', { class: 'json-view' }, json(value)), { wide: true, kind: 'json' }); }
function openConnection(message = '') {
  const body = form(async data => { setToken(String(data.get('token') || '')); closeDialog(); await boot(); }, note('本地运行通常不需要令牌。远程服务如配置了访问令牌，请在此填写；仅保留在当前页面内存中。'), message && h('p', { class: 'form-error' }, message), field('访问令牌', input('token', '', { type: 'password', autocomplete: 'off', placeholder: hasToken() ? '填写新令牌，或留空清除' : '仅远程受保护服务需要' })), formFooter('连接工作台'));
  openDialog('连接设置', '令牌不会写入项目、浏览器存储或导出包。', body, { kind: 'connection' });
}
function openProjectSettings() {
  const project = state.data?.project;
  if (!project) return;
  const body = form(async data => {
    await api(`/api/projects/${encodeURIComponent(project.id)}`, {
      name: String(data.get('name')).trim(), brief: String(data.get('brief')).trim(),
      target_engine: data.get('target_engine'), budget_usd: Number(data.get('budget_usd')),
    }, 'PATCH');
    closeDialog(); await refreshProject(); toast('项目设置已保存。');
  }, field('项目名称', input('name', project.name, { required: true, maxlength: 120 })),
  field('游戏与美术目标', textArea('brief', project.brief || '', 4)),
  h('div', { class: 'form-grid' },
    field('主要交付目标', select('target_engine', [['godot', 'Godot'], ['phaser', 'Phaser'], ['generic', '通用资产包']], project.target_engine)),
    field('项目预算（美元）', input('budget_usd', project.budget_usd, { type: 'number', min: 0, step: '0.01', required: true }), `当前已计入 ${money(project.spent_usd)}，预留 ${money(project.reserved_usd)}。`)),
  button('创建另一个项目', openNewProject, 'ghost small', 'plus'), formFooter('保存项目设置'));
  openDialog('项目设置', '调整项目目标与预算，不会改动已经发布的风格。', body, { kind: 'project-settings' });
}
function openAssetSpec(asset) {
  const spec = asset.spec || {};
  const recipes = ['potion', 'gem', 'coin', 'shield', 'star', 'lantern'];
  const extraRecipes = recipes.includes(spec.recipe) ? [] : [[spec.recipe, spec.recipe]];
  const body = form(async data => {
    const extra = parseJSON(data.get('extra'), '技术设置');
    const next = { ...extra, width: Number(data.get('width')), height: Number(data.get('height')),
      transparent: data.has('transparent'), pixel_art: data.has('pixel_art'),
      pivot: [Number(data.get('pivot_x')), Number(data.get('pivot_y'))],
      prompt: String(data.get('prompt')).trim(), negative_prompt: String(data.get('negative_prompt') || '').trim(), recipe: data.get('recipe') };
    await api(`/api/assets/${encodeURIComponent(asset.id)}/spec`, next, 'PATCH');
    await refreshProject(); await openAsset(asset.id); toast('创作要求已更新，历史结果保留，需重新制作和评审。');
  }, field('创作要求', textArea('prompt', spec.prompt || '', 4, { required: true })),
  field('需要避免', textArea('negative_prompt', spec.negative_prompt || '', 2)),
  h('div', { class: 'form-grid four' },
    field('宽度（px）', input('width', spec.width || 128, { type: 'number', min: 8, max: 4096, required: true })),
    field('高度（px）', input('height', spec.height || 128, { type: 'number', min: 8, max: 4096, required: true })),
    field('锚点 X', input('pivot_x', spec.pivot?.[0] ?? .5, { type: 'number', min: 0, max: 1, step: .01, required: true })),
    field('锚点 Y', input('pivot_y', spec.pivot?.[1] ?? .5, { type: 'number', min: 0, max: 1, step: .01, required: true }))),
  h('div', { class: 'inline-checks' }, check('透明背景', 'transparent', spec.transparent), check('像素素材', 'pixel_art', spec.pixel_art)),
  field('程序化素材配方', select('recipe', [['potion', '药水'], ['gem', '宝石'], ['coin', '金币'], ['shield', '盾牌'], ['star', '星形'], ['lantern', '提灯'], ...extraRecipes], spec.recipe || 'potion')),
  h('details', { class: 'advanced' }, h('summary', {}, '技术设置（可选）'), field('颜色限制、占比和动画定义', textArea('extra', json(Object.fromEntries(Object.entries(spec).filter(([key]) => !['width', 'height', 'transparent', 'pixel_art', 'pivot', 'prompt', 'negative_prompt', 'recipe'].includes(key)))), 5, { class: 'code-input', spellcheck: 'false' }), '保留当前技术设置；只填写工作台支持的字段。')),
  note('修改要求会使原有批准失效。已完成的图片与评审仍可追溯。'), formFooter('保存创作要求'));
  openDialog(`修改要求 · ${asset.name}`, '将具体反馈写入下一次制作要求。', body, { wide: true, kind: 'edit-spec' });
}
function openNewProject() {
  const body = form(async data => {
    const project = await api('/api/projects', { name: String(data.get('name')).trim(), brief: String(data.get('brief')).trim(), target_engine: data.get('target_engine'), budget_usd: Number(data.get('budget_usd')) });
    state.projects = values(await api('/api/projects')); state.projectId = project.id; state.page = 'direction'; state.data = null; closeDialog(); await refreshProject(); toast('项目已创建。接下来建立第一份美术方向。');
  }, field('项目名称', input('name', '', { required: true, maxlength: 100, placeholder: '例如：林间邮局' })), field('游戏与美术目标', textArea('brief', '', 4, { placeholder: '玩法、目标玩家、视觉感受，以及素材会出现的画面…', required: true })), h('div', { class: 'form-grid' }, field('主要交付目标', select('target_engine', [['godot', 'Godot'], ['phaser', 'Phaser'], ['generic', '通用资产包']], 'godot')), field('生成费用预算（美元）', input('budget_usd', 20, { type: 'number', min: '0', step: '0.01', required: true }), '程序化示例与本地上传不产生模型费用。')), formFooter('创建项目'));
  openDialog('开始一个新项目', '从项目目标开始，让后续创作使用同一份方向。', body, { kind: 'new-project' });
}
function openPublishStyle(base = null) {
  base ||= values(state.data?.styles).find(s => s.id === state.data.project.active_style_id);
  const spec = base?.spec || {};
  const refs = values(spec.references).map(ref => ({ ...ref }));
  const ruleList = h('div', { class: 'editable-rules' });
  let ruleIndex = 0;
  function addRule(rule = {}) {
    const id = rule.id || `rule-${Date.now().toString(36)}-${++ruleIndex}`;
    const block = h('div', { class: 'editable-rule', dataset: { ruleId: id } }, h('div', { class: 'rule-inputs' }, select('rule_scope', Object.entries(scopeLabels), rule.scope || 'project', { 'aria-label': '规则适用范围' }), input('rule_target', rule.target || '*', { placeholder: '范围标识；* 表示全部', 'aria-label': '适用范围标识', required: true }), select('rule_strength', [['must', '必须遵守'], ['should', '建议遵守']], rule.strength || 'must', { 'aria-label': '规则强度' }), button('移除规则', () => block.remove(), 'icon-button danger-text', 'x', { 'aria-label': '移除此规则' })), input('rule_instruction', rule.instruction || '', { placeholder: '写清楚可执行的美术要求', required: true, maxlength: 2000, 'aria-label': '美术要求' }), input('rule_reason', rule.reason || '', { placeholder: '为什么这样设计？', 'aria-label': '设计理由' }));
    ruleList.append(block);
  }
  (values(spec.rules).length ? spec.rules : [{ instruction: '在游戏原始尺寸下保持清晰轮廓，主体不被装饰细节遮盖。', reason: '确保玩家能够快速识别素材。' }]).forEach(addRule);
  const refsView = h('div', { class: 'reference-editor' });
  function renderRefs() {
    refsView.replaceChildren(...refs.map((ref, index) => h('div', { class: 'reference-edit-row' }, art(objectURL(ref.object_hash), ref.label), input('reference_label', ref.label || '', { placeholder: '参考图名称', 'aria-label': '参考图名称', oninput: e => { ref.label = e.target.value; } }), select('reference_role', Object.entries(roleLabels), ref.role || 'style', { 'aria-label': '参考图用途', onchange: e => { ref.role = e.target.value; } }), button('移除参考', () => { refs.splice(index, 1); renderRefs(); }, 'icon-button danger-text', 'x', { 'aria-label': '移除此参考图' }))));
  }
  renderRefs();
  const uploadRef = input('reference_upload', '', { type: 'file', accept: 'image/png,image/jpeg,image/webp', 'aria-label': '选择参考图', onchange: async event => {
    const file = event.target.files?.[0]; if (!file) return;
    event.target.disabled = true;
    try { const record = await api('/api/objects', await filePayload(file)); refs.push({ object_hash: record.object_hash, role: 'style', label: file.name.replace(/\.[^.]+$/, '') }); renderRefs(); toast('参考图已加入本次版本。'); }
    catch (error) { report(error); } finally { event.target.value = ''; event.target.disabled = false; }
  } });
  const body = form(async (data, node) => {
    const palette = String(data.get('palette') || '').split(/[\s,，]+/).filter(Boolean);
    if (palette.some(color => !/^#[0-9a-fA-F]{6}$/.test(color))) throw new Error('色板请使用六位颜色代码，如 #c4e5b4。');
    const rules = [...node.querySelectorAll('.editable-rule')].map(row => ({ id: row.dataset.ruleId, scope: $('[name=rule_scope]', row).value, target: $('[name=rule_target]', row).value.trim(), strength: $('[name=rule_strength]', row).value, instruction: $('[name=rule_instruction]', row).value.trim(), reason: $('[name=rule_reason]', row).value.trim() }));
    const nextSpec = { ...spec, summary: String(data.get('summary')).trim(), palette, rules, references: refs, tokens: parseJSON(data.get('tokens'), '设计变量') };
    await api(`/api/projects/${encodeURIComponent(state.projectId)}/styles`, { name: String(data.get('name')).trim(), spec: nextSpec });
    state.selectedStyleId = ''; closeDialog(); await refreshProject(); toast('风格版本已发布，已有资产保留原版本。');
  }, h('div', { class: 'form-grid' }, field('版本名称', input('name', base?.name || '初始美术方向', { required: true, maxlength: 120 })), field('色板', input('palette', values(spec.palette).join(' ') || '#243b30 #67856a #c4e5b4 #d6b57d #f3efe3', { placeholder: '#243b30 #c4e5b4' }), '以空格或逗号分隔六位颜色代码。')), field('方向概述', textArea('summary', spec.summary || '', 3, { placeholder: '这个游戏应该带来怎样的视觉感受？什么必须保持一致？', required: true })), sectionHeading('可执行的设计规则', '', button('添加规则', () => addRule(), 'secondary small', 'plus')), ruleList, h('div', { class: 'section-spaced' }, sectionHeading('参考图', '上传素材并注明它提供哪一种依据。'), refsView, field('上传参考图', uploadRef, 'PNG、JPEG 或 WebP，单张不超过 20 MB。')), h('details', { class: 'advanced' }, h('summary', {}, '设计变量（可选）'), field('变量 JSON', textArea('tokens', json(spec.tokens || {}), 5, { spellcheck: 'false', class: 'code-input' }), '用于复用间距、描边、主题颜色等明确参数。')), note('这个版本发布后将保持不变。以后需要调整时，再发布新版本；资产可以分别决定何时切换。'), formFooter('发布新版本'));
  openDialog(base ? '完善美术方向' : '建立美术方向', base ? `以 v${base.version} 为基础创建新版本。` : '一份可以复用、执行和评审的项目风格。', body, { wide: true, kind: 'publish-style' });
}
function openNewAsset() {
  if (!state.data?.project.active_style_id) { toast('请先发布第一份美术方向，再建立资产。'); navigate('direction'); return openPublishStyle(); }
  const assets = values(state.data.assets);
  const slug = input('slug', '', { required: true, pattern: '[a-z0-9](?:[a-z0-9_]|-)*', maxlength: 80, placeholder: '例如：forest-potion' });
  const name = input('name', '', { required: true, maxlength: 120, placeholder: '例如：森林药水', oninput: event => { if (!slug.dataset.edited) slug.value = event.target.value.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, ''); } });
  slug.addEventListener('input', () => { slug.dataset.edited = '1'; });
  const body = form(async data => {
    const record = await api(`/api/projects/${encodeURIComponent(state.projectId)}/assets`, { name: String(data.get('name')).trim(), slug: String(data.get('slug')).trim(), category: data.get('category'), family: String(data.get('family') || '').trim(), entity: String(data.get('entity') || '').trim(), style_id: data.get('style_id'), canonical_id: data.get('canonical_id') || null, dependencies: data.getAll('dependencies'), spec: { width: Number(data.get('width')), height: Number(data.get('height')), transparent: data.has('transparent'), pixel_art: data.has('pixel_art'), pivot: [Number(data.get('pivot_x')), Number(data.get('pivot_y'))], prompt: String(data.get('prompt')).trim(), negative_prompt: String(data.get('negative_prompt') || '').trim(), recipe: data.get('recipe') } });
    closeDialog(); await refreshProject(); toast('资产任务已建立。'); await openAsset(record.id);
  }, h('div', { class: 'form-grid' }, field('素材名称', name), field('素材标识', slug, '使用小写英文字母、数字、下划线或连字符。'), field('类别', select('category', Object.entries(categoryLabels), 'prop')), field('风格版本', select('style_id', values(state.data.styles).map(s => [s.id, `v${s.version} · ${s.name}`]), state.data.project.active_style_id)), field('资产家族', input('family', '', { placeholder: '例如：forest-consumables' })), field('实体标识', input('entity', '', { placeholder: '身份一致的角色或物体，可留空' }))), field('创作要求', textArea('prompt', '', 3, { required: true, placeholder: '主体、形状、姿态、材质、视角，以及游戏中的用途…' })), h('div', { class: 'form-grid four' }, field('宽度（px）', input('width', 256, { type: 'number', min: 8, max: 4096, required: true })), field('高度（px）', input('height', 256, { type: 'number', min: 8, max: 4096, required: true })), field('锚点 X', input('pivot_x', 0.5, { type: 'number', min: 0, max: 1, step: 0.01, required: true })), field('锚点 Y', input('pivot_y', 0.5, { type: 'number', min: 0, max: 1, step: 0.01, required: true }))), h('div', { class: 'inline-checks' }, check('透明背景', 'transparent', true), check('像素素材', 'pixel_art', false)), h('details', { class: 'advanced' }, h('summary', {}, '生产细节与依赖'), field('程序化素材配方', select('recipe', [['potion', '药水'], ['gem', '宝石'], ['coin', '金币'], ['shield', '盾牌'], ['star', '星形'], ['lantern', '提灯']], 'potion'), '仅在使用“程序化示例”生成时生效。AI 生成或上传使用上方创作要求。'), field('需要避免', textArea('negative_prompt', '', 2, { placeholder: '例如：裁切主体、额外文字、过度写实材质…' })), field('身份母版', select('canonical_id', [['', '无'], ...assets.filter(a => a.status === 'approved').map(a => [a.id, a.name])], ''), '需要延续特定角色或物品身份时，选择已批准的母版。'), h('fieldset', { class: 'dependency-list' }, h('legend', {}, '依赖资产'), assets.length ? assets.map(a => h('label', { class: 'check-label' }, input('dependencies', a.id, { type: 'checkbox' }), h('span', {}, a.name), badge(a.status))) : h('p', { class: 'muted' }, '尚无其他资产。'))), formFooter('建立资产任务'));
  openDialog('新建资产', '明确本次交付要求，并固定采用的美术版本。', body, { wide: true, kind: 'new-asset' });
}
async function openAsset(id, selectedAttemptId = '') {
  const asset = await api(`/api/assets/${encodeURIComponent(id)}`);
  state.detail = asset;
  const attempt = values(asset.attempts).find(a => a.id === selectedAttemptId) || currentAttempt(asset);
  const current = !attempt || attempt.id === asset.current_attempt_id;
  const imageUrl = objectURL(attempt?.output_hash) || assetImage(asset);
  const preview = art(imageUrl, asset.name, `inspector-image ${asset.spec?.pixel_art ? 'pixel-art' : ''}`);
  const nativeToggle = button('查看原始尺寸', node => { preview.classList.toggle('native-size'); const native = preview.classList.contains('native-size'); node.querySelector('span').textContent = native ? '适应画布' : '查看原始尺寸'; if (native) preview.style.setProperty('--native-width', `${asset.spec?.width || 256}px`); }, 'secondary small', 'search');
  const previewPanel = h('div', { class: 'inspector-preview-panel' }, preview, h('div', { class: 'preview-controls' }, h('span', {}, `${asset.spec?.width} × ${asset.spec?.height} px`), h('div', { class: 'inline-actions' }, imageUrl && button('下载图片', () => download(imageUrl, `${asset.slug}.png`), 'ghost small', 'download'), nativeToggle)), h('div', { class: 'asset-facts' }, stamp('类别', categoryLabels[asset.category] || asset.category), stamp('风格', `v${asset.style?.version || asset.style_version || '—'}`), stamp('背景', asset.spec?.transparent ? '透明' : '不透明'), stamp('锚点', values(asset.spec?.pivot).join(', ') || '0.5, 0.5')),
    h('div', { class: 'inspector-brief' }, h('div', { class: 'brief-heading' }, h('h3', {}, '创作要求'), button('修改要求', () => openAssetSpec(asset), 'ghost small', 'sliders', { disabled: ['queued', 'running', 'pending', 'unknown', 'awaiting_input'].includes(currentAttempt(asset)?.state) })), h('p', {}, asset.spec?.prompt || '—'), asset.spec?.negative_prompt && h('details', {}, h('summary', {}, '需要避免'), h('p', {}, asset.spec.negative_prompt))),
    values(asset.attempts).length > 0 && h('section', { class: 'attempt-section' }, sectionHeading('生成历史'), h('div', { class: 'attempt-list' }, values(asset.attempts).map((item, index) => h('button', { type: 'button', class: `attempt-row ${item.id === attempt?.id ? 'selected' : ''}`, onclick: () => openAsset(asset.id, item.id).catch(report) }, h('span', { class: 'attempt-number' }, String(values(asset.attempts).length - index).padStart(2, '0')), h('span', {}, h('strong', {}, item.provider || '外部素材'), h('small', {}, when(item.created_at))), badge(item.state))))));
  const info = h('div', { class: 'inspector-info' }, h('div', { class: 'inspector-status' }, badge(asset.stale ? 'stale' : asset.status), h('code', {}, asset.slug)), !current && note('正在查看历史结果。批准与后续制作以当前结果为准。'), asset.stale && note('依赖或风格已发生变化。请更新资产并重新评审后交付。'),
    h('div', { class: 'gate-summary' }, h('div', {}, icon('shield', 18), h('span', {}, '技术检查'), attempt?.qa ? badge(attempt.qa.passed ? 'approved' : 'failed', attempt.qa.passed ? '通过' : '未通过') : badge('planned', '待检查')), h('div', {}, icon('eye', 18), h('span', {}, '视觉评审'), badge(asset.approved_attempt_id === attempt?.id && !asset.stale ? 'approved' : asset.status === 'changes_requested' ? 'changes_requested' : 'planned', asset.approved_attempt_id === attempt?.id && !asset.stale ? '已批准' : '待确认'))),
    attempt?.qa && h('details', { class: 'qa-details', open: !attempt.qa.passed }, h('summary', {}, '查看技术检查'), h('ul', {}, values(attempt.qa.checks).map(item => h('li', { class: item.passed ? 'pass' : item.severity === 'error' ? 'fail' : 'warn' }, icon(item.passed ? 'check' : 'info', 15), h('span', {}, item.message || item.name))))),
    attempt?.error && h('p', { class: 'form-error' }, attempt.error));
  if (current) {
    if (attempt && ['queued', 'running', 'pending', 'unknown', 'awaiting_input'].includes(attempt.state)) info.append(pendingControls(asset, attempt));
    else info.append(generationControls(asset));
    if (attempt?.state === 'ready') info.append(reviewControls(asset, attempt));
  }
  if (attempt) info.append(h('details', { class: 'advanced' }, h('summary', {}, '来源与费用'), h('dl', { class: 'metadata' }, h('dt', {}, '生成方式'), h('dd', {}, attempt.provider || '—'), h('dt', {}, '模型'), h('dd', {}, attempt.model || '未指定 / 不适用'), h('dt', {}, '声明的创作者'), h('dd', {}, attempt.actor || '—'), h('dt', {}, '费用估计'), h('dd', {}, money(attempt.estimated_cost)), h('dt', {}, '实际费用'), h('dd', {}, attempt.actual_cost === null || attempt.actual_cost === undefined ? '未确认' : money(attempt.actual_cost)), h('dt', {}, '内容指纹'), h('dd', {}, h('code', {}, attempt.output_hash || '尚无文件'))), button('查看完整生成记录', () => openJSON('生成记录', attempt), 'ghost small', 'file')));
  info.append(h('details', { class: 'advanced' }, h('summary', {}, '版本与依赖'), h('p', { class: 'muted' }, '风格切换会使当前批准失效；历史记录仍然保留。'), h('div', { class: 'inline-controls' }, select('rebase_style', values(state.data.styles).map(s => [s.id, `v${s.version} · ${s.name}`]), asset.style_id, { 'aria-label': '切换到风格版本' }), button('切换版本', async node => { const target = node.previousElementSibling.value; if (target === asset.style_id) return toast('资产已采用此版本。'); await api(`/api/assets/${encodeURIComponent(asset.id)}/rebase`, { style_id: target }); await refreshProject(); await openAsset(asset.id); toast('风格版本已切换，需要重新生产和评审。'); }, 'secondary small')), h('p', { class: 'muted' }, values(asset.dependencies).length ? '依赖：' + values(asset.dependencies).map(id => values(state.data.assets).find(a => a.id === id)?.name || id).join('、') : '没有依赖资产。'), asset.canonical_id && h('p', { class: 'muted' }, '身份母版：' + (values(state.data.assets).find(a => a.id === asset.canonical_id)?.name || asset.canonical_id))));
  if (values(asset.reviews).length) info.append(h('section', { class: 'review-history' }, h('h3', {}, '评审记录'), values(asset.reviews).map(review => h('article', {}, h('div', {}, badge(review.decision === 'approve' ? 'approved' : 'changes_requested'), h('span', {}, `${review.actor} · ${review.actor_type === 'agent' ? 'Agent' : '人工声明'}`)), h('p', {}, review.note || '未填写意见'), h('small', {}, when(review.created_at))))));
  openDialog(asset.name, `${asset.family || categoryLabels[asset.category] || asset.category} · ${asset.slug}`, h('div', { class: 'inspector' }, previewPanel, info), { wide: true, kind: 'asset' });
  state.detail = asset;
}
function generationControls(asset) {
  const providers = state.providers.length ? state.providers : [{ id: 'external', name: '外部上传', available: true }, { id: 'procedural', name: '程序化示例', available: true }];
  const choices = providers.map(p => [p.id, `${p.name || p.id}${p.available ? '' : '（未配置）'}`]);
  const providerSelect = select('provider', choices, providers.find(p => p.available)?.id || 'external');
  const hint = h('p', { class: 'field-help provider-hint' });
  const model = input('model', '', { placeholder: '留空使用服务端配置' });
  const estimated = input('estimated_cost', 0, { type: 'number', min: '0', step: '0.0001', required: true });
  const submit = h('button', { type: 'submit', class: 'button primary full-width' }, icon('bolt', 17), '开始制作');
  function updateProvider() {
    const provider = providers.find(p => p.id === providerSelect.value);
    submit.disabled = provider?.available === false;
    model.disabled = ['procedural', 'external'].includes(providerSelect.value);
    hint.textContent = provider?.reason || (providerSelect.value === 'procedural' ? '生成可复现的程序化配方素材，用于跑通生产流程；不是 AI 绘图。' : providerSelect.value === 'external' ? '建立待上传记录，然后导入已有的 PNG、JPEG 或 WebP。' : '使用服务端已配置的模型连接；本次调用会按填写的费用估计预留预算。');
    if (['procedural', 'external', 'comfyui'].includes(providerSelect.value)) estimated.value = '0';
  }
  providerSelect.addEventListener('change', updateProvider); updateProvider();
  const body = form(async data => {
    const options = parseJSON(data.get('options'), '生成选项');
    const attempt = await api(`/api/assets/${encodeURIComponent(asset.id)}/generate`, { provider: data.get('provider'), model: data.get('model') || '', actor: String(data.get('actor')).trim(), estimated_cost: Number(data.get('estimated_cost')), options, idempotency_key: crypto.randomUUID() });
    await refreshProject(); await openAsset(asset.id); toast(attempt.state === 'awaiting_input' || data.get('provider') === 'external' ? '上传任务已建立，请导入素材。' : '制作任务已提交。');
  }, sectionHeading(asset.current_attempt_id ? '继续制作' : '制作这件素材'), field('生成方式', providerSelect), hint, h('div', { class: 'form-grid' }, field('创作者标识', input('actor', 'studio', { required: true, maxlength: 120 })), field('预估费用（美元）', estimated)), h('details', { class: 'advanced' }, h('summary', {}, '模型与生成选项'), field('模型', model), field('选项 JSON', textArea('options', '{}', 3, { class: 'code-input', spellcheck: 'false' }), '按所选适配器的选项填写；密钥只在服务端配置。')), submit);
  return h('section', { class: 'production-controls' }, body);
}
function pendingControls(asset, attempt) {
  const section = h('section', { class: 'pending-controls' }, h('h3', {}, statusLabels[attempt.state] || attempt.state));
  if (attempt.provider === 'external') section.append(button('下载生成简报', () => download(`/api/attempts/${encodeURIComponent(attempt.id)}/packet`, `${asset.slug}-brief.zip`), 'secondary small', 'download'), h('p', { class: 'field-help' }, '包含本次冻结的创作要求与实际参考图，供外部工具或其他 Agent 使用。'));
  if (['queued', 'running'].includes(attempt.state)) section.append(note('任务正在处理。无需重复提交，结果会出现在当前资产中。'));
  if (['pending', 'unknown'].includes(attempt.state)) section.append(note(attempt.state === 'unknown' ? '服务端尚不能确定远端是否已生成。先核实结果，再导入文件或确认失败，避免重复计费。' : '远端任务已接受。查询结果不会重新提交生成请求。'), button('查询远端结果', async () => { await api(`/api/attempts/${encodeURIComponent(attempt.id)}/poll`, {}); await refreshProject(); await openAsset(asset.id); toast('远端状态已更新。'); }, 'secondary', 'refresh'));
  if (['awaiting_input', 'unknown'].includes(attempt.state)) {
    const upload = input('image', '', { type: 'file', accept: 'image/png,image/jpeg,image/webp', required: true });
    section.append(form(async data => {
      const payload = await filePayload(data.get('image'));
      const cost = String(data.get('actual_cost') || '').trim();
      await api(`/api/attempts/${encodeURIComponent(attempt.id)}/image`, { ...payload, actor: String(data.get('actor')).trim(), ...(cost ? { actual_cost: Number(cost) } : {}) });
      await refreshProject(); await openAsset(asset.id); toast('素材已归档，技术检查已完成。');
    }, field('上传已完成的素材', upload, 'PNG、JPEG 或 WebP，单张不超过 20 MB。'), h('div', { class: 'form-grid' }, field('导入者', input('actor', 'studio', { required: true })), field('实际费用（可选）', input('actual_cost', '', { type: 'number', min: '0', step: '0.0001', placeholder: '未知时留空' }))), h('button', { type: 'submit', class: 'button primary full-width' }, icon('upload', 17), '导入并检查')));
  }
  if (['unknown', 'pending'].includes(attempt.state)) section.append(h('details', { class: 'advanced' }, h('summary', {}, '人工核实为失败'), form(async data => {
    const cost = String(data.get('actual_cost') || '').trim();
    await api(`/api/attempts/${encodeURIComponent(attempt.id)}/resolve`, { outcome: 'failed', note: String(data.get('note')).trim(), ...(cost ? { actual_cost: Number(cost) } : {}) });
    await refreshProject(); await openAsset(asset.id); toast('核实记录已保存。');
  }, field('核实说明', textArea('note', '', 2, { required: true, placeholder: '说明在哪核实，以及远端的最终结果。' })), field('已发生费用（可选）', input('actual_cost', '', { type: 'number', min: '0', step: '0.0001', placeholder: '未知时留空' })), h('button', { type: 'submit', class: 'button secondary full-width' }, '记录失败结果'))));
  return section;
}
function reviewControls(asset, attempt) {
  let decision = 'approve';
  const body = form(async data => {
    await api(`/api/attempts/${encodeURIComponent(attempt.id)}/review`, { decision, actor: String(data.get('actor')).trim(), actor_type: data.get('actor_type'), note: String(data.get('note')).trim(), dimensions: {} });
    await refreshProject(); await openAsset(asset.id); toast(decision === 'approve' ? '视觉评审已批准。' : '修改意见已记录。');
  }, sectionHeading('视觉评审'), h('p', { class: 'field-help' }, '在原始尺寸与游戏使用场景下判断。操作者身份为声明信息；Agent 评审者应与创作者不同。'), h('div', { class: 'form-grid' }, field('评审者', input('actor', 'art-director', { required: true, maxlength: 120 })), field('评审方式', select('actor_type', [['human', '人工评审（声明）'], ['agent', '独立 Agent']], 'human'))), field('判断与修改理由', textArea('note', '', 3, { required: true, placeholder: '主体辨识、家族一致性、细节与游戏画面中的表现…' })), h('div', { class: 'review-actions' }, h('button', { type: 'submit', class: 'button secondary', onclick: () => { decision = 'revise'; } }, '要求修改'), h('button', { type: 'submit', class: 'button primary', disabled: !attempt.qa?.passed || asset.stale, onclick: () => { decision = 'approve'; } }, icon('check', 17), '批准素材')), !attempt.qa?.passed && h('p', { class: 'field-help' }, '当前技术检查未通过，修复后才能批准。'));
  return h('section', { class: 'visual-review' }, body);
}
function openExport(target = state.data.project.target_engine || 'generic') {
  const assets = values(state.data.assets).filter(a => a.status === 'approved' && !a.stale);
  if (!assets.length) { toast('当前没有可交付素材。请先完成技术检查与视觉批准。'); navigate('review'); return; }
  const body = form(async data => {
    const ids = data.getAll('asset_ids'); if (!ids.length) throw new Error('请至少选择一件素材。');
    await api(`/api/projects/${encodeURIComponent(state.projectId)}/exports`, { target: data.get('target'), asset_ids: ids });
    closeDialog(); state.page = 'delivery'; await refreshProject(); toast('资产包已创建，可以下载或继续验收。');
  }, field('交付目标', select('target', [['godot', 'Godot'], ['phaser', 'Phaser'], ['generic', '通用资产包']], target)), h('fieldset', { class: 'export-assets' }, h('legend', {}, '包含的素材'), assets.map(asset => h('label', { class: 'export-asset-choice' }, input('asset_ids', asset.id, { type: 'checkbox', checked: true }), art(assetImage(asset), asset.name), h('span', {}, h('strong', {}, asset.name), h('small', {}, `${asset.spec?.width} × ${asset.spec?.height}`)), badge('approved')))), note('资产包将保留所选素材、风格版本、生成来源与评审记录。引擎验证在打包完成后单独执行。'), formFooter('创建资产包'));
  openDialog('创建引擎资产包', '只包含当前已批准、依赖仍有效的素材。', body, { kind: 'export' });
}
async function openEvaluationCreate() {
  if (!state.data) return;
  const details = await Promise.all(values(state.data.assets).map(a => api(`/api/assets/${encodeURIComponent(a.id)}`)));
  const candidates = details.flatMap(asset => values(asset.attempts).filter(a => a.state === 'ready' && a.output_hash).map(attempt => ({ asset, attempt })));
  if (candidates.length < 2) { toast('需要至少两份已就绪的生成结果，才能建立比较。'); return; }
  const body = form(async data => {
    const ids = data.getAll('attempt_ids'); if (ids.length < 2) throw new Error('请至少选取两份候选结果。');
    const evaluation = await api(`/api/projects/${encodeURIComponent(state.projectId)}/evaluations`, { name: String(data.get('name')).trim(), attempt_ids: ids, holdout_subjects: String(data.get('holdout_subjects') || '').split('\n').map(x => x.trim()).filter(Boolean), actor: String(data.get('actor')).trim() });
    closeDialog(); await refreshProject(); await openEvaluation(evaluation.id); toast('盲评材料已冻结。请由未参与创作的评审者判断。');
  }, h('div', { class: 'form-grid' }, field('比较名称', input('name', '美术方向候选比较', { required: true, maxlength: 120 })), field('组织者', input('actor', 'review-coordinator', { required: true, maxlength: 120 }))), h('fieldset', { class: 'candidate-choices' }, h('legend', {}, '选择同一要求下的候选结果'), candidates.map(({ asset, attempt }) => h('label', { class: 'candidate-choice' }, input('attempt_ids', attempt.id, { type: 'checkbox' }), art(objectURL(attempt.output_hash), asset.name), h('span', {}, h('strong', {}, asset.name), h('small', {}, `${attempt.provider} · ${when(attempt.created_at)}`))))), field('后续迁移验证题材（每行一个，可选）', textArea('holdout_subjects', '', 3, { placeholder: '未在当前候选中出现过的角色、物品或场景…' }), '这份列表用于保留尚未制作的验证题材，不代表已通过迁移验证。'), note('建立后只向评审者展示随机标签和图片。请保持任务、尺寸与参考条件一致，避免把不同任务的差异误当成工具优劣。'), formFooter('冻结并建立盲评'));
  openDialog('建立独立盲评', '候选来源仅在组织比较时可见。', body, { wide: true, kind: 'new-evaluation' });
}
async function openEvaluation(id) {
  const evaluation = await api(`/api/evaluations/${encodeURIComponent(id)}`);
  const candidates = values(evaluation.candidates);
  const completed = evaluation.state === 'completed' || evaluation.status === 'completed' || Boolean(evaluation.completed_at) || Boolean(evaluation.result);
  const cards = h('div', { class: 'blind-grid' }, candidates.map(candidate => h('section', { class: 'blind-candidate', dataset: { label: candidate.label } }, h('div', { class: 'blind-heading' }, h('strong', {}, `候选 ${candidate.label}`), badge('ready', '匿名材料')), art(candidate.image_url || objectURL(candidate.object_hash || candidate.output_hash), `候选 ${candidate.label}`), !completed && h('div', { class: 'score-inputs' }, [['coherence', '风格一致性'], ['readability', '玩法可读性'], ['identity', '身份与要求一致性']].map(([key, label]) => field(label, select(`${key}_${candidate.label}`, [['', '请选择'], [1, '1 · 明显不符合'], [2, '2 · 多处偏差'], [3, '3 · 部分符合'], [4, '4 · 基本符合'], [5, '5 · 完全符合']].map(([v, text]) => [String(v), text]), '', { required: true, 'aria-label': `${candidate.label} ${label}` }))), field('依据', textArea(`note_${candidate.label}`, '', 2, { required: true, placeholder: '写下可以从图中观察到的依据。', 'aria-label': `${candidate.label} 评分依据` }))))));
  if (completed) {
    openDialog(evaluation.name || '独立盲评', '本轮评分已提交。记录来自声明的评审者身份。', h('div', {}, note('评分用于记录本轮判断。它不自动代表跨项目、跨题材的工具排名。', 'check'), cards, h('details', { class: 'advanced', open: true }, h('summary', {}, '评分与结论'), h('pre', { class: 'json-view' }, json(evaluation.result || evaluation.scores || evaluation)))), { wide: true, kind: 'evaluation' });
    return;
  }
  const body = form(async data => {
    const scores = candidates.map(candidate => ({ label: candidate.label, coherence: Number(data.get(`coherence_${candidate.label}`)), readability: Number(data.get(`readability_${candidate.label}`)), identity: Number(data.get(`identity_${candidate.label}`)), note: String(data.get(`note_${candidate.label}`) || '').trim() }));
    await api(`/api/evaluations/${encodeURIComponent(id)}/scores`, { actor: String(data.get('actor')).trim(), actor_type: data.get('actor_type'), scores, notes: String(data.get('notes') || '').trim() });
    await refreshProject(); await openEvaluation(id); toast('独立评审已记录。');
  }, note('1 表示明显不符合，3 表示部分符合，5 表示完全符合。先观察图片，再填写依据；不要根据猜测的工具或作者评分。'), evaluation.rubric && h('details', { class: 'advanced' }, h('summary', {}, '本轮评分标准'), h('pre', {}, typeof evaluation.rubric === 'string' ? evaluation.rubric : json(evaluation.rubric))), cards, h('div', { class: 'form-grid' }, field('独立评审者', input('actor', 'independent-reviewer', { required: true, maxlength: 120 })), field('评审方式', select('actor_type', [['human', '人工评审（声明）'], ['agent', '独立 Agent']], 'human'))), field('整体判断', textArea('notes', '', 3, { placeholder: '主要差异、判断条件，以及后续需要验证的题材…' })), formFooter('提交本轮评审'));
  openDialog(evaluation.name || '独立盲评', '候选顺序已打乱；来源对评审者隐藏。', body, { wide: true, kind: 'evaluation' });
}

dialog.addEventListener('cancel', () => { state.dialogKind = ''; state.detail = null; });
dialog.addEventListener('click', event => {
  if (event.target !== dialog) return;
  const bounds = dialog.getBoundingClientRect();
  if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) closeDialog();
});
window.addEventListener('hashchange', () => {
  const route = readRoute();
  if (route.projectId && route.projectId !== state.projectId && state.projects.some(p => p.id === route.projectId)) { state.page = route.page; switchProject(route.projectId).catch(report); }
  else if (pages[route.page]) navigate(route.page);
});
let polling = false;
setInterval(async () => {
  if (polling || document.hidden || !state.data || !state.projectId) return;
  const busy = values(state.data.assets).some(a => activeStates.has(a.status)) || values(state.detail?.attempts).some(a => activeStates.has(a.state));
  if (!busy) return;
  polling = true;
  try {
    await refreshProject(true);
    if (state.dialogKind === 'asset' && state.detail && (!dialog.contains(document.activeElement) || document.activeElement?.tagName === 'BUTTON')) {
      const assetId = state.detail.id;
      const fresh = await api(`/api/assets/${encodeURIComponent(assetId)}`);
      const prior = currentAttempt(state.detail); const next = currentAttempt(fresh);
      if (state.dialogKind === 'asset' && state.detail?.id === assetId && (prior?.state !== next?.state || prior?.id !== next?.id)) await openAsset(assetId);
    }
  } catch { /* A manual refresh exposes connection errors without interrupting a form. */ }
  finally { polling = false; }
}, 4500);

boot();
