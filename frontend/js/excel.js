// Excel buttons: template / export / import on the test case screen, and the Excel report.
import { send } from './api.js';
import { can } from './session.js';
import { parseJson } from './json.js';
import { h, replace, alert, errorAlert, busy, toast, modal, download, emptyState } from './ui.js';

async function downloadXlsx(path) {
  const response = await send('GET', path);   // send handles 401 / 403
  const name = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') || '')?.[1];
  download(await response.blob(), name || 'utest.xlsx');
  toast(`Đã tải ${name || 'file Excel'}`);
  const cut = response.headers.get('X-UTest-Truncated');
  if (cut) toast(`⚠ ${cut} ô quá 32767 ký tự đã bị cắt trong file Excel (ô tô vàng)`, 'error');
}

// `preview`: on commit, the server answers 409 if a row to be written changed since then.
// `overwrite`: numbers of the conflict rows the user ticked; the others are never written.
async function sendImport(contractId, upload, mode, strict, preview, overwrite) {
  const form = new FormData();
  form.append('file', upload.blob, upload.name);
  if (preview) {
    form.append('base', JSON.stringify(Object.fromEntries(preview.rows.map((r) => [r.row, r.revision]))));
  }
  if (overwrite?.size) form.append('overwrite', JSON.stringify([...overwrite]));
  const query = new URLSearchParams({ mode, strict });
  const response = await send('POST', `/contracts/${encodeURIComponent(contractId)}/testcases/import?${query}`,
    { form });
  return parseJson(await response.text());
}

/** Button group for the test case screen. `slot` shows errors, `onImported` reloads the list. */
export function excelTestCaseButtons({ contract, host, slot, onImported }) {
  const noFunctions = contract.functions.length === 0;
  const base = `/contracts/${encodeURIComponent(contract.id)}`;
  const button = (label, title, onclick, disabled = false) =>
    h('button', { type: 'button', class: 'btn', title, disabled, onclick }, label);

  const picker = h('input', { type: 'file', accept: '.xlsx', hidden: true, 'aria-label': 'Chọn file Excel để nhập' });
  const importButton = button('Nhập từ Excel', 'Chọn file .xlsx, xem trước rồi mới ghi', () => picker.click(), noFunctions);

  picker.addEventListener('change', () => {
    const file = picker.files[0];
    if (!file) return;
    busy(importButton, slot, async () => {
      let upload;
      try {
        // Keep the bytes: what gets imported is exactly what was previewed,
        // and picking the same file again after editing it works.
        upload = { name: file.name, blob: new Blob([await file.arrayBuffer()]) };
      } catch {
        throw new Error('Không đọc được file. Hãy đóng file trong Excel rồi chọn lại.');
      } finally {
        picker.value = '';
      }
      const preview = await sendImport(contract.id, upload, 'preview', false);
      if (importButton.isConnected) openImportDialog({ host, contract, upload, preview, onImported });
    });
  });

  return h('div', { class: 'actions', role: 'group', 'aria-label': 'Excel' },
    button('Tải mẫu Excel', 'File mẫu trống để điền test case',
      (e) => busy(e.currentTarget, slot, () => downloadXlsx(`${base}/testcases-template.xlsx`)), noFunctions),
    button('Xuất Excel', 'Tải toàn bộ test case của contract này',
      (e) => busy(e.currentTarget, slot, () => downloadXlsx(`${base}/testcases.xlsx`))),
    can('tester') ? [importButton, picker] : null);
}

const ACTIONS = {
  create: ['Thêm mới', 'status status-PASS'],
  update: ['Cập nhật', 'status status-BLOCKED'],
  unchanged: ['Không đổi', 'status status-NOT_RUN'],
};

// A row that would overwrite newer or unverifiable data: what differs, and the tick.
function conflictNote(row, ticked, onchange) {
  const box = h('input', {
    type: 'checkbox', checked: ticked.has(row.row), 'aria-label': `Ghi đè dòng ${row.row} (${row.code})`,
    onchange: (e) => {
      if (e.target.checked) ticked.add(row.row);
      else ticked.delete(row.row);
      onchange();
    },
  });
  return h('div', { class: 'stack' },
    h('div', { class: 'message input-note is-warn' }, `⚠ ${row.conflict}`),
    row.changes.map((c) => h('div', { class: 'message small' },
      h('strong', null, `${c.field}: `),
      'web ', h('span', { class: 'mono' }, c.web || '(trống)'),
      ' → file ', h('span', { class: 'mono' }, c.file || '(trống)'))),
    h('label', { class: 'check' }, box,
      row.action === 'create' ? 'Vẫn tạo lại từ file' : 'Ghi đè bản trên web bằng bản trong file'));
}

