// Small DOM helpers and shared widgets. All text goes through text nodes (never innerHTML),
// so output produced by uploaded code cannot inject markup.
import { toJson } from './json.js';

export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  let deferredValue;
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') el.className = value;
    else if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else if (key === 'value') deferredValue = value;
    else if (key === 'checked') el.checked = true;
    else el.setAttribute(key, value === true ? '' : value);
  }
  append(el, children);
  if (deferredValue !== undefined) el.value = deferredValue; // after <option>s exist
  return el;
}

export function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : String(child));
  }
  return el;
}

export function replace(el, ...children) {
  el.replaceChildren();
  return append(el, children);
}

export function select(options, value, props = {}) {
  return h('select', { ...props, value },
    options.map(([v, label]) => h('option', { value: v }, label)));
}

export function field(label, control, { hint, wide } = {}) {
  return h('label', { class: wide ? 'field wide' : 'field' },
    h('span', { class: 'field-label' }, label),
    control,
    hint ? h('span', { class: 'hint' }, hint) : null);
}

export function alert(kind, title, lines = []) {
  return h('div', { class: `alert alert-${kind}`, role: kind === 'error' ? 'alert' : 'status' },
    h('strong', null, title),
    lines.length === 1 ? h('div', null, lines[0]) : null,
    lines.length > 1 ? h('ul', null, lines.map((line) => h('li', null, line))) : null);
}

export function errorAlert(err) {
  if (err?.name === 'ApiError') return alert('error', err.title, err.lines);
  console.error(err);
  return alert('error', 'Có lỗi xảy ra', [String(err?.message || err)]);
}

/** Show an error inside `slot` and scroll it into view. */
export function showError(slot, err) {
  replace(slot, errorAlert(err));
  slot.scrollIntoView({ block: 'nearest' });
}

export function toast(message, kind = 'ok') {
  const el = h('div', { class: `toast toast-${kind}` }, message);
  document.getElementById('toasts').append(el);
  setTimeout(() => el.remove(), kind === 'error' ? 8000 : 4000);
}

/** Run an async action while the button is disabled; errors go to `slot`. */
export async function busy(button, slot, action) {
  const label = button.textContent;
  button.disabled = true;
  button.classList.add('is-busy');
  if (slot) replace(slot);
  try {
    await action();
  } catch (err) {
    if (slot?.isConnected) showError(slot, err);
    else toast(err.message, 'error');
  } finally {
    button.disabled = false;
    button.classList.remove('is-busy');
    button.textContent = label;
  }
}

/** Modal dialog. `onRequestClose` is called for Escape / the close button. */
export function modal(title, onRequestClose) {
  const body = h('div', { class: 'modal-body' });
  const footer = h('div', { class: 'modal-footer' });
  const dialog = h('dialog', { class: 'modal' },
    h('div', { class: 'modal-header' },
      h('h2', null, title),
      h('button', { type: 'button', class: 'btn btn-ghost', 'aria-label': 'Đóng', onclick: () => requestClose() }, '✕')),
    body, footer);
  const close = () => { if (dialog.open) dialog.close(); dialog.remove(); };
  const requestClose = onRequestClose || close;
  // Handling keydown (not `cancel`) stops a repeated Escape from discarding typed data.
  dialog.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); requestClose(); }
  });
  dialog.addEventListener('cancel', (e) => { e.preventDefault(); requestClose(); });
  return { dialog, body, footer, close };
}

export function confirmDialog(message, { ok = 'Đồng ý', danger = false, details = [] } = {}) {
  return new Promise((resolve) => {
    const done = (result) => { box.close(); resolve(result); };
    const box = modal('Xác nhận', () => done(false));
    box.dialog.classList.add('modal-small');
    box.body.append(h('p', { class: 'pre-line' }, message));
    if (details.length) box.body.append(h('ul', { class: 'changes' }, details.map((line) => h('li', null, line))));
    const okButton = h('button', { type: 'button', class: `btn ${danger ? 'btn-danger' : 'btn-primary'}`, onclick: () => done(true) }, ok);
    const cancelButton = h('button', { type: 'button', class: 'btn', onclick: () => done(false) }, 'Hủy');
    box.footer.append(cancelButton, okButton);
    document.body.append(box.dialog);
    box.dialog.showModal();
    // Enter must never destroy something by default.
    (danger ? cancelButton : okButton).focus();
  });
}

// ------------------------------------------------------------------ formatting

export const statusBadge = (status) =>
  h('span', { class: `status status-${status}` }, status);

export const contractBadge = (contract) =>
  h('span', { class: `badge badge-${contract.status}` },
    contract.status === 'locked' ? '🔒 Đã chốt (locked)' : '✎ Bản nháp (draft)');

export const summaryChips = (summary = {}) =>
  h('span', { class: 'chips' }, ['PASS', 'FAIL', 'BLOCKED', 'NOT_RUN']
    .filter((s) => summary[s])
    .map((s) => h('span', { class: `status status-${s}` }, `${s} ${summary[s]}`)));

export const formatValue = (value) => toJson(value);

export const formatExpected = (expected) =>
  expected?.kind === 'error' ? 'phải báo lỗi' : formatValue(expected?.value ?? null);

export function formatDate(text) {
  const date = new Date(text);
  return Number.isNaN(date.getTime()) ? String(text ?? '') : date.toLocaleString('vi-VN');
}

export function download(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = h('a', { href: url, download: filename });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export const emptyState = (text, ...actions) =>
  h('div', { class: 'empty' }, h('p', null, text), actions);

// ---------------------------------------------------------------- shared labels

export const LANGUAGES = { python: 'Python', c: 'C', cpp: 'C++' };
export const EXTENSIONS = { python: '.py', c: '.c', cpp: '.cpp' };

export const TECHNIQUES = {
  equivalence_partitioning: 'Phân vùng tương đương (EP)',
  boundary_value_analysis: 'Phân tích giá trị biên (BVA)',
  decision_table: 'Bảng quyết định (DT)',
  state_transition: 'Chuyển trạng thái (ST)',
  error_guessing: 'Đoán lỗi (EG)',
  other: 'Khác',
};

export const PRIORITIES = { high: 'Cao', medium: 'Trung bình', low: 'Thấp' };

/** Title row + tabs shown on every page that belongs to one contract. */
export function contractHeader(contract, active) {
  const base = `#/contracts/${contract.id}`;
  const tabs = [
    ['contract', 'Contract', base],
    ['testcases', 'Test case', `${base}/testcases`],
    ['submit', 'Nộp code', `${base}/submit`],
    ['report', 'Báo cáo', `${base}/report`],
  ];
  return h('div', { class: 'page-head' },
    h('div', { class: 'crumbs' }, h('a', { href: '#/contracts' }, '← Danh sách contract')),
    h('div', { class: 'title-row' },
      h('h1', null, contract.module),
      h('span', { class: 'badge' }, `v${contract.version}`),
      contractBadge(contract)),
    h('nav', { class: 'tabs' }, tabs.map(([key, label, href]) =>
      h('a', { href, class: key === active ? 'active' : null, 'aria-current': key === active ? 'page' : null }, label))));
}
