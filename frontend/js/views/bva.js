// Dialog: boundary-value suggestions (BVA) -> create test cases from the chosen values.
import { api } from '../api.js';
import {
  h, replace, select, field, alert, busy, toast, modal, confirmDialog, errorAlert, formatValue, PRIORITIES,
} from '../ui.js';
import {
  isNumericType, isFloatBase, typeLabel, rangeText, contractRange, parseValue, valueInput, outOfRange,
} from '../types.js';
import { codeSeries, requirementList, expectedInput, defaultCompare, inputParams, outputsOf } from './testcase-common.js';

export function openBvaDialog({ host, contract, testCases, functionName, onSaved }) {
  const candidates = contract.functions.filter((f) => inputParams(f).some((p) => isNumericType(p.type)));
  let dirty = false;
  const known = [...testCases];

  const box = modal('Gợi ý giá trị biên (BVA)', requestClose);
  async function requestClose() {
    if (dirty && !await confirmDialog('Bỏ các giá trị đã nhập mà chưa tạo test case?', { ok: 'Bỏ', danger: true })) return;
    dirty = false;
    box.close();
  }
  const closeButton = h('button', { type: 'button', class: 'btn', onclick: requestClose }, 'Đóng');

  if (!candidates.length) {
    box.body.append(alert('info', 'Contract không có tham số kiểu số', ['Phân tích giá trị biên áp dụng cho số nguyên và số thực.']));
    box.footer.append(closeButton);
    host.append(box.dialog);
    box.dialog.showModal();
    return { isDirty: () => false };
  }

  const initial = candidates.find((f) => f.name === functionName) || candidates[0];
  const functionSelect = select(candidates.map((f) => [f.name, f.name]), initial.name);
  const paramSelect = h('select');
  const rangeHint = h('span', { class: 'hint' });
  const errors = h('div');
  const results = h('div', { class: 'stack' });
  const footerErrors = h('div', { style: 'flex-basis:100%;max-height:30vh;overflow:auto' });
  const createButton = h('button', { type: 'button', class: 'btn btn-primary', hidden: true }, 'Tạo test case');
  let build = null; // creates the selected cases
  let recheck = null; // refreshes the validation box while it is open
  let request = 0;

  const currentFunction = () => candidates.find((f) => f.name === functionSelect.value);
  const currentParam = () => inputParams(currentFunction()).find((p) => p.name === paramSelect.value);

  function resetResults() {
    request += 1;
    dirty = false;
    build = null;
    recheck = null;
    createButton.hidden = true;
    replace(results);
    replace(errors);
    replace(footerErrors);
  }
  function drawParams() {
    const numeric = inputParams(currentFunction()).filter((p) => isNumericType(p.type));
    replace(paramSelect, numeric.map((p) => h('option', { value: p.name }, `${p.name} : ${typeLabel(p.type)}`)));
    drawRange();
  }
  function drawRange() {
    resetResults();
    const p = currentParam();
    const [min, max] = [p.min ?? null, p.max ?? null];
    rangeHint.textContent = min === null && max === null
      ? (isFloatBase(p.type)
        ? 'Tham số số thực chưa khai báo min/max nên không có biên để gợi ý.'
        : `Chưa khai báo min/max: biên lấy theo khoảng của kiểu (${rangeText(p.type)}).`)
      : `Khoảng contract: ${contractRange(p.type, p)}`;
  }

  const fetchButton = h('button', {
    type: 'button', class: 'btn',
    onclick: (e) => busy(e.currentTarget, errors, async () => {
      resetResults();
      const mine = request;
      const fn = currentFunction();
      const param = currentParam();
      const { values } = await api.bva(contract.id, fn.name, param.name);
      if (mine !== request) return;
      drawSuggestions(fn, param, values);
    }),
  }, 'Lấy gợi ý');

  function drawSuggestions(fn, target, values) {
    const unique = [...new Map(values.map((v) => [formatValue(v), v])).values()];
    if (!unique.length) {
      replace(results, alert('info', 'Không có giá trị gợi ý'));
      return;
    }
    const others = inputParams(fn).map((p) => {
      if (p.name === target.name) return null;
      let start;
      if (isNumericType(p.type) && (p.min ?? null) !== null && (p.max ?? null) !== null) {
        const middle = Number(p.min) / 2 + Number(p.max) / 2;
        if (isFloatBase(p.type)) start = middle;
        else if (Number.isSafeInteger(Math.round(middle))) start = Math.round(middle);
      }
      return valueInput(p.type, start, { range: p, label: `Giá trị ${p.name}` });
    });
    const requirement = h('input', { type: 'text', list: 'bva-requirements', placeholder: 'Ví dụ: REQ-01' });
    const priority = select(Object.entries(PRIORITIES), 'medium');
    const nextCode = codeSeries(known, fn.name, 'BVA_');

    const rows = unique.map((value) => {
      const parsed = parseValue(target.type, formatValue(value));
      const inRange = !outOfRange(target, value);
      const exists = known.some((tc) => tc.function === fn.name
        && formatValue(tc.inputs?.[inputParams(fn).indexOf(target)]) === formatValue(value));
      const check = h('input', {
        type: 'checkbox', checked: parsed.ok && !exists, disabled: !parsed.ok,
        'aria-label': `Chọn giá trị ${formatValue(value)}`,
      });
      const expected = expectedInput(fn.returns.type, undefined, { outputs: outputsOf(fn),
        label: `Expected cho ${target.name} = ${formatValue(value)}`,
        onchange: () => { dirty = true; },
      });
      const code = h('input', { type: 'text', class: 'mono', value: parsed.ok ? nextCode() : '', disabled: !parsed.ok, 'aria-label': 'Mã test case' });
      const note = !parsed.ok ? parsed.error : [inRange ? 'trong khoảng' : 'ngoài khoảng', exists ? 'đã có test case với giá trị này' : null].filter(Boolean).join(' · ');
      const tr = h('tr', null,
        h('td', null, check),
        h('td', null, h('span', { class: 'value' }, formatValue(value)),
          h('span', { class: `small ${inRange && parsed.ok ? 'muted' : 'input-note is-warn'}` }, note)),
        h('td', { style: 'width:170px' }, expected.kind),
        h('td', { style: 'min-width:170px' }, expected.holder),
        h('td', { style: 'width:230px' }, code));
      return { value, parsed, check, expected, code, tr, done: false };
    });

    const count = () => {
      const n = rows.filter((r) => r.check.checked && !r.done).length;
      createButton.textContent = `Tạo ${n} test case`;
      createButton.disabled = n === 0;
    };
    rows.forEach((r) => r.check.addEventListener('change', count));

    replace(results,
      requirementList(known, 'bva-requirements'),
      h('div', { class: 'grid' },
        field('Mã yêu cầu (chung)', requirement),
        field('Độ ưu tiên (chung)', priority)),
      others.some(Boolean) ? h('fieldset', null,
        h('legend', null, 'Giá trị cố định cho các tham số còn lại'),
        h('div', { class: 'grid' }, others.map((widget, i) => widget
          ? h('div', { class: 'field' }, h('span', { class: 'field-label' }, `${inputParams(fn)[i].name} : ${typeLabel(inputParams(fn)[i].type)}`), widget.el)
          : null).filter(Boolean))) : null,
      h('p', { class: 'muted small' }, `Công cụ chỉ gợi ý giá trị đầu vào cho "${target.name}". Bạn quyết định kết quả mong đợi của từng dòng.`),
      h('div', { class: 'table-wrap' }, h('table', null,
        h('thead', null, h('tr', null, ['Chọn', target.name, 'Loại expected', 'Giá trị expected', 'Mã test case'].map((t) => h('th', null, t)))),
        h('tbody', null, rows.map((r) => r.tr)))));
    createButton.hidden = false;
    count();

    const prepare = () => {
      const problems = [];
      const chosen = rows.filter((r) => r.check.checked && !r.done);
      const fixed = others.map((widget, i) => {
        if (!widget) return null;
        const result = widget.read();
        if (!result.ok) problems.push(`Tham số ${inputParams(fn)[i].name}: ${result.error}`);
        return result;
      });
      const codes = new Set(known.map((tc) => tc.code.toLowerCase()));
      const payloads = chosen.map((row) => {
        const label = `${target.name} = ${formatValue(row.value)}`;
        const code = row.code.value.trim();
        if (!code) problems.push(`${label}: chưa nhập mã`);
        else if (codes.has(code.toLowerCase())) problems.push(`${label}: mã "${code}" bị trùng`);
        codes.add(code.toLowerCase());
        const expected = row.expected.read();
        if (!expected.ok) problems.push(`${label}: expected — ${expected.error}`);
        return {
          row,
          testCase: {
            id: null,
            contract_id: contract.id,
            code,
            title: `Giá trị biên ${fn.name}: ${label}`,
            requirement_id: requirement.value.trim(),
            technique: 'boundary_value_analysis',
            priority: priority.value,
            preconditions: '',
            steps: '',
            postconditions: '',
            function: fn.name,
            inputs: inputParams(fn).map((p, i) => (p.name === target.name ? row.parsed.value : fixed[i].value)),
            expected: expected.value,
            compare: defaultCompare(fn.returns.type),
            needs_review: false,
          },
        };
      });
      return { problems, payloads };
    };
    const showProblems = (problems) => {
      replace(footerErrors, problems.length ? alert('error', 'Chưa tạo được, cần sửa:', problems) : null);
      if (!problems.length) recheck = null;
    };

    build = async () => {
      replace(footerErrors);
      recheck = null;
      const { problems, payloads } = prepare();
      if (problems.length) {
        recheck = () => showProblems(prepare().problems);
        showProblems(problems);
        return;
      }
      let created = 0;
      const failures = [];
      for (const { row, testCase } of payloads) {
        try {
          await api.createTestCase(contract.id, testCase);
          created += 1;
          row.done = true;
          row.check.checked = false;
          row.check.disabled = true;
          row.code.disabled = true;
          known.push(testCase);
          row.tr.classList.add('is-selected');
        } catch (err) {
          failures.push(errorAlert(err));
          failures.push(h('div', { class: 'small muted' }, `↑ ${testCase.code}`));
        }
      }
      if (created) {
        toast(`Đã tạo ${created} test case`);
        await onSaved();
      }
      if (failures.length) {
        replace(footerErrors, failures);
        count();
        return;
      }
      dirty = false;
      box.close();
    };
  }

  createButton.addEventListener('click', async () => {
    await busy(createButton, footerErrors, async () => {
      replace(footerErrors);
      await build?.();
    });
    // busy() restores the old label; refresh the count for rows still pending.
    results.querySelector('input[type="checkbox"]')?.dispatchEvent(new Event('change'));
  });

  const edited = () => { dirty = true; recheck?.(); };
  results.addEventListener('input', edited);
  results.addEventListener('change', edited);
  functionSelect.addEventListener('change', drawParams);
  paramSelect.addEventListener('change', drawRange);

  box.body.append(
    h('div', { class: 'grid' },
      field('Hàm', functionSelect),
      h('div', { class: 'field' }, field('Tham số lấy biên', paramSelect), rangeHint),
      h('div', { class: 'field' }, h('span', { class: 'field-label' }, ' '), fetchButton)),
    errors,
    results);
  box.footer.append(footerErrors, closeButton, createButton);
  drawParams();
  host.append(box.dialog);
  box.dialog.showModal();
  return { isDirty: () => dirty && box.dialog.isConnected };
}
