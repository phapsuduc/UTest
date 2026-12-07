// Contract data types (backend/core/schema.py, "Types" in docs/CONTRACTS.md) and the input
// widget for each of them. Integers are checked as BigInt so 64-bit values stay exact.
import { parseJson, toJson } from './json.js';
import { h, select } from './ui.js';

const signed = (bytes) => {
  const half = 2n ** BigInt(bytes * 8 - 1);
  return { kind: 'int', bytes, c: `int${bytes * 8}_t`, min: -half, max: half - 1n };
};
const unsigned = (bytes) =>
  ({ kind: 'int', bytes, c: `uint${bytes * 8}_t`, min: 0n, max: 2n ** BigInt(bytes * 8) - 1n });

const FLOAT32_MAX = 3.4028234663852886e38;
// The API accepts anything that still rounds to float32 max: |x| < max + 2^103 (schema.py FLOAT32_OVERFLOW).
const FLOAT32_OVERFLOW = FLOAT32_MAX + 2 ** 103;

const SCALARS = {
  int8: signed(1), int16: signed(2), int32: signed(4), int64: signed(8),
  uint8: unsigned(1), uint16: unsigned(2), uint32: unsigned(4), uint64: unsigned(8),
  float32: { kind: 'float', bytes: 4, c: 'float', min: -FLOAT32_MAX, max: FLOAT32_MAX },
  float64: { kind: 'float', bytes: 8, c: 'double', min: -Number.MAX_VALUE, max: Number.MAX_VALUE },
  bool: { kind: 'bool', bytes: 1, c: 'bool' },
  char: { kind: 'char', bytes: 1, c: 'char' },
  string: { kind: 'string' },
};

// Old names: still shown and accepted for stored contracts, never offered for new ones.
const LEGACY = { int: 'int32', long: 'int64', double: 'float64', 'int[]': 'int32[]', 'double[]': 'float64[]' };

const canonicalType = (type) => LEGACY[type] || type;
const isArrayType = (type) => type.endsWith('[]');
/** "uint8[]" -> "uint8", "int" -> "int32". */
const baseType = (type) => canonicalType(type).replace('[]', '');
const info = (type) => SCALARS[baseType(type)];

export const isNumericType = (type) => !isArrayType(type) && ['int', 'float'].includes(info(type)?.kind);
export const isIntType = (type) => !isArrayType(type) && info(type)?.kind === 'int';
/** True for float32 / float64 and arrays of them. */
export const isFloatBase = (type) => info(type)?.kind === 'float';

export const typeLabel = (type) => (LEGACY[type] ? `${type} (cũ → ${LEGACY[type]})` : type);

/** "0..255"; 64-bit and float limits are written as powers / exponents. */
export function rangeText(type) {
  const base = baseType(type);
  if (base === 'int64') return '-2^63..2^63-1';
  if (base === 'uint64') return '0..2^64-1';
  if (base === 'float32') return '±3.4e38';
  if (base === 'float64') return '±1.8e308';
  if (base === 'char') return '0..255';
  const spec = SCALARS[base];
  return spec?.kind === 'int' ? `${spec.min}..${spec.max}` : '';
}

/** Placeholders for the min / max inputs of a contract parameter. */
export function rangeLimits(type) {
  const spec = info(type);
  if (!spec || spec.min === undefined) return null;
  const [low, high] = rangeText(type).startsWith('±')
    ? [`-${rangeText(type).slice(1)}`, rangeText(type).slice(1)]
    : rangeText(type).split('..');
  return { min: low, max: high };
}

/** Example: "uint8 — 1 byte, 0..255 — uint8_t". */
export function typeHint(type) {
  const label = typeLabel(type);
  if (type === 'void') return 'void — không trả về giá trị';
  if (type === 'string') return `${label} — chuỗi — std::string (C++), const char* (C)`;
  if (type === 'string[]') return `${label} — mảng chuỗi — std::vector<std::string> (chỉ C++ / Python)`;
  const spec = info(type);
  if (!spec) return label;
  const range = spec.kind === 'bool' ? 'true/false' : rangeText(type);
  if (isArrayType(type)) return `${label} — ${spec.bytes} byte/phần tử, ${range} — std::vector<${spec.c}>`;
  return `${label} — ${spec.bytes} byte, ${range} — ${spec.c}`;
}

