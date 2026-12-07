// Display of a submission's run report, shared by the "submit" and "report" screens.
import { h, alert, statusBadge, formatValue, formatExpected } from '../ui.js';

const STATUSES = ['PASS', 'FAIL', 'BLOCKED', 'NOT_RUN'];

export const newestFirst = (submissions) => [...submissions].sort((a, b) => b.id - a.id);

export function summaryOf(submission) {
  if (submission.summary) return submission.summary;
  const out = Object.fromEntries(STATUSES.map((s) => [s, 0]));
  for (const r of submission.report?.results || []) out[r.status] += 1;
  return out;
}

export function statCards(summary) {
  const total = STATUSES.reduce((sum, s) => sum + (summary[s] || 0), 0);
  const card = (value, label, status) =>
    h('div', { class: `stat${status ? ` status-${status}` : ''}` }, h('b', null, value), h('span', null, label));
  return h('div', { class: 'stats' },
    card(total, 'Tổng test case'),
    STATUSES.map((s) => card(summary[s] || 0, s, s)),
    card(total ? `${Math.round(((summary.PASS || 0) / total) * 1000) / 10}%` : '—', 'Tỷ lệ PASS'));
}

/**
 * What was executed: the snapshot stored with the result. Results saved before snapshots
 * existed fall back to the test case as it is now (`snapshot: false`).
 */
function executedOf(result, testCase) {
  const stored = Boolean(result.function) && Boolean(result.expected);
  const source = stored ? result : testCase;
  if (!source) return null;
  return {
    snapshot: stored,
    function: source.function,
    inputs: source.inputs || [],
    expected: source.expected,
    compare: source.compare,
  };
}

/**
 * Pair every result with the current test case (by id, then by code; for title and other
 * documentation) and with what was actually run.
 */
export function joinResults(report, testCases) {
  const byId = new Map(testCases.map((t) => [t.id, t]));
  const byCode = new Map(testCases.map((t) => [t.code, t]));
  return (report?.results || []).map((result) => {
    const testCase = byId.get(result.test_case_id) || byCode.get(result.code) || null;
    return { result, testCase, executed: executedOf(result, testCase) };
  });
}

/** A run that crashed, timed out or never started has no return value to show. */
export function actualText({ status, actual, message }, executed) {
  if (actual !== null && actual !== undefined) return formatValue(actual);
  if (status === 'PASS' && executed?.expected?.kind === 'error') return '—';
  const returned = (status === 'PASS' && !message) || String(message).startsWith('Wrong answer');
  return returned ? 'null' : '—';
}

const callText = (executed) =>
  (executed ? `${executed.function}(${executed.inputs.map(formatValue).join(', ')})` : '—');

export function compareText(executed) {
  if (!executed || executed.expected?.kind === 'error') return '';
  return executed.compare?.mode === 'float'
    ? `sai số tuyệt đối ${executed.compare.tolerance}` : 'bằng chính xác';
}

/** The "Runtime error at import: ..." message of a run whose module failed to load, or null. */
const importFailure = (report) => report.results
  ?.find((r) => String(r.message).startsWith('Runtime error at import'))?.message || null;

const outputTitle = (report) =>
  (importFailure(report) ? 'Chi tiết lỗi khi nạp code' : 'Thông báo khi kiểm tra / biên dịch code');

/** Compile / import / contract problems of a run as {title, lines, output}; empty when it ran. */
export function runProblems(report) {
  const out = [];
  if (!report) return out;
  if (report.contract_ok === false) {
    out.push({
      title: 'Code không khớp contract — các test case bị BLOCKED',
      lines: report.contract_errors?.length ? report.contract_errors : ['Máy chủ không gửi chi tiết.'],
    });
  }
  if (report.compile_ok === false) {
    // `compile_ok` means "compiled and loaded": the result message tells which step failed.
    const atImport = importFailure(report);
    out.push(atImport
      ? { title: 'Code lỗi ngay khi nạp (import) — các test case bị BLOCKED', lines: [atImport] }
      : { title: 'Lỗi biên dịch — các test case bị BLOCKED', lines: [] });
  }
  if (out.length && report.compile_output?.trim()) {
    out.push({ title: outputTitle(report), lines: [], output: report.compile_output });
  }
  return out;
}

function blockers(report) {
  const out = runProblems(report).filter((p) => !p.output).map((p) => alert('error', p.title, p.lines));
  if (report.contract_ok !== false && report.contract_errors?.length) {
    out.push(alert('warn', 'Cảnh báo về contract', report.contract_errors));
  }
  if (report.compile_output?.trim()) {
    out.push(h('details', { open: report.compile_ok === false || report.contract_ok === false },
      h('summary', null, outputTitle(report)),
      h('pre', { class: 'output' }, report.compile_output)));
  }
  return out;
}

export const reviewBadge = () => h('span', { class: 'badge badge-warn' }, '⚠ Cần xem lại');

function resultRow({ result, testCase, executed }) {
  const old = executed && !executed.snapshot;
  return h('tr', null,
    h('td', { class: 'mono' }, h('div', { class: 'tc-code' }, result.code),
      testCase?.needs_review ? h('div', null, reviewBadge()) : null),
    h('td', null, testCase?.title || h('span', { class: 'muted' }, '(test case không còn)')),
    h('td', null, statusBadge(result.status)),
    h('td', null, h('span', { class: 'value' }, callText(executed)),
      old ? h('span', { class: 'input-note is-warn' }, '⚠ Không có bản chụp: theo test case hiện tại') : null),
    h('td', null, h('span', { class: 'value' }, executed ? formatExpected(executed.expected) : '—'),
      h('span', { class: 'muted small' }, compareText(executed))),
    h('td', null, h('span', { class: 'value' }, actualText(result, executed))),
    h('td', null, h('div', { class: 'message small' }, result.message || '')),
    h('td', { class: 'nowrap small' }, result.status === 'BLOCKED' || result.status === 'NOT_RUN'
      ? '—' : `${Number(result.time_ms || 0).toFixed(1)} ms`));
}

export function reportBody(report, testCases) {
  const rows = joinResults(report, testCases);
  const old = rows.some((r) => r.executed && !r.executed.snapshot);
  return h('div', { class: 'stack' },
    blockers(report),
    rows.length === 0
      ? h('p', { class: 'muted' }, 'Lần chạy này không có kết quả test case nào.')
      : h('div', { class: 'table-wrap' }, h('table', { class: 'results-table' },
        h('thead', null, h('tr', null,
          ['Mã', 'Tiêu đề', 'Trạng thái', 'Lời gọi', 'Expected', 'Actual', 'Thông báo', 'Thời gian'].map((t) => h('th', null, t)))),
        h('tbody', null, rows.map(resultRow)))),
    rows.length ? h('p', { class: 'muted small' },
      'Lời gọi, Expected và cách so sánh là bản chụp lúc chạy; Tiêu đề và dấu "cần xem lại" theo test case hiện tại.'
      + (old ? ' Dòng có ⚠ thuộc lần chạy cũ không lưu bản chụp, test case có thể đã sửa sau đó.' : '')) : null);
}
