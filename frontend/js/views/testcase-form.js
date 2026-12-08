// Dialog to create / edit one ISTQB test case.
import { api } from '../api.js';
import {
  h, replace, select, field, alert, busy, toast, modal, confirmDialog, TECHNIQUES, PRIORITIES,
} from '../ui.js';
import { valueInput, typeLabel, typeHint } from '../types.js';
import { codeSeries, requirementList, contractMismatch, expectedInput, defaultCompare, inputParams, outputsOf } from './testcase-common.js';
import { testCaseChanges } from './changes.js';

/**
 * Opens the form. `testCase` without an id = new case (possibly a duplicate used as template).
 * `onSaved()` runs after every successful save; `onAddAnother(template)` reopens the form.
 * Returns {isDirty}.
 */
export function openTestCaseForm({ host, contract, testCases, testCase, onSaved, onAddAnother }) {
  const isEdit = Boolean(testCase?.id);
  const source = testCase || {};
  let dirty = false;

  const box = modal(isEdit ? `Sửa test case ${source.code}` : 'Thêm test case', requestClose);
  async function requestClose() {
    if (dirty && !await confirmDialog('Bỏ các thay đổi chưa lưu của test case này?', { ok: 'Bỏ thay đổi', danger: true })) return;
    dirty = false;
    box.close();
  }
  let showingProblems = false;
  const touched = () => {
    dirty = true;
    if (showingProblems) showProblems(collect().problems);
  };
  box.body.addEventListener('input', touched);
  box.body.addEventListener('change', touched);

  const known = contract.functions.some((f) => f.name === source.function);
  const functionOptions = contract.functions.map((f) => [f.name, f.name]);
  if (source.function && !known) functionOptions.unshift([source.function, `${source.function} (không còn trong contract)`]);
  const functionSelect = select(functionOptions, source.function || contract.functions[0]?.name);

  const text = (value, props = {}) => h('input', { type: 'text', autocomplete: 'off', value: value || '', ...props });
  const area = (value, placeholder) => h('textarea', { rows: 2, placeholder, value: value || '' });

  // A new case gets a suggested code that follows the function until the tester types one.
  let codeTouched = isEdit;
  const code = text(isEdit ? source.code : '', { class: 'mono', maxlength: 100, oninput: () => { codeTouched = true; } });
  const title = text(source.title, { placeholder: 'Ví dụ: Tổng hai số dương' });
  const requirement = text(source.requirement_id, { list: 'requirement-ids', placeholder: 'Ví dụ: REQ-01' });
  const technique = select(Object.entries(TECHNIQUES), source.technique || 'equivalence_partitioning');
  const priority = select(Object.entries(PRIORITIES), source.priority || 'medium');
  const preconditions = area(source.preconditions, 'Điều kiện trước khi chạy');
  const steps = area(source.steps, 'Các bước thực hiện');
  const postconditions = area(source.postconditions, 'Trạng thái mong đợi sau khi chạy');

  const execution = h('div', { class: 'stack' });
  let widgets = [];
  let expected = null;
  let compareMode = null;
  let tolerance = null;

  function drawExecution() {
    const fn = contract.functions.find((f) => f.name === functionSelect.value);
    if (!codeTouched) code.value = codeSeries(testCases, functionSelect.value || 'HAM')();
    if (!fn) {
      widgets = [];
      expected = null;
      replace(execution, alert('error', 'Hàm này không còn trong contract', ['Chọn một hàm khác để cập nhật test case.']));
      return;
    }
    // Stored values only belong to the function the case was written for.
    const same = source.function === fn.name;
    const outputs = outputsOf(fn);
    widgets = inputParams(fn).map((p, i) => ({
      param: p,
      widget: valueInput(p.type, same ? source.inputs?.[i] : undefined, { range: p, label: `Input ${p.name}` }),
    }));
    expected = expectedInput(fn.returns.type, same ? source.expected : undefined, { outputs });
    const compare = same && source.compare ? source.compare : defaultCompare(fn.returns.type);
    compareMode = select([['exact', 'Bằng chính xác'], ['float', 'Số thực (sai số tuyệt đối)']], compare.mode);
    tolerance = text(String(compare.tolerance ?? 1e-6), { class: 'mono', inputmode: 'decimal' });
    const toleranceNote = h('span', { class: 'input-note is-warn' });
    const checkTolerance = () => {
      toleranceNote.textContent = Number(tolerance.value) >= 1 ? 'Sai số từ 1 trở lên: nhiều kết quả sai vẫn PASS.' : '';
    };
    tolerance.addEventListener('input', checkTolerance);
    checkTolerance();
    const toleranceField = h('div', { class: 'field' },
      field('Sai số tuyệt đối', tolerance, { hint: 'PASS khi |actual − expected| ≤ giá trị này' }), toleranceNote);
    const compareRow = h('div', { class: 'grid' }, field('Cách so sánh', compareMode), toleranceField);
    const refresh = () => {
      compareRow.hidden = expected.kind.value === 'error' || (fn.returns.type === 'void' && !outputs.length);
      toleranceField.hidden = compareMode.value !== 'float';
    };
    compareMode.addEventListener('change', refresh);
    expected.kind.addEventListener('change', refresh);
    refresh();

    replace(execution,
      h('fieldset', null,
        h('legend', null, `Input — ${fn.name}(${fn.params.map((p) => `${p.direction === 'out' ? 'out ' : ''}${p.type} ${p.name}`).join(', ')}) → ${fn.returns.type}`),
        widgets.length
          ? h('div', { class: 'grid' }, widgets.map(({ param, widget }) => h('div', { class: 'field' },
            h('span', { class: 'field-label' }, `${param.name} : ${typeLabel(param.type)}`),
            widget.el,
            h('span', { class: 'hint' }, typeHint(param.type)),
            param.description ? h('span', { class: 'hint' }, param.description) : null)))
          : h('p', { class: 'muted' }, 'Hàm không có tham số.')),
      h('fieldset', null,
        h('legend', null, 'Kết quả mong đợi (expected)'),
        h('div', { class: 'stack' },
          h('div', { class: 'grid' },
            field('Loại', expected.kind),
            h('div', { class: 'field' }, h('span', { class: 'field-label' }, outputs.length
              ? `Giá trị trả về và tham số out` : `Giá trị : ${typeLabel(fn.returns.type)}`), expected.holder,
              fn.returns.type === 'void' || outputs.length ? null : h('span', { class: 'hint' }, typeHint(fn.returns.type)))),
          compareRow)));
  }
  functionSelect.addEventListener('change', drawExecution);

  const errors = h('div');
  const mismatch = isEdit ? contractMismatch(source, contract) : null;

  replace(box.body,
    source.needs_review ? alert('warn', 'Test case cần xem lại sau khi đổi phiên bản contract',
      ['Kiểm tra input và expected theo contract mới. Lưu sẽ đánh dấu là đã xem.']) : null,
    mismatch ? alert('error', 'Test case không khớp contract', [mismatch]) : null,
    requirementList(testCases, 'requirement-ids'),
    h('div', { class: 'grid' },
      field('Mã test case *', code),
      field('Hàm được test *', functionSelect),
      h('div', { class: 'wide' }, field('Tiêu đề *', title)),
      field('Mã yêu cầu (requirement)', requirement, { hint: 'Dùng cho ma trận truy vết' }),
      field('Kỹ thuật thiết kế (ISTQB)', technique),
      field('Độ ưu tiên', priority)),
    execution,
    h('fieldset', null,
      h('legend', null, 'Mô tả theo ISTQB'),
      h('div', { class: 'grid' },
        field('Điều kiện tiên quyết', preconditions),
        field('Các bước', steps),
        field('Hậu điều kiện', postconditions))));
  drawExecution();

  function collect() {
    const problems = [];
    const codeValue = code.value.trim();
    if (!codeValue) problems.push('Chưa nhập mã test case');
    else if (testCases.some((tc) => tc.code.toLowerCase() === codeValue.toLowerCase() && tc.id !== source.id)) {
      problems.push(`Mã "${codeValue}" đã tồn tại (không phân biệt hoa / thường)`);
    }
    if (!title.value.trim()) problems.push('Chưa nhập tiêu đề');
    if (!expected) problems.push('Chọn một hàm có trong contract');
    const inputs = widgets.map(({ param, widget }) => {
      const result = widget.read();
      if (!result.ok) problems.push(`Input ${param.name}: ${result.error}`);
      return result.value;
    });
    const wanted = expected?.read();
    if (wanted && !wanted.ok) problems.push(`Expected: ${wanted.error}`);
    let compare = null;
    if (expected) {
      const raw = tolerance.value.trim();
      let limit = Number(raw);
      const valid = raw !== '' && Number.isFinite(limit) && limit >= 0;
      if (compareMode.value === 'float' && !valid) problems.push('Sai số tuyệt đối phải là số ≥ 0 (ví dụ 0.00001)');
      if (!valid) limit = 1e-6;
      compare = { mode: compareMode.value, tolerance: limit };
    }
    if (problems.length) return { problems };
    return {
      payload: {
        id: isEdit ? source.id : null,
        revision: isEdit ? source.revision : undefined,
        contract_id: contract.id,
        code: codeValue,
        title: title.value.trim(),
        requirement_id: requirement.value.trim(),
        technique: technique.value,
        priority: priority.value,
        preconditions: preconditions.value,
        steps: steps.value,
        postconditions: postconditions.value,
        function: functionSelect.value,
        inputs,
        expected: wanted.value,
        compare,
        needs_review: false,
      },
    };
  }

  function showProblems(problems) {
    showingProblems = Boolean(problems);
    replace(errors, problems ? alert('error', 'Chưa lưu được, cần sửa:', problems) : null);
  }

  /** PUT on top of a revision the user knows about; asks again whenever it moved. */
  async function overwrite(payload) {
    const stored = async () => (await api.listTestCases(contract.id)).find((tc) => tc.id === source.id);
    let seen = source;
    for (;;) {
      const current = await stored();
      if (!current) throw new Error('Test case này đã bị người khác xóa. Hãy đóng form; dùng "Nhân bản" hoặc tạo mới nếu vẫn cần.');
      const changes = testCaseChanges(seen, current);
      if (changes.length || current.revision !== seen.revision) {
        await onSaved(); // show their version in the table behind the dialog
        const agreed = await confirmDialog(
          `${(current.updated_at !== seen.updated_at && current.updated_by_name) || 'Người khác'} đã thay đổi test case này sau khi bạn mở form.\n`
          + 'Lưu sẽ ghi đè bản của họ bằng nội dung trong form của bạn.',
          { ok: 'Ghi đè', danger: true, details: changes });
        if (!agreed) return false;
        seen = current;
      }
      try {
        await api.updateTestCase(source.id, { ...payload, revision: current.revision });
        return true;
      } catch (err) {
        // Stale again (changed in between): go round and show the new differences.
        if (err.status !== 409 || (await stored())?.revision === current.revision) throw err;
      }
    }
  }

  const save = (button, addAnother) => busy(button, errors, async () => {
    const { payload, problems } = collect();
    showProblems(problems);
    if (problems) {
      errors.scrollIntoView({ block: 'nearest' });
      return;
    }
    if (!isEdit) await api.createTestCase(contract.id, payload);
    else if (!await overwrite(payload)) return;
    dirty = false;
    box.close();
    toast(`Đã lưu ${payload.code}`);
    await onSaved();
    if (addAnother) {
      onAddAnother({
        function: payload.function, requirement_id: payload.requirement_id,
        technique: payload.technique, priority: payload.priority,
      });
    }
  });

  // Errors stay next to the buttons so they are visible however far the form is scrolled.
  const footerErrors = h('div', { style: 'flex-basis:100%;max-height:30vh;overflow:auto' }, errors);
  box.footer.append(
    footerErrors,
    h('button', { type: 'button', class: 'btn', onclick: requestClose }, 'Hủy'),
    isEdit ? '' : h('button', { type: 'button', class: 'btn', onclick: (e) => save(e.currentTarget, true) }, 'Lưu & thêm tiếp'),
    h('button', { type: 'button', class: 'btn btn-primary', onclick: (e) => save(e.currentTarget, false) }, 'Lưu'));

  host.append(box.dialog);
  box.dialog.showModal();
  code.focus();
  return { isDirty: () => dirty && box.dialog.isConnected };
}
