// Thin wrapper around the API described in docs/CONTRACTS.md.
import { parseJson, toJson } from './json.js';

const BASE = '/api';

// Set by app.js: what to do when the server says 401 (no session) or 403 (no permission).
export const hooks = { onUnauthorized: null, onForbidden: null };

export class ApiError extends Error {
  constructor(status, detail) {
    super(describe(status, detail));
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.lines = detailLines(detail);
    this.title = titleFor(status);
  }
}

function titleFor(status) {
  if (status === 0) return 'Không kết nối được tới máy chủ';
  if (status === 401) return 'Chưa đăng nhập (401)';
  if (status === 403) return 'Không có quyền (403)';
  if (status === 404) return 'Không tìm thấy (404)';
  if (status === 429) return 'Thử quá nhiều lần (429)';
  if (status === 409) return 'Không thực hiện được do trạng thái hiện tại (409)';
  if (status === 422) return 'Dữ liệu không hợp lệ (422)';
  if (status >= 500) return `Lỗi máy chủ (${status})`;
  return `Yêu cầu thất bại (${status})`;
}

// FastAPI returns `detail` as a string, a list of {loc, msg} or any object.
function detailLines(detail) {
  if (detail === null || detail === undefined || detail === '') return [];
  if (typeof detail === 'string') return [detail];
  if (Array.isArray(detail)) {
    return detail.map((item) => {
      if (typeof item === 'string') return item;
      if (item && item.msg) {
        const where = (item.loc || []).filter((p) => p !== 'body').join(' → ');
        return where ? `${where}: ${item.msg}` : item.msg;
      }
      return toJson(item);
    });
  }
  return [detail.message || toJson(detail)];
}

function describe(status, detail) {
  return [titleFor(status), ...detailLines(detail)].join(' — ');
}

/** `quiet`: the caller deals with 401 itself (sign-in and the first "who am I"). */
export async function send(method, path, { json, form, quiet = false } = {}) {
  const init = { method, headers: {}, cache: 'no-store' };
  if (json !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = toJson(json);
  } else if (form) {
    init.body = form;
  }
  let response;
  try {
    response = await fetch(BASE + path, init);
  } catch (err) {
    throw new ApiError(0, err.message);
  }
  if (!response.ok) {
    const text = await response.text().catch(() => '');
    let detail = text;
    try {
      const body = parseJson(text);
      detail = body?.detail ?? body;
    } catch { /* not JSON: keep the raw text */ }
    if (response.status === 401 && !quiet) hooks.onUnauthorized?.();
    if (response.status === 403 && !quiet) hooks.onForbidden?.();
    throw new ApiError(response.status, detail || response.statusText);
  }
  return response;
}

async function request(method, path, options) {
  const response = await send(method, path, options);
  if (response.status === 204) return null;
  const text = await response.text();
  if (!text) return null;
  try {
    return parseJson(text);
  } catch {
    throw new ApiError(response.status, 'Máy chủ trả về dữ liệu không phải JSON. API đã chạy chưa?');
  }
}

function filenameFrom(disposition) {
  if (!disposition) return null;
  const extended = /filename\*\s*=\s*[^']*'[^']*'([^;]+)/i.exec(disposition);
  if (extended) {
    try { return decodeURIComponent(extended[1].trim()); } catch { /* fall through */ }
  }
  const plain = /filename\s*=\s*"?([^";]+)"?/i.exec(disposition);
  return plain ? plain[1].trim() : null;
}

const id = (value) => encodeURIComponent(value);

export const api = {
  authStatus: () => request('GET', '/auth/status'),
  login: (username, password) => request('POST', '/auth/login', { json: { username, password }, quiet: true }),
  logout: () => request('POST', '/auth/logout', { quiet: true }),   // an expired session is fine here
  me: (options) => request('GET', '/auth/me', options),
  changePassword: (current, next) =>
    request('POST', '/auth/password', { json: { current_password: current, new_password: next } }),
  listUsers: () => request('GET', '/users'),
  createUser: (user) => request('POST', '/users', { json: user }),
  updateUser: (uid, changes) => request('PUT', `/users/${id(uid)}`, { json: changes }),

  listContracts: () => request('GET', '/contracts'),
  getContract: (cid) => request('GET', `/contracts/${id(cid)}`),
  createContract: (contract) => request('POST', '/contracts', { json: contract }),
  updateContract: (cid, contract) => request('PUT', `/contracts/${id(cid)}`, { json: contract }),
  // `revision` is what the approver saw; the server answers 409 if it is out of date.
  approveContract: (cid, role, revision) =>
    request('POST', `/contracts/${id(cid)}/approve`, { json: { role, revision } }),
  newVersion: (cid) => request('POST', `/contracts/${id(cid)}/new-version`),
  deleteContract: (cid, revision, testCases) =>
    request('DELETE', `/contracts/${id(cid)}?revision=${Number(revision)}&test_cases=${Number(testCases)}`),

  async skeleton(cid, language) {
    const query = new URLSearchParams({ language });
    const response = await send('GET', `/contracts/${id(cid)}/skeleton?${query}`);
    return {
      blob: await response.blob(),
      filename: filenameFrom(response.headers.get('Content-Disposition')),
    };
  },

  bva(cid, functionName, param) {
    const query = new URLSearchParams({ function: functionName, param });
    return request('GET', `/contracts/${id(cid)}/bva?${query}`);
  },

  listTestCases: (cid) => request('GET', `/contracts/${id(cid)}/testcases`),
  createTestCase: (cid, testCase) => request('POST', `/contracts/${id(cid)}/testcases`, { json: testCase }),
  updateTestCase: (tid, testCase) => request('PUT', `/testcases/${id(tid)}`, { json: testCase }),
  deleteTestCase: (tid, revision) => request('DELETE', `/testcases/${id(tid)}?revision=${Number(revision)}`),

  submit(cid, file, language, coverage = false, extraFiles = []) {
    const form = new FormData();
    form.append('file', file, file.name);
    // a file from a chosen folder keeps its path below that folder
    for (const extra of extraFiles) {
      form.append('extra_files', extra, extra.webkitRelativePath?.split('/').slice(1).join('/') || extra.name);
    }
    form.append('language', language);
    form.append('coverage', coverage ? 'true' : 'false');
    return request('POST', `/contracts/${id(cid)}/submissions`, { form });
  },
  listSubmissions: (cid) => request('GET', `/contracts/${id(cid)}/submissions`),
  getSubmission: (sid) => request('GET', `/submissions/${id(sid)}`),
  getCoverage: (sid) => request('GET', `/submissions/${id(sid)}/coverage`),

  traceability: (cid) => request('GET', `/contracts/${id(cid)}/traceability`),

  seedDemo: () => request('POST', '/demo/seed'),
};
