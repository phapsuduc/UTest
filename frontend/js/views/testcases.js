// Screen 3: ISTQB test cases of one contract.
import { api } from '../api.js';
import {
  h, replace, select, alert, busy, toast, confirmDialog, emptyState, contractHeader,
  formatValue, formatExpected, formatDate, TECHNIQUES, PRIORITIES,
} from '../ui.js';
import { can } from '../session.js';
import { contractMismatch } from './testcase-common.js';
import { testCaseChanges } from './changes.js';
import { openTestCaseForm } from './testcase-form.js';
import { openBvaDialog } from './bva.js';
import { excelTestCaseButtons } from '../excel.js';

export async function testCasesView(root, [contractId], ctx) {
  let [contract, testCases] = await Promise.all([api.getContract(contractId), api.listTestCases(contractId)]);
  let openDialog = null;
  ctx.setGuard(() => Boolean(openDialog?.isDirty()));
  const mayEdit = can('tester');

  const errors = h('div');
  const banners = h('div', { class: 'stack' });
  const table = h('div');
  const counter = h('span', { class: 'muted small' });

  const reload = async () => {
    testCases = await api.listTestCases(contractId);
    draw();
  };

  const editCase = (testCase) => {
    openDialog = openTestCaseForm({ host: root, contract, testCases, testCase, onSaved: reload, onAddAnother: editCase });
  };

  const duplicate = (tc) => {
    editCase({ ...tc, id: null, needs_review: false, code: '', title: `${tc.title} (bản sao)` });
  };

  const remove = (button, tc) => busy(button, errors, async () => {
    if (!await confirmDialog(`Xóa test case ${tc.code} — "${tc.title}"?\nKhông thể hoàn tác.`, { ok: 'Xóa', danger: true })) return;
    try {
      await api.deleteTestCase(tc.id, tc.revision);
    } catch (err) {
      // Stale or already gone: show the current table, then the error (busy() prints it).
      if (err.status === 409 || err.status === 404) await reload();
      throw err;
    }
    toast(`Đã xóa ${tc.code}`);
    await reload();
  });

  // "Reviewed" is about the version on screen: never write a cached copy over a newer one.
  const reviewed = (button, tc) => busy(button, errors, async () => {
    const stored = async () => (await api.listTestCases(contractId)).find((other) => other.id === tc.id);
    const refuse = async (current) => {
      await reload();
      replace(errors, alert('warn', `Chưa xác nhận ${tc.code}: test case đã thay đổi, hãy xem lại rồi bấm "Đã xem"`,
        current ? testCaseChanges(tc, current) : ['Test case đã bị xóa.']));
    };
    const current = await stored();
    if (!current || current.revision !== tc.revision || testCaseChanges(tc, current).length) return refuse(current);
    try {
      await api.updateTestCase(tc.id, { ...current, needs_review: false });
    } catch (err) {
      const latest = err.status === 409 ? await stored() : current;
      if (latest?.revision === current.revision) throw err;
      return refuse(latest);
    }
    toast(`Đã xác nhận ${tc.code}`);
    await reload();
  });

  // ------------------------------------------------------------ filters
  const search = h('input', { type: 'search', placeholder: 'Tìm mã, tiêu đề, yêu cầu…', 'aria-label': 'Tìm test case', oninput: () => drawTable() });
  const functionNames = [...new Set([...contract.functions.map((f) => f.name), ...testCases.map((t) => t.function)])];
  const functionFilter = select([['', 'Tất cả hàm'], ...functionNames.map((n) => [n, n])], '',
    { 'aria-label': 'Lọc theo hàm', onchange: () => drawTable() });
  const reviewOnly = h('input', { type: 'checkbox', onchange: () => drawTable() });

  function drawBanners() {
    const pending = testCases.filter((t) => t.needs_review).length;
    replace(banners,
      contract.status !== 'locked' ? alert('info', 'Contract chưa chốt', ['Bạn có thể soạn test case, nhưng chỉ chạy được sau khi contract được Tester và Dev duyệt.']) : null,
      mayEdit ? null : alert('info', 'Chỉ xem', ['Chỉ Tester được thêm, sửa, xóa và nhập test case.']),
      pending ? alert('warn', `${pending} test case cần xem lại`, [mayEdit
        ? 'Contract đã đổi phiên bản. Kiểm tra input / expected rồi bấm "Đã xem" hoặc sửa và lưu.'
        : 'Contract đã đổi phiên bản. Tester cần kiểm tra lại các test case này.']) : null);
  }

  function drawTable() {
    const needle = search.value.trim().toLowerCase();
    const shown = testCases
      .filter((t) => !functionFilter.value || t.function === functionFilter.value)
      .filter((t) => !reviewOnly.checked || t.needs_review)
      .filter((t) => !needle || [t.code, t.title, t.requirement_id].join(' ').toLowerCase().includes(needle))
      .sort((a, b) => a.code.localeCompare(b.code, undefined, { numeric: true }));
    counter.textContent = `${shown.length} / ${testCases.length} test case`;
    if (!testCases.length) {
      replace(table, emptyState(mayEdit
        ? 'Chưa có test case nào. Bấm "+ Thêm test case" hoặc dùng "Gợi ý giá trị biên".'
        : 'Chưa có test case nào.'));
    } else if (!shown.length) {
      replace(table, emptyState('Không có test case khớp bộ lọc.'));
    } else {
      replace(table, h('div', { class: 'table-wrap' }, h('table', null,
        h('thead', null, h('tr', null,
          ['Mã', 'Tiêu đề / yêu cầu', 'Lời gọi', 'Expected', 'Ưu tiên', ...(mayEdit ? [''] : [])].map((t) => h('th', null, t)))),
        h('tbody', null, shown.map(row)))));
    }
  }

  function row(tc) {
    const mismatch = contractMismatch(tc, contract);
    const call = `${tc.function}(${(tc.inputs || []).map(formatValue).join(', ')})`;
    const tolerance = tc.expected?.kind !== 'error' && tc.compare?.mode === 'float' ? `sai số tuyệt đối ${tc.compare.tolerance}` : null;
    const edited = tc.updated_by_name ? `Sửa lần cuối: ${tc.updated_by_name} · ${formatDate(tc.updated_at)}` : null;
    return h('tr', { class: tc.needs_review ? 'needs-review' : null, title: edited },
      h('td', null,
        h('div', { class: 'mono tc-code' }, tc.code),
        tc.needs_review ? h('span', { class: 'badge badge-warn' }, '⚠ Cần xem lại') : null,
        mismatch ? h('div', { class: 'input-note is-error', title: mismatch }, '✕ Không khớp contract') : null,
        // Non-blocking notes from the server, e.g. an input outside the contract range.
        tc.warnings?.length ? h('div', { class: 'input-note is-warn', title: tc.warnings.join('; ') }, '⚠ Ngoài khoảng contract') : null),
      h('td', null,
        h('div', null, tc.title),
        h('div', { class: 'muted small' },
          [tc.requirement_id || 'chưa gắn yêu cầu', TECHNIQUES[tc.technique] || tc.technique].join(' · '))),
      h('td', null, h('span', { class: 'value' }, call)),
      h('td', null, h('span', { class: 'value' }, formatExpected(tc.expected)),
        tolerance ? h('span', { class: 'muted small' }, tolerance) : null),
      h('td', { class: 'nowrap' }, PRIORITIES[tc.priority] || tc.priority),
      mayEdit ? h('td', null, h('div', { class: 'actions', style: 'justify-content:flex-end' },
        tc.needs_review ? h('button', { type: 'button', class: 'btn btn-sm', disabled: Boolean(mismatch), title: mismatch ? 'Sửa test case cho khớp contract trước' : null, onclick: (e) => reviewed(e.currentTarget, tc) }, 'Đã xem') : null,
        h('button', { type: 'button', class: 'btn btn-sm', onclick: () => editCase(tc) }, 'Sửa'),
        h('button', { type: 'button', class: 'btn btn-sm', onclick: () => duplicate(tc) }, 'Nhân bản'),
        h('button', { type: 'button', class: 'btn btn-sm btn-danger', onclick: (e) => remove(e.currentTarget, tc) }, 'Xóa'))) : null);
  }

  function draw() {
    drawBanners();
    drawTable();
  }

  const noFunctions = contract.functions.length === 0;
  replace(root,
    contractHeader(contract, 'testcases'),
    banners,
    errors,
    h('div', { class: 'toolbar' },
      search,
      functionFilter,
      h('label', { class: 'check' }, reviewOnly, 'Chỉ mục cần xem lại'),
      counter,
      h('span', { class: 'spacer' }),
      excelTestCaseButtons({ contract, host: root, slot: errors, onImported: reload }),
      mayEdit ? h('button', {
        type: 'button', class: 'btn', disabled: noFunctions,
        onclick: () => {
          openDialog = openBvaDialog({ host: root, contract, testCases, functionName: functionFilter.value, onSaved: reload });
        },
      }, 'Gợi ý giá trị biên') : null,
      mayEdit ? h('button', {
        type: 'button', class: 'btn btn-primary', disabled: noFunctions,
        onclick: () => editCase(functionFilter.value ? { function: functionFilter.value } : null),
      }, '+ Thêm test case') : null),
    table);
  draw();
}
