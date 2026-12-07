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

/** Why a stored test case no longer fits the contract, or null when it does. */
export function contractMismatch(testCase, contract) {
  const fn = contract.functions.find((f) => f.name === testCase.function);
  if (!fn) return `Hàm "${testCase.function}" không còn trong contract`;
  const inputs = testCase.inputs || [];
  if (inputs.length !== fn.params.length) {
    return `Có ${inputs.length} input, contract cần ${fn.params.length}`;
  }
  for (const [i, param] of fn.params.entries()) {
    const error = valueError(param.type, inputs[i]);
    if (error) return `Input ${param.name}: ${error}`;
  }
  if (testCase.expected?.kind !== 'error') {
    const error = valueError(fn.returns.type, testCase.expected?.value, { expected: true });
    if (error) return `Expected: ${error}`;
  }
  return null;
}

/**
 * "Expected result" editor: a value of the return type, or "must raise an error".
 * read() -> {ok, value: Expected}.
 */
export function expectedInput(returnType, initial, { onchange, label = 'Giá trị mong đợi' } = {}) {
  const isVoid = returnType === 'void';
  const kind = select(
    [['value', isVoid ? 'chạy bình thường' : 'trả về giá trị'], ['error', 'phải báo lỗi']],
    initial?.kind || 'value', { 'aria-label': 'Loại kết quả mong đợi' });
  const widget = isVoid ? null
    : valueInput(returnType, initial?.kind === 'value' ? initial.value : undefined, { label, onchange, expected: true });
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
