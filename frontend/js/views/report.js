// Screen 5: result summary, traceability matrix and CSV export.
import { api } from '../api.js';
import {
  h, replace, select, alert, errorAlert, busy, download, toast, emptyState, contractHeader, statusBadge,
  formatDate, formatValue, formatExpected, LANGUAGES, TECHNIQUES, PRIORITIES,
} from '../ui.js';
import {
  newestFirst, summaryOf, statCards, reportBody, joinResults, actualText, compareText,
  runProblems, reviewBadge,
} from './results.js';
import { can } from '../session.js';
import { coverageSection, coverageCsvRows } from './coverage.js';
import { toCsv, defaultSeparator } from '../csv.js';
import { excelReportButton } from '../excel.js';

export async function reportView(root, [contractId]) {
  const [contract, testCases, submissions, trace] = await Promise.all([
    api.getContract(contractId), api.listTestCases(contractId),
    api.listSubmissions(contractId), api.traceability(contractId),
  ]);
  const list = newestFirst(submissions);

  replace(root,
    contractHeader(contract, 'report'),
    await resultSection(contract, testCases, list),
    traceSection(contract, trace, testCases));
}

async function resultSection(contract, testCases, list) {
  if (!list.length) {
    return h('section', { class: 'card' },
      h('h2', null, 'Kết quả'),
      emptyState('Chưa có lần chạy nào.',
        can('dev') ? h('a', { class: 'btn btn-primary', href: `#/contracts/${contract.id}/submit` }, 'Nộp code') : null));
  }
  const body = h('div', { class: 'stack' });
  let current = null;
  let wanted = 0;

  const separator = select([[',', 'Dấu phẩy ( , )'], [';', 'Chấm phẩy ( ; )']], defaultSeparator(),
    { 'aria-label': 'Dấu phân cách CSV' });
  const exportButton = h('button', {
    type: 'button', class: 'btn btn-primary', disabled: true,
    onclick: async () => {
      const submission = current;
      if (!submission) return;
      await busy(exportButton, csvErrors, async () => {
        // The results are exported even when the coverage figures cannot be loaded.
        const coverage = await api.getCoverage(submission.id).catch(() => null);
        exportCsv(contract, submission, testCases, separator.value,
          coverage ? coverageCsvRows(coverage) : [[], ['Độ phủ mã nguồn (coverage): không tải được dữ liệu']]);
        toast('Đã xuất file CSV');
      });
    },
  }, '⬇ Xuất CSV');
  const csvErrors = h('div');
  const excelButton = excelReportButton(() => current?.id, { disabled: true });

  async function show(id) {
    const mine = ++wanted;
    current = null;
    exportButton.disabled = true;
    excelButton.disabled = true;
    replace(body, h('div', { class: 'loading' }, 'Đang tải…'));
    try {
      const submission = await api.getSubmission(id);
      if (mine !== wanted) return;
      current = submission;
      exportButton.disabled = !submission.report?.results?.length && !runProblems(submission.report).length;
      excelButton.disabled = false;
      replace(body, statCards(summaryOf(submission)),
        submission.report ? [reportBody(submission.report, testCases), coverageSection(submission)] : null);
    } catch (err) {
      if (mine === wanted) replace(body, errorAlert(err));
    }
  }

  const picker = select(
    list.map((s, i) => [String(s.id), `#${s.id} · ${s.filename} · ${LANGUAGES[s.language] || s.language} · ${formatDate(s.created_at)}`
      + `${s.submitted_by_name ? ` · ${s.submitted_by_name}` : ''}${i === 0 ? ' (mới nhất)' : ''}`]),
    String(list[0].id), { 'aria-label': 'Chọn lần chạy', onchange: (e) => show(e.target.value) });

  await show(list[0].id);

  return h('section', { class: 'card' },
    h('div', { class: 'card-head' },
      h('h2', null, 'Kết quả'),
      h('div', { class: 'actions toolbar' }, picker, separator, exportButton, excelButton)),
    csvErrors,
    body);
}

