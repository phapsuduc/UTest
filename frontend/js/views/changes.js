// Plain-language list of what someone else changed, for the conflict dialogs.
import { formatValue, formatExpected, LANGUAGES, TECHNIQUES, PRIORITIES } from '../ui.js';
import { boundText } from '../types.js';

const ROLES = [['approved_by_tester', 'Tester'], ['approved_by_dev', 'Dev']];

function short(value) {
  const text = value === '' || value === null || value === undefined ? '(trống)' : String(value);
  return text.length > 120 ? `${text.slice(0, 117)}…` : text;
}

function diff(lines, label, before, after) {
  if ((before ?? '') !== (after ?? '')) lines.push(`${label}: ${short(before)} → ${short(after)}`);
}

const byName = (items) => new Map((items || []).map((item) => [item.name, item]));

function functionChanges(lines, before, after) {
  const where = `Hàm ${after.name}`;
  diff(lines, `${where} — mô tả`, before.description, after.description);
  diff(lines, `${where} — kiểu trả về`, before.returns.type, after.returns.type);
  diff(lines, `${where} — mô tả giá trị trả về`, before.returns.description, after.returns.description);
  diff(lines, `${where} — kiểu C của giá trị trả về`, before.returns.c_type, after.returns.c_type);
  const old = byName(before.params);
  const now = byName(after.params);
  for (const name of old.keys()) if (!now.has(name)) lines.push(`${where}: xóa tham số ${name}`);
  for (const [name, p] of now) {
    const was = old.get(name);
    if (!was) {
      lines.push(`${where}: thêm tham số ${p.type} ${name}`);
      continue;
    }
    const label = `${where}, tham số ${name}`;
    diff(lines, `${label} — kiểu`, was.type, p.type);
    diff(lines, `${label} — min`, boundText(was.type, was.min), boundText(p.type, p.min));
    diff(lines, `${label} — max`, boundText(was.type, was.max), boundText(p.type, p.max));
    diff(lines, `${label} — mô tả`, was.description, p.description);
    diff(lines, `${label} — chiều`, was.direction || 'in', p.direction || 'in');
    diff(lines, `${label} — kiểu C`, was.c_type, p.c_type);
  }
  const order = (map, other) => [...map.keys()].filter((n) => other.has(n)).join(', ');
  diff(lines, `${where} — thứ tự tham số`, order(old, now), order(now, old));
}

export function contractChanges(before, after) {
  const lines = [];
  if (before.status !== after.status && after.status === 'locked') lines.push('Contract đã được chốt (locked)');
  diff(lines, 'Tên module', before.module, after.module);
  const languages = (c) => Object.keys(LANGUAGES).filter((l) => c.languages.includes(l)).map((l) => LANGUAGES[l]).join(', ');
  diff(lines, 'Ngôn ngữ', languages(before), languages(after));
  if ((before.stubs || '') !== (after.stubs || '')) lines.push('Stub C/C++ đã thay đổi');
  const old = byName(before.functions);
  const now = byName(after.functions);
  for (const name of old.keys()) if (!now.has(name)) lines.push(`Xóa hàm ${name}`);
  for (const [name, fn] of now) {
    if (old.has(name)) functionChanges(lines, old.get(name), fn);
    else lines.push(`Thêm hàm ${name}(${(fn.params || []).map((p) => `${p.type} ${p.name}`).join(', ')}) → ${fn.returns.type}`);
  }
  for (const [key, who] of ROLES) {
    const by = after[`${who.toLowerCase()}_approver_name`];
    if (!before[key] && after[key]) lines.push(`${who} đã duyệt${by ? ` (${by})` : ''}`);
    if (before[key] && !after[key]) lines.push(`Lượt duyệt của ${who} đã bị xóa`);
  }
  return lines;
}

export function testCaseChanges(before, after) {
  const lines = [];
  const inputs = (tc) => (tc.inputs || []).map(formatValue).join(', ');
  const compare = (tc) => (tc.compare?.mode === 'float' ? `sai số tuyệt đối ${tc.compare.tolerance}` : 'bằng chính xác');
  diff(lines, 'Mã', before.code, after.code);
  diff(lines, 'Tiêu đề', before.title, after.title);
  diff(lines, 'Mã yêu cầu', before.requirement_id, after.requirement_id);
  diff(lines, 'Kỹ thuật', TECHNIQUES[before.technique], TECHNIQUES[after.technique]);
  diff(lines, 'Độ ưu tiên', PRIORITIES[before.priority], PRIORITIES[after.priority]);
  diff(lines, 'Điều kiện tiên quyết', before.preconditions, after.preconditions);
  diff(lines, 'Các bước', before.steps, after.steps);
  diff(lines, 'Hậu điều kiện', before.postconditions, after.postconditions);
  diff(lines, 'Hàm', before.function, after.function);
  diff(lines, 'Input', inputs(before), inputs(after));
  diff(lines, 'Expected', formatExpected(before.expected), formatExpected(after.expected));
  diff(lines, 'Cách so sánh', compare(before), compare(after));
  if (Boolean(before.needs_review) !== Boolean(after.needs_review)) {
    lines.push(after.needs_review ? 'Được đánh dấu "cần xem lại"' : 'Đã được xác nhận là đã xem');
  }
  return lines;
}