/** What a parameter or return type turns into in C, for the cases that differ from C++. */
export function cNote(type, name, isReturn = false) {
  if (type === 'string[]') return 'C: không hỗ trợ string[]';
  if (!isArrayType(type)) return null;
  if (isReturn) return 'C: không hỗ trợ trả về mảng';
  const n = name?.trim() || 'name';
  return `C: const ${info(type).c}* ${n}, uint32_t ${n}_len`;
}

const GROUPS = [
  ['Số nguyên có dấu', ['int8', 'int16', 'int32', 'int64']],
  ['Số nguyên không dấu', ['uint8', 'uint16', 'uint32', 'uint64']],
  ['Số thực', ['float32', 'float64']],
  ['Khác (bool, char, string)', ['bool', 'char', 'string']],
  ['Mảng', ['int8', 'uint8', 'int16', 'uint16', 'int32', 'uint32', 'int64', 'uint64', 'float32', 'float64', 'string']
    .map((t) => `${t}[]`)],
];

/** Grouped type dropdown. A legacy type is listed only when it is the current value. */
export function typeSelect(current, { withVoid = false, ...props } = {}) {
  const group = (label, types) =>
    h('optgroup', { label }, types.map((t) => h('option', { value: t }, typeHint(t))));
  return h('select', { ...props, value: current },
    LEGACY[current] ? group('Kiểu cũ', [current]) : null,
    GROUPS.map(([label, types]) => group(label, types)),
    withVoid ? group('Không trả về', ['void']) : null);
}

// ------------------------------------------------------------ contract min / max

const INTEGER = /^[+-]?\d+$/;
const toBig = (text) => BigInt(text.replace(/^\+/, ''));

/** Text for a stored min/max. Older rows hold floats, which rounded the 64-bit limits. */
export function boundText(type, value) {
  if (value === null || value === undefined) return '';
  const spec = info(type);
  if (spec?.kind === 'int' && typeof value === 'number' && !Number.isSafeInteger(value)) {
    const limit = [spec.min, spec.max].find((big) => Number(big) === value);
    if (limit !== undefined) return String(limit);
  }
  return String(value);
}

/** Warning for a typed min/max, or null. */
export function boundWarning(type, text) {
  const trimmed = text.trim();
  const spec = info(type);
  if (!trimmed || !spec || spec.min === undefined || Number.isNaN(Number(trimmed))) return null;
  const exact = spec.kind === 'int' && INTEGER.test(trimmed);
  const value = exact ? toBig(trimmed) : Number(trimmed);
  const [low, high] = exact || spec.kind === 'float' ? [spec.min, spec.max] : [Number(spec.min), Number(spec.max)];
  if (baseType(type) === 'float32' ? Math.abs(value) >= FLOAT32_OVERFLOW : value < low || value > high) return `Ngoài phạm vi ${baseType(type)} (${rangeText(type)})`;
  return null;
}

/** A typed min/max as a number; integers stay exact (BigInt when beyond 2^53). */
export function boundValue(text) {
  const trimmed = text.trim();
  if (trimmed === '') return null;
  if (!INTEGER.test(trimmed)) return Number(trimmed);
  const big = toBig(trimmed);
  return Number.isSafeInteger(Number(big)) ? Number(big) : big;
}

// ------------------------------------------------------------ values

const ok = (value) => ({ ok: true, value });
const fail = (error) => ({ ok: false, error });

// How the backend spells non-finite floats (core/compare.py _NON_FINITE, case-sensitive); JSON has no literal for them.
const NON_FINITE = ['NaN', 'nan', 'Infinity', '+Infinity', 'inf', '+inf', '-Infinity', '-inf'];

const outsideType = (type, shown) => `${shown} ngoài phạm vi ${baseType(type)} (${rangeText(type)})`;

