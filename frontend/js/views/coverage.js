// Code coverage of one submission (docs/COVERAGE_DESIGN.md §4, §9): figures, highlighted
// source and what each test case contributes.
import { api } from '../api.js';
import { h, replace, select, alert, errorAlert } from '../ui.js';

const CONTEXT = 3; // lines kept around an uncovered line in "only uncovered" mode

const CASE_STATES = { measured: 'đã đo', partial: 'đo một phần', not_measured: 'không đo được' };
const REPORT_STATES = {
  measured: ['Đã đo', 'status status-PASS'],
  partial: ['Đo một phần', 'status status-BLOCKED'],
  unavailable: ['Không đo được', 'status status-FAIL'],
};
const MARKS = {
  full: ['✓', 'đã phủ'],
  none: ['✗', 'chưa phủ'],
  part: ['◐', 'đã chạy nhưng thiếu nhánh'],
};

/** "81,3 %", rounded down so that 99.96 % never reads as 100 %; "—" when there is nothing. */
function percent(covered, total) {
  if (!total) return '—';
  return `${(Math.floor((covered * 1000) / total) / 10).toLocaleString('vi-VN')} %`;
}

/** Rows appended to the CSV export: the figures as shown on screen. */
export function coverageCsvRows(report) {
  const title = ['Độ phủ mã nguồn (coverage)'];
  if (report.status === 'not_measured') {
    return [[], title, [report.message ? `Không đo được: ${report.message}` : 'Lần nộp này không đo độ phủ']];
  }
  const state = REPORT_STATES[report.status]?.[0] || report.status;
  const partial = report.status === 'partial' ? ' (cận dưới: độ phủ thực tế có thể cao hơn)' : '';
  return [[], title,
    ['Trạng thái đo', `${state}${partial}`],
    ['Chỉ số', 'Tỷ lệ', 'Đã phủ', 'Tổng'],
    ['Phủ câu lệnh (theo dòng)', percent(report.lines_covered, report.lines_total), report.lines_covered, report.lines_total],
    ['Phủ nhánh', percent(report.branches_covered, report.branches_total), report.branches_covered, report.branches_total]];
}

/** Section placed under a run report. Loads by itself; errors stay inside it. */
export function coverageSection(submission) {
  const body = h('div', { class: 'stack' }, h('div', { class: 'loading' }, 'Đang tải độ phủ…'));
  const section = h('div', { class: 'coverage stack' }, h('h3', null, 'Độ phủ mã nguồn (coverage)'), body);
  load(submission, body);
  return section;
}

async function load(submission, body) {
  try {
    const report = await api.getCoverage(submission.id);
    if (report.status === 'not_measured') {
      replace(body, report.message
        ? alert('warn', 'Không đo được độ phủ', [report.message])
        : h('p', { class: 'muted' }, 'Lần nộp này không đo độ phủ.'));
      return;
    }
    const source = submission.source_code ?? (await api.getSubmission(submission.id)).source_code ?? '';
    replace(body, coverageBody(report, source));
  } catch (err) {
    replace(body, err.status === 404
      ? h('p', { class: 'muted' }, 'Không có dữ liệu độ phủ cho lần nộp này.') : errorAlert(err));
  }
}

function figure(label, covered, total, emptyNote) {
  return h('div', { class: 'stat' },
    h('b', null, percent(covered, total)),
    h('span', null, label),
    h('div', { class: 'small muted' }, total ? `${covered}/${total}` : emptyNote));
}

