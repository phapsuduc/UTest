// Screen 2: contract editor (draft) / viewer (locked).
import { api } from '../api.js';
import {
  h, replace, field, alert, busy, toast, confirmDialog, download,
  contractHeader, formatDate, LANGUAGES, EXTENSIONS,
} from '../ui.js';
import {
  typeSelect, cNote, rangeLimits, boundText, boundValue, boundWarning, isNumericType, isIntType,
} from '../types.js';
import { contractChanges } from './changes.js';
import { ROLES, can, currentUser } from '../session.js';

const IDENTIFIER = /^[A-Za-z_][A-Za-z0-9_]*$/;
// One-shot notice shown after the page reloads because an approval was refused.
let notice = null;

// Form values for a function / parameter the user has just added.
const blankParam = () => ({ name: '', type: 'int32', min: '', max: '', description: '', direction: 'in', c_type: '' });
const blankFunction = () => ({ name: '', description: '', params: [blankParam()], returns: { type: 'int32', description: '', c_type: '' } });
const emptyContract = () => ({
  id: null, module: '', version: 1, status: 'draft', languages: Object.keys(LANGUAGES),
  functions: [blankFunction()], stubs: '', approved_by_tester: false, approved_by_dev: false,
});

// Editable copy of the agreed content; min/max stay as typed text until saving.
function toForm(contract) {
  return {
    module: contract.module,
    languages: Object.keys(LANGUAGES).filter((l) => contract.languages.includes(l)),
    functions: contract.functions.map((f) => ({
      name: f.name,
      description: f.description || '',
      params: (f.params || []).map((p) => ({
        name: p.name, type: p.type, min: boundText(p.type, p.min), max: boundText(p.type, p.max),
        description: p.description || '', direction: p.direction || 'in', c_type: p.c_type || '',
      })),
      returns: { type: f.returns.type, description: f.returns.description || '', c_type: f.returns.c_type || '' },
    })),
    stubs: contract.stubs || '',
  };
}

function toPayload(form, contract) {
  return {
    id: contract.id,
    revision: contract.revision,
    version: contract.version,
    status: 'draft',
    module: form.module.trim(),
    languages: form.languages,
    stubs: form.stubs,
    functions: form.functions.map((f) => ({
      ...f,
      name: f.name.trim(),
      params: f.params.map((p) => ({ ...p, name: p.name.trim(), c_type: p.c_type.trim(), min: boundValue(p.min), max: boundValue(p.max) })),
      returns: { ...f.returns, c_type: f.returns.c_type.trim() },
    })),
    // The content changed, so earlier approvals no longer apply.
    approved_by_tester: false,
    approved_by_dev: false,
  };
}

function validate(form) {
  const errors = [];
  const name = (value, what) => {
    if (!value.trim()) errors.push(`${what}: chưa nhập tên`);
    else if (!IDENTIFIER.test(value.trim())) errors.push(`${what} "${value}": chỉ dùng chữ không dấu, số, "_" và không bắt đầu bằng số`);
    else if (value.trim().length > 64) errors.push(`${what} "${value.slice(0, 20)}...": tối đa 64 ký tự`);  // same as the API
  };
  name(form.module, 'Module');
  if (!form.languages.length) errors.push('Chọn ít nhất một ngôn ngữ');
  if (!form.functions.length) errors.push('Cần ít nhất một hàm');
  const functions = new Set();
  form.functions.forEach((f, i) => {
    const label = f.name.trim() || `Hàm #${i + 1}`;
    name(f.name, `Hàm #${i + 1}`);
    if (functions.has(f.name.trim()) && f.name.trim()) errors.push(`Trùng tên hàm "${label}"`);
    functions.add(f.name.trim());
    const params = new Set();
    f.params.forEach((p, j) => {
      const what = `${label}, tham số #${j + 1}`;
      name(p.name, what);
      if (params.has(p.name.trim()) && p.name.trim()) errors.push(`${label}: trùng tên tham số "${p.name}"`);
      params.add(p.name.trim());
      // C receives an array as two parameters, so "<name>_len" is taken.
      if (form.languages.includes('c') && p.type.endsWith('[]')
        && f.params.some((other) => other.name.trim() === `${p.name.trim()}_len`)) {
        errors.push(`${label}: C tự thêm tham số "${p.name.trim()}_len" cho mảng "${p.name.trim()}", hãy đổi tên tham số trùng`);
      }
      const [min, max] = [p.min, p.max].map(boundValue);
      const invalid = (v) => typeof v === 'number' && !Number.isFinite(v);
      if (invalid(min) || invalid(max)) errors.push(`${what}: min/max phải là số (dùng dấu chấm thập phân)`);
      else if (min !== null && max !== null && min > max) errors.push(`${what}: min lớn hơn max`);
      for (const [key, text] of [['min', p.min], ['max', p.max]]) {
        const outside = isNumericType(p.type) && boundWarning(p.type, text);
        if (outside) errors.push(`${what}, ${key}: ${outside}`);
      }
      if (isIntType(p.type)
        && [min, max].some((v) => typeof v === 'number' && Number.isFinite(v) && !Number.isInteger(v))) {
        errors.push(`${what}: min/max của kiểu ${p.type} phải là số nguyên`);
      }
    });
  });
  return errors;
}