function checkInt(type, big) {
  const { min, max } = info(type);
  if (big < min || big > max) return fail(outsideType(type, big));
  const num = Number(big);
  return ok(Number.isSafeInteger(num) ? num : big);
}

// Same limit as the API: float32 up to the point where it would round to infinity.
const fitsFloat = (type, num) =>
  (baseType(type) === 'float32' ? Math.abs(num) < FLOAT32_OVERFLOW : Math.abs(num) <= info(type).max);

/** Why a stored JSON value does not fit contract type `type`, or null. */
export function valueError(type, value, { expected = false } = {}) {
  if (type === 'void') return value === null || value === undefined ? null : 'hàm void không có giá trị trả về';
  if (!isArrayType(type)) return elementError(canonicalType(type), value, expected);
  if (!Array.isArray(value)) return `không đúng kiểu ${type} (cần mảng)`;
  const element = canonicalType(type).slice(0, -2);
  for (const [i, item] of value.entries()) {
    const error = elementError(element, item, expected);
    if (error) return `phần tử thứ ${i + 1} ${error}`;
  }
  return null;
}

/** Why one scalar (or array element) does not fit `type`, or null. */
function elementError(type, item, expected) {
  const wrong = `không đúng kiểu ${type}`;
  if (type === 'string') return typeof item === 'string' ? null : wrong;
  if (type === 'char') return typeof item === 'string' && [...item].length === 1 && item.codePointAt(0) <= 255 ? null : wrong;
  if (type === 'bool') return typeof item === 'boolean' ? null : wrong;
  if (isFloatBase(type)) {
    if (expected && NON_FINITE.includes(item)) return null;
    if (typeof item !== 'number' && typeof item !== 'bigint') return wrong;
    return fitsFloat(type, Number(item)) ? null : outsideType(type, String(item));
  }
  if (typeof item !== 'bigint' && !Number.isInteger(item)) return wrong;
  return checkInt(type, BigInt(item)).error || null;
}

/**
 * Turn what the user typed into the JSON value for `type`.
 * `expected` also allows "NaN" / "Infinity" / "-Infinity" for floats.
 */
export function parseValue(type, text, { expected = false } = {}) {
  if (type === 'string') return ok(text);
  if (type === 'char') {
    if ([...text].length !== 1) return fail('Kiểu char cần đúng 1 ký tự');
    return text.codePointAt(0) <= 255 ? ok(text) : fail('Kiểu char là 1 byte: mã ký tự 0..255');
  }
  const trimmed = text.trim();
  if (trimmed === '') return fail('Chưa nhập giá trị');
  if (type === 'bool') {
    return trimmed === 'true' || trimmed === 'false' ? ok(trimmed === 'true') : fail('Chọn true hoặc false');
  }
  if (isArrayType(type)) return parseArray(type, trimmed, expected);
  if (isIntType(type)) {
    if (!INTEGER.test(trimmed)) return fail('Cần một số nguyên');
    return checkInt(type, toBig(trimmed));
  }
  if (isFloatBase(type)) {
    if (expected && NON_FINITE.includes(trimmed)) return ok(trimmed);
    if (!/^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/.test(trimmed)) {
      return fail('Cần một số thực (dùng dấu chấm thập phân, ví dụ 1.5)');
    }
    const num = Number(trimmed);
    return fitsFloat(type, num) ? ok(num) : fail(outsideType(type, trimmed));
  }
  return fail(`Kiểu không hỗ trợ: ${type}`);
}

function parseArray(type, text, expected) {
  const element = canonicalType(type).slice(0, -2);
  const wanted = `Cần mảng dạng JSON, ví dụ ${example(type)}`;
  let list;
  try {
    list = parseJson(text);
  } catch {
    return fail(wanted);
  }
  if (!Array.isArray(list)) return fail(wanted);
  // "1.0" or "1e3" would be rounded silently once parsed, so refuse them for integers.
  if (info(element)?.kind === 'int' && /\d[.eE]/.test(text)) {
    return fail('Mảng số nguyên chỉ nhận số nguyên (không dùng dấu chấm thập phân hoặc e)');
  }
  for (const [i, item] of list.entries()) {
    const error = elementError(element, item, expected);
    if (error) return fail(`Phần tử thứ ${i + 1}: ${error}`);
  }
  return ok(list);
}

