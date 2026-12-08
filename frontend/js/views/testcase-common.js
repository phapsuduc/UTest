// Helpers shared by the test case form and the boundary-value dialog.
import { h, select } from '../ui.js';
import { valueInput, valueError, isFloatBase } from '../types.js';

/** Next free code such as TC_TINHTONG_001 (or TC_TINHTONG_BVA_001). */
export function codeSeries(testCases, functionName, infix = '') {
  const prefix = `TC_${functionName.toUpperCase().replace(/_/g, '')}_${infix}`;
  let last = testCases.reduce((max, tc) => {
    const tail = tc.code.startsWith(prefix) ? tc.code.slice(prefix.length) : '';
    return /^\d+$/.test(tail) ? Math.max(max, Number(tail)) : max;
  }, 0);
  return () => `${prefix}${String(++last).padStart(3, '0')}`;
}

export const requirementList = (testCases, listId) =>
  h('datalist', { id: listId },
    [...new Set(testCases.map((tc) => tc.requirement_id).filter(Boolean))].sort()
      .map((r) => h('option', { value: r })));

/** The parameters a test case gives a value for (out parameters are results). */
export const inputParams = (fn) => fn.params.filter((p) => p.direction !== 'out');

/** [key, type] of the result object of a function with out parameters, else []. */
export function outputsOf(fn) {
  const outs = fn.params.filter((p) => p.direction === 'out').map((p) => [p.name, p.type]);
  if (!outs.length) return [];
  return fn.returns.type === 'void' ? outs : [['return', fn.returns.type], ...outs];
}

/** Why a stored test case no longer fits the contract, or null when it does. */
export function contractMismatch(testCase, contract) {
  const fn = contract.functions.find((f) => f.name === testCase.function);
  if (!fn) return `Hàm "${testCase.function}" không còn trong contract`;
  const inputs = testCase.inputs || [];
  const params = inputParams(fn);
  if (inputs.length !== params.length) {
    return `Có ${inputs.length} input, contract cần ${params.length}`;
  }
  for (const [i, param] of params.entries()) {
    const error = valueError(param.type, inputs[i]);
    if (error) return `Input ${param.name}: ${error}`;
  }
  if (testCase.expected?.kind !== 'error') {
    const value = testCase.expected?.value;
    const outputs = outputsOf(fn);
    if (outputs.length) {
      const keys = outputs.map(([key]) => key);
      if (!value || typeof value !== 'object' || Array.isArray(value)
        || Object.keys(value).sort().join() !== [...keys].sort().join()) return `Expected: cần các giá trị ${keys.join(', ')}`;
      for (const [key, type] of outputs) {
        const error = valueError(type, value[key], { expected: true });
        if (error) return `Expected ${key}: ${error}`;
      }
    } else {
      const error = valueError(fn.returns.type, value, { expected: true });
      if (error) return `Expected: ${error}`;
    }
  }
  return null;
}

/**
 * "Expected result" editor: a value of the return type, or "must raise an error".
 * read() -> {ok, value: Expected}.
 */
export function expectedInput(returnType, initial, { onchange, label = 'Giá trị mong đợi', outputs = [] } = {}) {
  const isVoid = returnType === 'void' && !outputs.length;
  const kind = select(
    [['value', isVoid ? 'chạy bình thường' : 'trả về giá trị'], ['error', 'phải báo lỗi']],
    initial?.kind || 'value', { 'aria-label': 'Loại kết quả mong đợi' });
  const stored = initial?.kind === 'value' ? initial.value : undefined;
  // A function with out parameters: one value per key, read back as an object.
  const parts = outputs.map(([key, type]) => ({
    key,
    widget: valueInput(type, stored && typeof stored === 'object' ? stored[key] : undefined,
      { label: `${label} ${key}`, onchange, expected: true }),
  }));
  const single = outputs.length ? null : (isVoid ? null : valueInput(returnType, stored, { label, onchange, expected: true }));
  const widget = outputs.length ? {
    el: h('div', { class: 'stack' }, parts.map(({ key, widget: w }) =>
      h('label', { class: 'field' }, h('span', { class: 'field-label mono' }, key), w.el))),
    read() {
      const value = {};
      for (const { key, widget: w } of parts) {
        const result = w.read();
        if (!result.ok) return { ok: false, error: `${key}: ${result.error}` };
        value[key] = result.value;
      }
      return { ok: true, value };
    },
  } : single;
  const placeholder = h('span', { class: 'muted small' });
  const holder = h('div', null, widget?.el, placeholder);
  const refresh = () => {
    const error = kind.value === 'error';
    if (widget) widget.el.hidden = error;
    placeholder.hidden = !error && !isVoid;
    placeholder.textContent = error
      ? 'PASS khi hàm ném exception hoặc tiến trình thoát với mã lỗi.'
      : 'Hàm void: không có giá trị trả về.';
  };
  kind.addEventListener('change', () => { refresh(); onchange?.(); });
  refresh();
  return {
    kind,
    holder,
    read() {
      if (kind.value === 'error') return { ok: true, value: { kind: 'error', value: null } };
      if (isVoid) return { ok: true, value: { kind: 'value', value: null } };
      const result = widget.read();
      return result.ok ? { ok: true, value: { kind: 'value', value: result.value } } : result;
    },
  };
}

export const defaultCompare = (returnType) =>
  ({ mode: returnType && isFloatBase(returnType) ? 'float' : 'exact', tolerance: 1e-6 });