function openImportDialog({ host, contract, upload, preview, onImported }) {
  let result = preview;
  const ticked = new Set(); // conflict rows to overwrite; emptied with every new preview
  const box = modal('Nhập test case từ Excel');
  const errors = h('div');
  const content = h('div', { class: 'stack' });
  const strict = h('input', { type: 'checkbox', onchange: () => refreshButton() });
  const onlyErrors = h('input', { type: 'checkbox', onchange: () => drawTable() });
  const table = h('div');
  const importButton = h('button', { type: 'button', class: 'btn btn-primary' });

  function refreshButton() {
    const writes = result.created + result.updated + ticked.size;
    const blocked = strict.checked && (result.invalid > 0 || result.conflicts > ticked.size);
    importButton.disabled = blocked || writes === 0;
    importButton.title = blocked ? 'Còn dòng lỗi hoặc xung đột chưa chọn: xử lý hoặc bỏ chọn "Chỉ nhập khi mọi dòng hợp lệ"' : '';
    importButton.textContent = writes ? `Nhập ${writes} test case` : 'Không có gì để nhập';
  }

  function drawTable() {
    const rows = result.rows.filter((r) => !onlyErrors.checked || !r.ok || r.conflict);
    if (!rows.length) {
      replace(table, emptyState(result.total ? 'Không có dòng lỗi.' : 'File không có dòng test case nào.'));
      return;
    }
    replace(table, h('div', { class: 'table-wrap' }, h('table', null,
      h('thead', null, h('tr', null, ['Dòng', 'Mã TC', 'Tiêu đề / hàm', 'Kết quả', 'Chi tiết'].map((t) => h('th', null, t)))),
      h('tbody', null, rows.map((r) => {
        let [label, style] = r.ok ? ACTIONS[r.action] : ['Lỗi', 'status status-FAIL'];
        if (r.conflict) [label, style] = ['Xung đột', 'status status-BLOCKED'];
        return h('tr', null,
          h('td', null, r.row),
          h('td', { class: 'mono' }, r.code || '—'),
          h('td', null, h('div', null, r.title), h('div', { class: 'muted small mono' }, r.function)),
          h('td', null, h('span', { class: style }, label)),
          h('td', null,
            r.errors.map((text) => h('div', { class: 'message input-note is-error' }, `✕ ${text}`)),
            r.conflict ? conflictNote(r, ticked, refreshButton) : null,
            r.warnings.map((text) => h('div', { class: 'message input-note is-warn' }, `⚠ ${text}`))));
      })))));
  }

  function draw() {
    const counts = [`${result.total} dòng`, `${result.created} thêm mới`, `${result.updated} cập nhật`,
      `${result.unchanged} không đổi`, `${result.conflicts} xung đột`, `${result.invalid} lỗi`].join(' · ');
    replace(content,
      alert(result.invalid || result.conflicts ? 'warn' : 'info', `Xem trước ${upload.name} — chưa ghi gì`, [counts]),
      result.conflicts ? h('p', { class: 'small' }, 'Dòng "Xung đột" không được ghi, trừ khi bạn đánh dấu vào dòng đó.') : null,
      result.updated ? h('p', { class: 'muted small' }, 'Dòng "Cập nhật" sẽ ghi đè test case đang có cùng mã.') : null,
      result.notes.length ? alert('info', 'Lưu ý', result.notes) : null,
      result.invalid || result.conflicts ? h('label', { class: 'check' }, onlyErrors, 'Chỉ hiện dòng lỗi và xung đột') : null,
      table);
    drawTable();
    refreshButton();
  }

  importButton.addEventListener('click', async () => {
    await busy(importButton, errors, async () => {
      let done;
      try {
        done = await sendImport(contract.id, upload, 'commit', strict.checked, result, ticked);
      } catch (err) {
        if (err.status !== 409) throw err;
        result = await sendImport(contract.id, upload, 'preview', false);
        ticked.clear();
        draw();
        replace(errors, errorAlert(err));
        return;
      }
      if (!done.committed) {
        // The contract or the stored cases changed since the preview.
        result = await sendImport(contract.id, upload, 'preview', false);
        ticked.clear();
        draw();
        replace(errors, alert('error', 'Chưa nhập được dòng nào', ['Xem lại danh sách lỗi và xung đột bên trên.']));
        return;
      }
      box.close();
      toast(`Đã nhập: ${done.created} thêm mới, ${done.updated} cập nhật`
        + (done.invalid ? `, bỏ qua ${done.invalid} dòng lỗi` : '')
        + (done.conflicts ? `, giữ nguyên ${done.conflicts} dòng xung đột` : ''));
      await onImported();
    });
    if (box.dialog.isConnected) refreshButton(); // busy() re-enables and restores the old label
  });

  box.body.append(content);
  box.footer.append(
    h('div', { style: 'flex-basis:100%' }, errors),
    h('label', { class: 'check', style: 'margin-right:auto' }, strict, 'Chỉ nhập khi mọi dòng hợp lệ'),
    h('button', { type: 'button', class: 'btn', onclick: box.close }, 'Hủy'),
    importButton);
  draw();
  host.append(box.dialog);
  box.dialog.showModal();
}

/** "Xuất báo cáo Excel" for the submission `getId()` returns. Errors show as a toast. */
export function excelReportButton(getId, { disabled = false, small = false } = {}) {
  return h('button', {
    type: 'button', class: small ? 'btn btn-sm' : 'btn btn-primary', disabled,
    onclick: (e) => {
      const id = getId();
      if (id === null || id === undefined) return;
      busy(e.currentTarget, null, () => downloadXlsx(`/submissions/${encodeURIComponent(id)}/report.xlsx`));
    },
  }, 'Xuất báo cáo Excel');
}