function coverageBody(report, source) {
  const [stateText, stateClass] = REPORT_STATES[report.status] || [report.status, 'status status-NOT_RUN'];
  const incomplete = report.cases.filter((c) => c.state !== 'measured');
  const reasons = [
    ...(report.message ? [report.message] : []),
    ...incomplete.map((c) => `${c.code}: ${CASE_STATES[c.state] || c.state}${c.reason ? ` — ${c.reason}` : ''}`),
  ];
  return h('div', { class: 'stack' },
    h('div', { class: 'actions' }, h('span', { class: stateClass }, stateText),
      h('span', { class: 'muted small' }, report.tool || '')),
    report.status === 'partial'
      ? alert('warn', 'Số liệu là cận dưới: độ phủ thực tế có thể cao hơn', reasons) : null,
    report.status === 'unavailable'
      ? alert('error', 'Không đo được độ phủ (kết quả PASS / FAIL không bị ảnh hưởng)', reasons) : null,
    report.status === 'unavailable' && !report.lines.length ? null : [
      h('div', { class: 'stats' },
        figure('Phủ câu lệnh (theo dòng)', report.lines_covered, report.lines_total, 'không có dòng thực thi'),
        figure('Phủ nhánh', report.branches_covered, report.branches_total, 'không có nhánh')),
      help(),
      sourceView(report, source),
      contributions(report),
    ]);
}

const help = () => h('details', null,
  h('summary', null, 'Cách hiểu các con số'),
  h('ul', { class: 'small muted' }, [
    'Độ phủ câu lệnh (statement coverage) tính theo dòng: số dòng thực thi đã chạy ÷ số dòng thực thi của file nộp. Nhiều câu lệnh trên một dòng tính một lần; một câu lệnh trải nhiều dòng tính mỗi dòng một lần.',
    'Độ phủ nhánh (branch coverage): số kết quả nhánh đã đi ÷ tổng số kết quả nhánh. Điều kiện đơn có hai (đúng / sai), vòng lặp có hai (vào / thoát), mỗi case của switch là một.',
    'Mỗi toán hạng của and / or (&& / ||) là một nhánh riêng, nên chặt hơn decision coverage. Đây KHÔNG phải MC/DC.',
    'Chỉ tính nhánh có điều kiện, nên 100 % nhánh chưa chứng minh 100 % câu lệnh. Code không có điều kiện hiện "—".',
    'Python: dòng def và dòng ngoài hàm được tính là đã phủ khi module được import, kể cả hàm không test case nào gọi. assert, except và biểu thức logic ngoài điều kiện không phải nhánh.',
    'C/C++: biên dịch không tối ưu; code bị tiền xử lý loại bỏ và template không dùng không được tính; đối tượng tạm của C++ trong điều kiện có thể thêm nhánh.',
    'Số liệu Python và C/C++ của "cùng" một thuật toán không so sánh được với nhau.',
    '100 % coverage không chứng minh code đúng, cũng không chứng minh đã đáp ứng yêu cầu.',
  ].map((text) => h('li', null, text))));

