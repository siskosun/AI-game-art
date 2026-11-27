/** Same-origin API. Credentials remain in this page's memory only. */
let bearer = '';
const images = new Map();
export function setToken(value) {
  bearer = value.trim();
  for (const url of images.values()) URL.revokeObjectURL(url);
  images.clear();
}
export function hasToken() { return Boolean(bearer); }
function endpoint(path) {
  const url = new URL(path, location.origin);
  if (url.origin !== location.origin || !/^\/(api\/|health$)/.test(url.pathname)) throw new Error('拒绝访问非本工作台接口。');
  return url.pathname + url.search;
}
export class ApiError extends Error {
  constructor(message, status, code) { super(message); this.name = 'ApiError'; this.status = status; this.code = code; }
}
async function request(path, options = {}) {
  const headers = new Headers(options.headers || {});
  if (bearer) headers.set('Authorization', `Bearer ${bearer}`);
  if (options.method && options.method !== 'GET') headers.set('X-AIGA-Request', '1');
  if (options.body) headers.set('Content-Type', 'application/json');
  let response;
  try { response = await fetch(endpoint(path), { ...options, headers, credentials: 'same-origin' }); }
  catch { throw new ApiError('无法连接工作台服务。请检查 aiga serve 是否仍在运行。', 0, 'network'); }
  if (!response.ok) {
    let body; try { body = await response.json(); } catch { body = {}; }
    const validation = Array.isArray(body.details) ? body.details.map(item => `${item.field}：${item.message}`).join('；') : '';
    const detail = typeof body.detail === 'string' ? body.detail : Array.isArray(body.detail) ? body.detail.map(x => `${(x.loc || []).filter(v => v !== 'body').join('.')}：${x.msg}`).join('；') : '';
    throw new ApiError(validation ? `${body.error || '输入参数有误'}：${validation}` : body.error || detail || `请求失败（HTTP ${response.status}）`, response.status, body.code || 'http');
  }
  return response;
}
export async function api(path, body, method = 'POST') {
  const response = await request(path, body === undefined ? {} : { method, body: JSON.stringify(body) });
  return response.status === 204 ? null : response.json();
}
export async function loadImage(path) {
  if (!path) return '';
  const safe = endpoint(path);
  if (!safe.startsWith('/api/objects/')) throw new Error('无效的图片地址');
  if (!bearer) return safe;
  if (!images.has(safe)) {
    const response = await request(safe);
    const url = URL.createObjectURL(await response.blob());
    images.set(safe, url);
  }
  return images.get(safe);
}
export async function download(path, filename) {
  const response = await request(path);
  const url = URL.createObjectURL(await response.blob());
  const anchor = document.createElement('a');
  anchor.href = url; anchor.download = filename; anchor.hidden = true;
  document.body.append(anchor); anchor.click(); anchor.remove();
  setTimeout(() => URL.revokeObjectURL(url), 20000);
}
export async function filePayload(file) {
  if (!file) throw new Error('请先选择图片。');
  if (!['image/png', 'image/jpeg', 'image/webp'].includes(file.type)) throw new Error('请选择 PNG、JPEG 或 WebP 图片。');
  if (file.size > 20 * 1024 * 1024) throw new Error('图片不能超过 20 MB。');
  const data = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error('图片读取失败。'));
    reader.readAsDataURL(file);
  });
  return { filename: file.name, data_base64: String(data).split(',')[1] };
}