function example(type) {
  if (type === 'string[]') return '["a", "b"]';
  return isFloatBase(type) ? '[1.5, 2]' : '[1, 2, 3]';
}

function valueToText(type, value) {
  if (value === undefined) return '';
  if (type === 'string' || type === 'char') {
    if (value === null) return '';
    return typeof value === 'string' ? value : toJson(value);
  }
  if (isNumericType(type) && NON_FINITE.includes(value)) return value;
  return value === null ? '' : toJson(value);
}

/**
 * Input widget for one value of `type`.
 * Returns {el, control, read()} where read() -> {ok, value} | {ok:false, error}.
 * `range` ({min, max}) only produces a hint: testing outside the contract range is
 * legitimate. The range of the type itself is enforced.
 */
export function valueInput(type, initial, { range, label, onchange, expected = false } = {}) {
  let control;
  const text = valueToText(type, initial);
  const attrs = { 'aria-label': label, spellcheck: 'false', autocomplete: 'off' };
  if (type === 'bool') {
    control = select([['', '— chọn —'], ['true', 'true'], ['false', 'false']], text, attrs);
  } else if (isArrayType(type)) {
    const limits = rangeText(type) ? ` (mỗi phần tử ${rangeText(type)})` : '';
    control = h('textarea', { ...attrs, class: 'mono', rows: 2, placeholder: `Mảng JSON, ví dụ ${example(type)}${limits}`, value: text });
  } else if (type === 'string') {
    control = h('textarea', { ...attrs, class: 'mono', rows: 1, placeholder: 'Chuỗi (không cần dấu ngoặc kép; để trống = "")', value: text });
  } else if (type === 'char') {
    control = h('input', { ...attrs, class: 'mono', type: 'text', maxlength: 2, placeholder: '1 ký tự', value: text });
  } else {
    const kind = isFloatBase(type) ? 'Số thực' : 'Số nguyên';
    control = h('input', { ...attrs, class: 'mono', type: 'text', inputmode: 'decimal', placeholder: `${kind} ${rangeText(type)}`.trim(), value: text });
  }
  const note = h('span', { class: 'input-note' });
  // A textarea turns CR / CRLF into LF; keep the stored string untouched until the user edits it.
  const kept = type === 'string' && typeof initial === 'string' && initial.includes('\r') ? initial : null;
  const read = () => (kept !== null && control.value === kept.replace(/\r\n?/g, '\n')
    ? ok(kept) : parseValue(type, control.value, { expected }));
  const refresh = (showError) => {
    const result = read();
    note.className = 'input-note';
    note.textContent = '';
    control.removeAttribute('aria-invalid');
    if (!result.ok) {
      if (!showError) return;
      note.textContent = result.error;
      note.classList.add('is-error');
      control.setAttribute('aria-invalid', 'true');
    } else if (range && outOfRange(range, result.value)) {
      note.textContent = `Ngoài khoảng contract ${contractRange(type, range)}`;
      note.classList.add('is-warn');
    }
  };
  control.addEventListener('input', () => { refresh(control.value !== ''); onchange?.(); });
  // A stored value that no longer fits (for example after a type change) is flagged at once.
  refresh(text !== '');
  return {
    el: h('div', { class: 'value-input' }, control, note),
    control,
    read() { refresh(true); return read(); },
  };
}

/** "[0, 100]" for a parameter's min / max, with the 64-bit limits written exactly. */
export const contractRange = (type, { min, max }) =>
  `[${boundText(type, min) || '−∞'}, ${boundText(type, max) || '+∞'}]`;

export function outOfRange({ min, max }, value) {
  if (typeof value !== 'number' && typeof value !== 'bigint') return false;
  return (min !== null && min !== undefined && value < min)
    || (max !== null && max !== undefined && value > max);
}