function sourceView(report, source) {
  const text = source.split(/\r\n|\r|\n/);
  if (text.length > 1 && text[text.length - 1] === '') text.pop();
  const byLine = new Map(report.lines.map((l) => [l.line, l]));
  const holder = h('div', { class: 'source-wrap' });
  const caseSelect = select(
    [['', 'Tất cả test case'], ...report.cases.map((c, i) => [String(i),
      `${c.code.length > 60 ? `${c.code.slice(0, 59)}…` : c.code}${c.state === 'measured' ? '' : ` (${CASE_STATES[c.state] || c.state})`}`])],
    '', { 'aria-label': 'Xem độ phủ theo test case', onchange: () => draw() });
  const onlyMissed = h('input', { type: 'checkbox', onchange: () => draw() });

  // Coverage of one line for everything, or for the chosen test case only.
  function stateOf(info, chosen) {
    if (!info) return null;
    const covered = chosen ? chosen.lines.has(info.line) : info.tests > 0;
    const outcomes = info.branches || [];
    const taken = outcomes.filter((b) => (chosen ? chosen.branches.has(b.id) : b.tests > 0)).length;
    const kind = !covered ? 'none' : taken < outcomes.length ? 'part' : 'full';
    return { kind, tests: chosen ? (covered ? 1 : 0) : info.tests, taken, total: outcomes.length };
  }

  function draw() {
    const picked = caseSelect.value === '' ? null : report.cases[Number(caseSelect.value)];
    const chosen = picked && { lines: new Set(picked.lines), branches: new Set(picked.branches) };
    const states = text.map((_, i) => stateOf(byLine.get(i + 1), chosen));
    let visible = null;
    if (onlyMissed.checked) {
      visible = new Set();
      states.forEach((state, i) => {
        if (!state || state.kind === 'full') return;
        for (let j = Math.max(0, i - CONTEXT); j <= Math.min(text.length - 1, i + CONTEXT); j += 1) visible.add(j);
      });
      if (!visible.size) {
        replace(holder, h('p', { class: 'muted' }, 'Không có dòng nào chưa phủ.'));
        return;
      }
    }
    const rows = [];
    let skipped = false;
    text.forEach((line, i) => {
      if (visible && !visible.has(i)) {
        skipped = true;
        return;
      }
      if (skipped) rows.push(h('tr', { class: 'gap' }, h('td', { colspan: 5 }, '⋯')));
      skipped = false;
      const state = states[i];
      const [symbol, meaning] = state ? MARKS[state.kind] : ['', 'không phải dòng thực thi'];
      const branches = state?.total ? `${state.taken}/${state.total}` : '';
      const title = state ? `Dòng ${i + 1}: ${meaning}${branches ? ` · nhánh ${branches}` : ''}` : null;
      rows.push(h('tr', { class: state ? `cov-${state.kind}` : null, title },
        h('td', { class: 'num' }, i + 1),
        h('td', { class: 'mark', 'aria-label': meaning }, symbol),
        h('td', { class: 'num' }, state && !chosen ? state.tests : ''),
        h('td', { class: 'num' }, branches),
        h('td', { class: 'code' }, line)));
    });
    if (skipped) rows.push(h('tr', { class: 'gap' }, h('td', { colspan: 5 }, '⋯')));
    replace(holder, h('table', { class: 'source' },
      h('thead', null, h('tr', null, ['Dòng', '', 'Số TC', 'Nhánh', 'Mã nguồn'].map((t) => h('th', null, t)))),
      h('tbody', null, rows)));
  }
  draw();

  return h('div', { class: 'stack' },
    h('div', { class: 'toolbar' }, caseSelect,
      h('label', { class: 'check' }, onlyMissed, 'Chỉ hiện dòng chưa phủ'),
      h('span', { class: 'muted small' }, '✓ đã phủ · ◐ thiếu nhánh · ✗ chưa phủ')),
    holder);
}

function contributions(report) {
  if (!report.cases.length) return null;
  const list = (numbers) => (numbers.length > 12 ? `${numbers.slice(0, 12).join(', ')}, … (${numbers.length} dòng)` : numbers.join(', '));
  return h('div', { class: 'stack' },
    h('h3', null, 'Đóng góp của từng test case'),
    h('div', { class: 'table-wrap' }, h('table', null,
      h('thead', null, h('tr', null, ['Mã', 'Trạng thái đo', 'Số dòng', 'Số nhánh', 'Dòng chỉ test case này phủ'].map((t) => h('th', null, t)))),
      h('tbody', null, report.cases.map((c) => h('tr', null,
        h('td', { class: 'mono' }, h('div', { class: 'tc-code' }, c.code)),
        h('td', null, c.state === 'measured' ? CASE_STATES.measured : [
          h('span', { class: `status ${c.state === 'partial' ? 'status-BLOCKED' : 'status-NOT_RUN'}` },
            CASE_STATES[c.state] || c.state),
          c.reason ? ` ${c.reason}` : null]),
        h('td', null, c.state === 'not_measured' ? '—' : c.lines.length),
        h('td', null, c.state === 'not_measured' ? '—' : c.branches.length),
        h('td', { class: 'mono small' }, list(c.unique_lines) || '—')))))));
}