export async function contractEditorView(root, [idParam], ctx) {
  const isNew = idParam === 'new';
  const contract = isNew ? emptyContract() : await api.getContract(idParam);
  const locked = contract.status === 'locked';
  const mayEdit = can('tester', 'dev');
  // Two separate reasons for a read-only form: the contract is locked, or the user may not edit.
  const readOnly = locked || !mayEdit;
  if (isNew && !mayEdit) {
    replace(root, h('div', { class: 'crumbs' }, h('a', { href: '#/contracts' }, '← Danh sách contract')),
      alert('error', 'Không có quyền', ['Chỉ Tester hoặc Dev được tạo contract.']));
    return;
  }
  const form = toForm(contract);
  const saved = JSON.stringify(form);
  const isDirty = () => !readOnly && JSON.stringify(form) !== saved;
  ctx.setGuard(isDirty);

  const errors = h('div');
  const actionBar = h('div', { class: 'stack' });
  const functionList = h('div', { class: 'stack' });

  // ------------------------------------------------------------ actions

  // While the validation box is open it follows the edits and disappears once all is fixed.
  let showingProblems = false;
  function showProblems() {
    const problems = validate(form);
    showingProblems = problems.length > 0;
    replace(errors, showingProblems ? alert('error', 'Chưa lưu được, cần sửa:', problems) : null);
    return showingProblems;
  }

  const save = (button) => busy(button, errors, async () => {
    showingProblems = false;
    if (showProblems()) {
      errors.scrollIntoView({ block: 'nearest' });
      return;
    }
    if (isNew) {
      const created = await api.createContract(toPayload(form, contract));
      toast('Đã tạo contract');
      ctx.go(`#/contracts/${created.id}`);
      return;
    }
    if (!await overwrite()) return;
    toast('Đã lưu contract');
    ctx.go(`#/contracts/${contract.id}`);
  });

  /** PUT on top of a revision the user knows about; asks again whenever it moved. */
  async function overwrite() {
    let seen = contract;
    for (;;) {
      const current = await api.getContract(contract.id);
      const changes = contractChanges(seen, current);
      if (current.status === 'locked') {
        replace(errors, alert('error', 'Không lưu được: contract đã được chốt trong lúc bạn sửa',
          [...changes, 'Tải lại trang để xem bản đã chốt, rồi tạo phiên bản mới nếu cần thay đổi.']));
        return false;
      }
      if (changes.length || current.revision !== seen.revision) {
        const approvals = [['Tester', current.approved_by_tester], ['Dev', current.approved_by_dev]]
          .filter(([, done]) => done).map(([who]) => who);
        const agreed = await confirmDialog(
          `${(current.updated_at !== seen.updated_at && current.updated_by_name) || 'Người khác'} đã thay đổi contract này sau khi bạn mở trang.\n`
          + 'Lưu sẽ ghi đè nội dung của họ bằng nội dung trên màn hình của bạn.'
          + (approvals.length ? `\nLượt duyệt của ${approvals.join(' và ')} sẽ bị xóa.` : ''),
          { ok: 'Ghi đè', danger: true, details: changes });
        if (!agreed) return false;
        seen = current;
      }
      try {
        await api.updateContract(contract.id, { ...toPayload(form, contract), revision: current.revision });
        return true;
      } catch (err) {
        // Stale again (changed in between): go round and show the new differences.
        if (err.status !== 409 || (await api.getContract(contract.id)).revision === current.revision) throw err;
      }
    }
  }

  /** True (and reloads with the list of changes) when the page no longer shows the stored contract. */
  function refuseIfStale(current) {
    const changes = contractChanges(contract, current);
    if (!changes.length && current.revision === contract.revision) return false;
    notice = {
      id: contract.id,
      lines: changes.length ? changes : ['Contract đã được lưu lại (không thấy khác biệt về nội dung).'],
    };
    ctx.reload();
    return true;
  }

  const approve = (button, role) => busy(button, errors, async () => {
    if (refuseIfStale(await api.getContract(contract.id))) return;
    const other = role === 'tester' ? contract.approved_by_dev : contract.approved_by_tester;
    const confirmed = await confirmDialog(
      `Xác nhận ${ROLES[role]} duyệt contract "${contract.module}" v${contract.version}?`
      + (other ? '\nĐây là lượt duyệt thứ hai: contract sẽ bị khóa và không sửa được nữa.' : ''),
      { ok: `${ROLES[role]} duyệt` });
    if (!confirmed) return;
    let updated;
    try {
      // The revision on screen, not a fresh one: this is what the approver read.
      updated = await api.approveContract(contract.id, role, contract.revision);
    } catch (err) {
      if (err.status === 409 && refuseIfStale(await api.getContract(contract.id))) return;
      throw err;
    }
    toast(updated.status === 'locked' ? 'Đã chốt contract' : `${ROLES[role]} đã duyệt`);
    ctx.reload();
  });

  const newVersion = (button) => busy(button, errors, async () => {
    // The server numbers it after the newest version of the module, not after this one.
    const fresh = await api.getContract(contract.id);
    const latest = (fresh.next_version ?? contract.version + 1) - 1;
    const confirmed = await confirmDialog(
      `Tạo phiên bản mới (v${latest + 1}) dạng nháp?\n`
      + (latest > contract.version
        ? `Đã có phiên bản mới hơn (v${latest}). Bản mới vẫn sao chép từ v${contract.version} bạn đang xem.\n` : '')
      + 'Test case được sao chép sang và đánh dấu "cần xem lại".',
      { ok: 'Tạo phiên bản mới' });
    if (!confirmed) return;
    const created = await api.newVersion(contract.id);
    toast(`Đã tạo phiên bản v${created.version}`);
    ctx.go(`#/contracts/${created.id}`);
  });

  const downloadSkeleton = (button, language) => busy(button, errors, async () => {
    const { blob, filename } = await api.skeleton(contract.id, language);
    download(blob, filename || `${contract.module}${EXTENSIONS[language]}`);
  });

  // Drafts only; the server allows administrators and testers.
  const deleteDraft = (button) => busy(button, errors, async () => {
    const cases = (await api.listTestCases(contract.id)).length;
    const confirmed = await confirmDialog(
      `Xóa hẳn bản nháp "${contract.module}" v${contract.version}`
      + `${cases ? ` cùng ${cases} test case của nó` : ''}?\nKhông thể hoàn tác.`,
      { ok: 'Xóa bản nháp', danger: true });
    if (!confirmed) return;
    try {
      await api.deleteContract(contract.id, contract.revision, cases);
    } catch (err) {
      // Stale: reload with the differences; already deleted: back to the list.
      if (err.status === 404) { ctx.go('#/contracts'); throw err; }
      if (err.status === 409 && refuseIfStale(await api.getContract(contract.id))) return;
      throw err;
    }
    toast(`Đã xóa bản nháp ${contract.module} v${contract.version}`);
    ctx.go('#/contracts');
  });
  const deleteButton = () => (!isNew && can('admin', 'tester')
    ? h('button', { type: 'button', class: 'btn btn-danger', style: 'margin-left:auto', onclick: (e) => deleteDraft(e.currentTarget) }, 'Xóa bản nháp')
    : null);

  function drawActions() {
    const dirty = isDirty();
    if (locked) {
      replace(actionBar, alert('ok', 'Contract đã chốt — chỉ đọc',
        [mayEdit ? 'Muốn thay đổi, hãy tạo phiên bản mới.' : 'Tester hoặc Dev có thể tạo phiên bản mới nếu cần thay đổi.']),
        mayEdit ? h('div', { class: 'actions' },
          h('button', { type: 'button', class: 'btn btn-primary', onclick: (e) => newVersion(e.currentTarget) }, 'Tạo phiên bản mới')) : null);
      return;
    }
    if (!mayEdit) {
      replace(actionBar, alert('info', 'Chỉ xem', ['Tài khoản của bạn không có vai Tester hoặc Dev nên không sửa và không duyệt được contract.']),
        h('div', { class: 'actions' }, deleteButton()));
      return;
    }
    // Only the sides the user holds. The two approvals must come from two different people.
    const approveButton = (role) => {
      if (!can(role)) return null;
      const done = role === 'tester' ? contract.approved_by_tester : contract.approved_by_dev;
      const other = role === 'tester' ? 'dev' : 'tester';
      const samePerson = !done && contract[`${other}_approver_id`] === currentUser().id;
      let why = null;
      if (samePerson) why = `Bạn đã duyệt phía ${ROLES[other]}. Phía ${ROLES[role]} phải do người khác duyệt.`;
      else if (isNew || dirty) why = 'Lưu contract trước khi duyệt';
      return h('button', {
        type: 'button', class: 'btn', disabled: isNew || dirty || done || samePerson,
        title: why,
        onclick: (e) => approve(e.currentTarget, role),
      }, done ? `✓ ${ROLES[role]} đã duyệt` : `${ROLES[role]} duyệt`);
    };
    const hasApproval = contract.approved_by_tester || contract.approved_by_dev;
    replace(actionBar,
      h('div', { class: 'actions' },
        h('button', { type: 'button', class: 'btn btn-primary', disabled: !isNew && !dirty, onclick: (e) => save(e.currentTarget) },
          isNew ? 'Tạo contract' : 'Lưu thay đổi'),
        approveButton('tester'),
        approveButton('dev'),
        h('span', { class: 'muted small' }, dirty ? 'Có thay đổi chưa lưu.' : 'Contract bị khóa khi Tester và Dev (hai người khác nhau) đều duyệt.'),
        deleteButton()),
      !isNew && ['tester', 'dev'].some((role) => can(role) && !contract[`approved_by_${role}`]
        && contract[`${role === 'tester' ? 'dev' : 'tester'}_approver_id`] === currentUser().id)
        ? h('p', { class: 'muted small' }, 'Bạn đã duyệt một phía, nên phía còn lại cần một người khác.') : null,
      dirty && hasApproval ? alert('warn', 'Lưu thay đổi sẽ xóa các lượt duyệt hiện có.') : null);
  }

  // ------------------------------------------------------------ form

  let wasDirty = false;
  const changed = () => {
    if (showingProblems) showProblems();
    // Redraw the buttons only when the dirty state flips, so a click is never swallowed.
    if (isDirty() !== wasDirty) { wasDirty = isDirty(); drawActions(); }
  };
  const textInput = (target, key, props = {}) => h('input', {
    type: 'text', spellcheck: 'false', autocomplete: 'off', disabled: readOnly, value: target[key], ...props,
    oninput: (e) => { target[key] = e.target.value; changed(); },
  });
  const removeButton = (label, onclick) => readOnly ? null
    : h('button', { type: 'button', class: 'btn btn-sm btn-danger', onclick }, label);

  function paramRow(fn, param, index) {
    const label = (what) => `${what} của tham số ${index + 1}`;
    // Updated in place so that changing the type with the keyboard keeps the focus.
    const bound = (key, what) => {
      const input = textInput(param, key, { class: 'mono', inputmode: 'decimal', 'aria-label': label(what) });
      const note = h('div', { class: 'input-note is-warn' });
      const refresh = () => {
        const numeric = isNumericType(param.type);
        input.disabled = readOnly || !numeric;
        input.value = param[key];
        input.placeholder = numeric ? rangeLimits(param.type)[key] : '—';
        input.title = numeric ? `Giới hạn của kiểu: ${rangeLimits(param.type)[key]}` : '';
        note.textContent = (numeric && boundWarning(param.type, param[key])) || '';
      };
      input.addEventListener('input', refresh);
      return { cell: h('td', null, input, note), refresh };
    };
    const min = bound('min', 'Min');
    const max = bound('max', 'Max');
    const cHint = h('div', { class: 'hint mono' });
    const refreshRow = () => {
      min.refresh();
      max.refresh();
      cHint.textContent = (form.languages.includes('c') && cNote(param.type, param.name)) || '';
    };
    const name = textInput(param, 'name', { class: 'mono', 'aria-label': label('Tên') });
    name.addEventListener('input', refreshRow);
    const type = typeSelect(param.type, {
      disabled: readOnly, 'aria-label': label('Kiểu'),
      onchange: (e) => {
        param.type = e.target.value;
        if (!isNumericType(param.type)) { param.min = ''; param.max = ''; }
        refreshRow();
        changed();
      },
    });
    refreshRow();
    // C/C++ only: a value the function writes through a pointer, and the code's own type name
    const cOnly = form.languages.some((l) => l !== 'python') ? h('div', { class: 'c-extra' },
      h('select', {
        disabled: readOnly, 'aria-label': label('Chiều'),
        title: 'out: hàm ghi kết quả qua con trỏ (ví dụ int16_t* trai). Test case không nhập giá trị này mà ghi nó trong expected.',
        onchange: (e) => { param.direction = e.target.value; changed(); },
      }, [['in', 'vào'], ['out', 'out (con trỏ)']].map(([v, t]) => h('option', { value: v, selected: param.direction === v }, t))),
      textInput(param, 'c_type', { class: 'mono', placeholder: 'kiểu C (enum)', 'aria-label': label('Kiểu C riêng'),
        title: 'Tên kiểu trong code nếu khác kiểu số nguyên chuẩn, ví dụ enum lenh_t. Test case vẫn nhập số.' })) : null;
    return h('tr', null,
      h('td', { class: 'muted' }, index + 1),
      h('td', null, name),
      h('td', null, type, cHint, cOnly),
      min.cell,
      max.cell,
      h('td', null, textInput(param, 'description', { 'aria-label': label('Mô tả') })),
      readOnly ? null : h('td', null, removeButton('Xóa', () => { fn.params.splice(index, 1); drawFunctions(); changed(); })));
  }

  function functionCard(fn, index) {
    const widths = ['3%', '13%', '28%', '17%', '17%', null];
    const returnHint = h('span', { class: 'hint mono' });
    const refreshReturn = () => {
      returnHint.textContent = (form.languages.includes('c') && cNote(fn.returns.type, '', true)) || '';
    };
    refreshReturn();
    return h('section', { class: 'card' },
      h('div', { class: 'card-head' },
        h('h2', null, `Hàm #${index + 1}`),
        h('div', { class: 'actions' }, removeButton('Xóa hàm', async () => {
          if (fn.name && !await confirmDialog(`Xóa hàm "${fn.name}" khỏi contract?`, { ok: 'Xóa hàm', danger: true })) return;
          form.functions.splice(form.functions.indexOf(fn), 1);
          drawFunctions();
          changed();
        }))),
      h('div', { class: 'grid' },
        field('Tên hàm', textInput(fn, 'name', { class: 'mono', placeholder: 'vi_du: tinh_tong' })),
        field('Mô tả hàm', textInput(fn, 'description'))),
      fn.params.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'params-table' },
        h('thead', null, h('tr', null,
          ['#', 'Tên tham số', 'Kiểu', 'Min', 'Max', 'Mô tả'].map((t, i) => h('th', { style: widths[i] ? `width:${widths[i]}` : null }, t)),
          readOnly ? null : h('th', null, ''))),
        h('tbody', null, fn.params.map((p, i) => paramRow(fn, p, i)))))
        : h('p', { class: 'muted' }, 'Hàm không có tham số.'),
      readOnly ? null : h('div', null, h('button', {
        type: 'button', class: 'btn btn-sm',
        onclick: () => { fn.params.push(blankParam()); drawFunctions(); changed(); },
      }, '+ Thêm tham số')),
      h('div', { class: 'grid' },
        h('div', { class: 'field' }, field('Kiểu trả về', typeSelect(fn.returns.type, {
          withVoid: true, disabled: readOnly,
          onchange: (e) => { fn.returns.type = e.target.value; refreshReturn(); changed(); },
        })), returnHint,
        form.languages.some((l) => l !== 'python') ? textInput(fn.returns, 'c_type', {
          class: 'mono', placeholder: 'kiểu C (enum)', 'aria-label': 'Kiểu C riêng của giá trị trả về',
          title: 'Tên kiểu trong code nếu khác kiểu số nguyên chuẩn, ví dụ enum lenh_t',
        }) : null),
        field('Mô tả giá trị trả về', textInput(fn.returns, 'description'))));
  }

  function drawFunctions() {
    replace(functionList,
      form.functions.map(functionCard),
      readOnly ? null : h('div', null, h('button', {
        type: 'button', class: 'btn',
        onclick: () => { form.functions.push(blankFunction()); drawFunctions(); changed(); },
      }, '+ Thêm hàm')));
  }

  const languageChecks = h('div', { class: 'checks' }, Object.entries(LANGUAGES).map(([key, label]) =>
    h('label', { class: 'check' },
      h('input', {
        type: 'checkbox', checked: form.languages.includes(key), disabled: readOnly,
        onchange: (e) => {
          form.languages = Object.keys(LANGUAGES).filter((l) => (l === key ? e.target.checked : form.languages.includes(l)));
          drawFunctions(); // the C notes depend on the chosen languages
          changed();
        },
      }), label)));

  const stubsArea = h('textarea', {
    class: 'mono', rows: 8, spellcheck: 'false', disabled: readOnly, value: form.stubs,
    'aria-label': 'Stub cho C/C++',
    placeholder: '#include "bsw_motor.h"\nvoid bsw_motor_dat(int16_t trai, int16_t phai) { (void)trai; (void)phai; }',
    oninput: (e) => { form.stubs = e.target.value; changed(); },
  });
  const stubsCard = h('section', { class: 'card' },
    h('h2', null, 'Stub (C/C++)'),
    h('p', { class: 'muted' }, 'Thân giả cho các hàm code gọi nhưng không thuộc phần được test (Base SW, driver). '
      + 'UTest biên dịch và liên kết đoạn này với mọi lần nộp C/C++. Để trống nếu không cần.'),
    stubsArea);

  const skeletonCard = isNew ? null : h('section', { class: 'card' },
    h('h2', null, 'Tải file khung code (cho dev)'),
    h('p', { class: 'muted' }, locked
      ? 'File có sẵn đúng chữ ký hàm theo contract; dev chỉ cần điền thân hàm.'
      : 'Contract chưa chốt nên khung code còn có thể thay đổi. File được sinh từ bản đã lưu.'),
    contract.languages.includes('c') ? alert('info', 'Mảng trong C', [
      'Tham số mảng T[] thành hai tham số: const T* name, uint32_t name_len (ví dụ data uint8[] → const uint8_t* data, uint32_t data_len).',
      'C không hỗ trợ string[] và không trả về mảng.',
    ]) : null,
    h('div', { class: 'actions' }, contract.languages.map((language) =>
      h('button', { type: 'button', class: 'btn', onclick: (e) => downloadSkeleton(e.currentTarget, language) },
        `⬇ ${LANGUAGES[language] || language} (${contract.module}${EXTENSIONS[language] || ''})`))));

  const header = isNew
    ? h('div', { class: 'page-head' },
      h('div', { class: 'crumbs' }, h('a', { href: '#/contracts' }, '← Danh sách contract')),
      h('h1', null, 'Tạo contract mới'))
    : contractHeader(contract, 'contract');

  const refused = notice?.id === contract.id ? notice : null;
  notice = null;

  replace(root,
    header,
    refused ? alert('warn', 'Chưa duyệt: contract đã thay đổi sau khi bạn mở trang. Xem lại rồi duyệt.', refused.lines) : null,
    actionBar,
    errors,
    h('section', { class: 'card' },
      h('div', { class: 'grid' },
        field('Tên module', textInput(form, 'module', { class: 'mono', placeholder: 'vi_du: tinh_toan' }),
          { hint: 'Cũng là tên file dev nộp: <module>.py / .c / .cpp' }),
        h('div', { class: 'field' }, h('span', { class: 'field-label' }, 'Ngôn ngữ'), languageChecks)),
      isNew ? null : h('div', { class: 'approvals' },
        ['tester', 'dev'].map((role) => {
          const done = contract[`approved_by_${role}`];
          const name = contract[`${role}_approver_name`];
          const at = contract[`${role}_approved_at`];
          let text = 'chưa duyệt';
          if (done && name) text = `đã duyệt bởi ${name}${at ? ` · ${formatDate(at)}` : ''}`;
          // Only records made before login existed have no creator either.
          else if (done) text = contract.created_by ? 'đã đánh dấu duyệt (không ghi nhận người duyệt)' : 'đã duyệt (trước khi có đăng nhập)';
          return h('span', { class: done ? '' : 'muted' }, `${done ? '✓' : '○'} ${ROLES[role]} ${text}`);
        })),
      contract.updated_by_name ? h('div', { class: 'muted small' },
        `Sửa lần cuối: ${contract.updated_by_name} · ${formatDate(contract.updated_at)}`) : null),
    functionList,
    stubsCard,
    skeletonCard);

  drawFunctions();
  drawActions();
}