function exportCsv(contract, submission, testCases, separator, extraRows = []) {
  const header = ['Mã test case', 'Tiêu đề', 'Mã yêu cầu', 'Hàm', 'Kỹ thuật', 'Ưu tiên', 'Input', 'Expected',
    'Actual', 'Trạng thái', 'Thông báo', 'Thời gian (ms)', 'Ngôn ngữ', 'File', 'Phiên bản contract', 'Thời điểm chạy',
    'Cách so sánh', 'Nguồn dữ liệu test', 'Cần xem lại', 'Người nộp'];
  const rows = joinResults(submission.report, testCases).map(({ result, testCase: tc, executed }) => [
    result.code,
    tc?.title ?? '',
    tc?.requirement_id ?? '',
    executed?.function ?? '',
    tc ? TECHNIQUES[tc.technique] || tc.technique : '',
    tc ? PRIORITIES[tc.priority] || tc.priority : '',
    executed ? executed.inputs.map(formatValue).join(', ') : '',
    executed ? formatExpected(executed.expected) : '',
    actualText(result, executed),
    result.status,
    result.message || '',
    Number((result.time_ms || 0).toFixed(1)),
    LANGUAGES[submission.language] || submission.language,
    submission.filename,
    submission.contract_version,
    formatDate(submission.created_at),
    compareText(executed),
    !executed ? '' : executed.snapshot ? 'Bản chụp lúc chạy' : 'Test case hiện tại (lần chạy cũ không lưu bản chụp)',
    tc?.needs_review ? 'Có' : '',
    submission.submitted_by_name || '',
  ]);
  // Contract / compile problems follow the table, so a BLOCKED export explains itself.
  const problems = runProblems(submission.report).flatMap((p) => [
    [],
    [p.title],
    ...p.lines.map((line) => [line]),
    // Excel cuts a cell off at 32767 characters.
    ...(p.output ? [[p.output.length > 32000 ? `${p.output.slice(0, 32000)}
… (đã cắt bớt)` : p.output]] : []),
  ]);
  const text = toCsv([header, ...rows, ...problems, ...extraRows], separator);
  download(new Blob([text], { type: 'text/csv;charset=utf-8' }),
    `ket_qua_${contract.module}_v${submission.contract_version}_lan${submission.id}.csv`);
}

function traceSection(contract, trace, testCases) {
  const cases = new Map(testCases.map((t) => [t.code, t]));
  const rows = [...trace].sort((a, b) =>
    // Cases without a requirement go last.
    !a.requirement_id - !b.requirement_id
    || String(a.requirement_id).localeCompare(String(b.requirement_id), undefined, { numeric: true }));
  // One column per language of the contract, each showing that language's latest submission.
  const languages = Object.keys(LANGUAGES).filter((l) =>
    contract.languages.includes(l) || rows.some((row) => row.by_language?.[l]));
  const heading = (language) => {
    const run = rows.map((row) => row.by_language?.[language]).find(Boolean);
    return h('th', null, LANGUAGES[language],
      h('div', { class: 'small' }, run ? `lần nộp #${run.submission_id}` : 'chưa nộp'));
  };
  // The server's totals only cover the languages that were submitted: say which are missing.
  const missing = languages.filter((l) => contract.languages.includes(l) && !rows.some((row) => row.by_language?.[l]));
  const submitted = contract.languages.length - missing.length;
  return h('section', { class: 'card' },
    h('div', { class: 'card-head' },
      h('h2', null, 'Ma trận truy vết (requirement → test case → trạng thái)'),
      h('span', { class: 'muted small' },
        'Lần nộp mới nhất của từng ngôn ngữ · test case sửa sau lần chạy tính là NOT_RUN · tổng hợp lấy trạng thái xấu nhất')),
    rows.length && missing.length && submitted
      ? alert('warn', `Chưa nộp: ${missing.map((l) => LANGUAGES[l]).join(', ')}`,
        ['Cột tổng hợp chỉ tính các ngôn ngữ đã nộp, nên PASS chưa có nghĩa là đạt cho mọi ngôn ngữ của contract.']) : null,
    rows.length === 0 ? emptyState('Chưa có test case để truy vết.')
      : h('div', { class: 'table-wrap' }, h('table', { class: 'trace-table' },
        h('thead', null, h('tr', null,
          h('th', null, 'Yêu cầu'), h('th', null, 'Test case'),
          languages.map(heading),
          h('th', null, 'Tổng test case'), h('th', null, 'Tổng yêu cầu'))),
        h('tbody', null, rows.flatMap((row) => {
          const codes = row.test_cases || [];
          const requirement = row.requirement_id
            ? h('strong', null, row.requirement_id) : h('span', { class: 'muted' }, '(chưa gắn yêu cầu)');
          const span = Math.max(codes.length, 1);
          const badge = (status) => statusBadge(status || 'NOT_RUN');
          return (codes.length ? codes : [null]).map((code, i) => {
            const testCase = cases.get(code);
            return h('tr', null,
              i === 0 ? h('td', { rowspan: span }, requirement) : null,
              h('td', null, code ? [
                h('div', { class: 'mono tc-code' }, code),
                testCase ? h('span', { class: 'muted' }, ` — ${testCase.title} `) : null,
                testCase?.needs_review ? reviewBadge() : null,
              ] : '—'),
              languages.map((language) =>
                h('td', null, code ? badge(row.by_language?.[language]?.latest_status?.[code]) : '—')),
              h('td', null, code ? badge(row.latest_status?.[code]) : '—'),
              i === 0 ? h('td', { rowspan: span }, badge(row.status),
                missing.length && submitted
                  ? h('div', { class: 'small input-note is-warn' }, `mới ${submitted}/${contract.languages.length} ngôn ngữ`) : null) : null);
          });
        })))));
}
