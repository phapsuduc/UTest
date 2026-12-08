// Screen 4: dev uploads code, the server runs every test case.
import { api } from '../api.js';
import {
  h, replace, select, field, alert, errorAlert, busy, toast, emptyState, contractHeader,
  summaryChips, formatDate, LANGUAGES, EXTENSIONS,
} from '../ui.js';
import { can } from '../session.js';
import { newestFirst, summaryOf, statCards, reportBody } from './results.js';
import { excelReportButton } from '../excel.js';
import { coverageSection } from './coverage.js';

export async function submitView(root, [contractId], ctx) {
  let [contract, testCases, submissions] = await Promise.all([
    api.getContract(contractId), api.listTestCases(contractId), api.listSubmissions(contractId),
  ]);
  const locked = contract.status === 'locked';
  let selectedId = null;
  let wanted = 0; // latest request for a result; older responses are ignored

  const errors = h('div');
  const resultBox = h('div');
  const historyBox = h('div', { class: 'stack' });

  const language = select(contract.languages.map((l) => [l, LANGUAGES[l] || l]), contract.languages[0], { disabled: !locked });
  const fileHint = h('span', { class: 'input-note is-warn' });
  const file = h('input', { type: 'file', disabled: !locked });
  // headers and other modules the code includes or calls (C/C++), placed next to it
  const extras = h('input', { type: 'file', multiple: true, accept: '.h,.hpp,.c,.cpp', disabled: !locked });
  // a whole project folder: sub-folders are kept, so "../Base/x.h" works
  const folder = h('input', { type: 'file', webkitdirectory: true, disabled: !locked });
  const skippedHint = h('span', { class: 'input-note is-warn' });
  const runButton = h('button', { type: 'button', class: 'btn btn-primary', disabled: true }, '▶ Nộp & chạy test');
  const coverage = h('input', { type: 'checkbox', checked: true, disabled: !locked });
  let running = false;

  const extensionOf = (name) => name.slice(name.lastIndexOf('.')).toLowerCase();
  // what of the chosen folder is sent: C/C++ files of the language, nothing in hidden folders
  function folderFiles() {
    const allowed = language.value === 'c' ? ['.h', '.c'] : ['.h', '.hpp', '.cpp'];
    const sent = [];
    const skipped = [];
    for (const f of folder.files) {
      const path = f.webkitRelativePath.split('/').slice(1);
      if (allowed.includes(extensionOf(f.name)) && !path.some((p) => p.startsWith('.'))) sent.push(f);
      else skipped.push(path.join('/'));
    }
    return { sent, skipped };
  }
  function checkFile() {
    const { skipped } = folderFiles();
    skippedHint.textContent = skipped.length
      ? `Bỏ qua ${skipped.length} file: ${skipped.slice(0, 20).join(', ')}${skipped.length > 20 ? '…' : ''}` : '';
    const chosen = file.files[0];
    const expected = EXTENSIONS[language.value];
    fileHint.textContent = chosen && extensionOf(chosen.name) !== expected
      ? `File "${chosen.name}" không có đuôi ${expected} của ngôn ngữ ${LANGUAGES[language.value]}.` : '';
    runButton.disabled = !locked || !chosen || running;
    file.setAttribute('accept', expected || '');
  }
  file.addEventListener('change', () => {
    const chosen = file.files[0];
    const match = chosen && contract.languages.find((l) => EXTENSIONS[l] === extensionOf(chosen.name));
    if (match) language.value = match;
    checkFile();
  });
  language.addEventListener('change', checkFile);
  folder.addEventListener('change', checkFile);

  runButton.addEventListener('click', async () => {
    running = true;
    const waiting = h('div', { class: 'card', role: 'status' },
      h('div', { class: 'loading' }, `Đang kiểm tra contract, build và chạy ${testCases.length} test case…`
        + (coverage.checked ? ' Sau đó chạy thêm một lượt để đo độ phủ (có thể lâu hơn).' : '')));
    wanted += 1;
    replace(resultBox, waiting);
    await busy(runButton, errors, async () => {
      let submission;
      try {
        submission = await api.submit(contract.id, file.files[0], language.value, coverage.checked,
          language.value === 'python' ? [] : [...extras.files, ...folderFiles().sent]);
      } catch (err) {
        replace(resultBox);
        throw err;
      }
      if (!ctx.isActive()) {
        toast(`Đã chạy xong lần nộp #${submission.id}`);
        return;
      }
      [testCases, submissions] = await Promise.all([api.listTestCases(contractId), api.listSubmissions(contractId)]);
      await show(submission.id, submission);
    });
    running = false;
    // The chosen file may have been edited on disk: the dev has to pick it again.
    file.value = '';
    extras.value = '';
    folder.value = '';
    checkFile();
    if (waiting.isConnected) replace(resultBox);
  });

  async function show(id, preloaded) {
    const mine = ++wanted;
    selectedId = id;
    drawHistory();
    const submission = preloaded?.report ? preloaded : await api.getSubmission(id);
    if (mine !== wanted) return;
    replace(resultBox, h('section', { class: 'card' },
      h('div', { class: 'card-head' },
        h('h2', null, `Kết quả lần nộp #${submission.id}`),
        h('span', { class: 'muted small' },
          [submission.filename, Object.keys(submission.extra_files || {}).length ? `+ ${Object.keys(submission.extra_files).join(', ')}` : null, LANGUAGES[submission.report?.language || submission.language], `contract v${submission.contract_version}`,
            formatDate(submission.created_at), submission.submitted_by_name && `người nộp: ${submission.submitted_by_name}`]
            .filter(Boolean).join(' · ')),
        h('div', { class: 'actions' }, excelReportButton(() => submission.id, { small: true }))),
      statCards(summaryOf(submission)),
      submission.report ? reportBody(submission.report, testCases) : alert('warn', 'Lần nộp này không có báo cáo'),
      submission.report ? coverageSection(submission) : null));
  }

  function drawHistory() {
    const list = newestFirst(submissions);
    replace(historyBox,
      h('h2', null, `Các lần nộp trước (${list.length})`),
      list.length === 0 ? emptyState('Chưa có lần nộp nào.')
        : h('div', { class: 'table-wrap' }, h('table', null,
          h('thead', null, h('tr', null, ['#', 'Thời điểm', 'Người nộp', 'File', 'Ngôn ngữ', 'Kết quả', ''].map((t) => h('th', null, t)))),
          h('tbody', null, list.map((s) => h('tr', { class: s.id === selectedId ? 'is-selected' : null },
            h('td', null, s.id),
            h('td', { class: 'nowrap' }, formatDate(s.created_at)),
            h('td', null, s.submitted_by_name || h('span', { class: 'muted' }, '—')),
            h('td', { class: 'mono' }, s.filename),
            h('td', null, LANGUAGES[s.language] || s.language),
            h('td', null, summaryChips(s.summary)),
            h('td', null, h('button', {
              type: 'button', class: 'btn btn-sm',
              onclick: (e) => busy(e.currentTarget, errors, async () => {
                await show(s.id);
                resultBox.scrollIntoView({ block: 'start' });
              }),
            }, 'Xem'))))))));
  }

  const pending = testCases.filter((t) => t.needs_review).length;
  replace(root,
    contractHeader(contract, 'submit'),
    locked ? null : alert('warn', 'Contract chưa chốt nên chưa chạy được', ['Tester và Dev cần duyệt contract ở tab "Contract".']),
    locked && !testCases.length ? alert('warn', 'Chưa có test case nào', ['Tester cần soạn test case trước khi chạy.']) : null,
    pending ? alert('warn', `Có ${pending} test case đang "cần xem lại"`, ['Nên kiểm tra ở tab "Test case" trước khi tin vào kết quả.']) : null,
    can('dev') ? h('section', { class: 'card' },
      h('h2', null, 'Nộp code'),
      h('div', { class: 'grid' },
        field('Ngôn ngữ', language),
        h('div', { class: 'field' }, field('File code', file, { hint: `Ví dụ: ${contract.module}${EXTENSIONS[contract.languages[0]] || ''}` }), fileHint),
        h('div', { class: 'field' }, h('span', { class: 'field-label' }, `${testCases.length} test case`), h('div', null, runButton))),
      contract.languages.some((l) => l !== 'python') ? field('File nộp kèm (C/C++, không bắt buộc)', extras, {
        hint: 'Các file .h và .c/.cpp khác mà code include hoặc gọi tới. Chọn từng file thì chúng được đặt chung một thư mục.',
      }) : null,
      contract.languages.some((l) => l !== 'python') ? h('div', { class: 'field' }, field('Chọn thư mục (C/C++, không bắt buộc)', folder, {
        hint: `Giữ nguyên thư mục con (ví dụ chọn "src" có Base/ và Application/). Vẫn chọn file đang test ở "File code"; nó được đặt vào chỗ của ${contract.module}.c/.cpp trong thư mục. Mã .c/.cpp trong thư mục Base không biên dịch, dùng stub thay.`,
      }), skippedHint) : null,
      h('label', { class: 'check' }, coverage, 'Đo độ phủ (statement + branch) — chạy thêm một lượt'),
      errors) : h('div', { class: 'stack' }, alert('info', 'Chỉ Dev được nộp code', ['Bạn vẫn xem được các lần nộp và kết quả.']), errors),
    resultBox,
    historyBox);
  checkFile();
  drawHistory();

  if (submissions.length) {
    try {
      await show(newestFirst(submissions)[0].id);
    } catch (err) {
      replace(errors, errorAlert(err));
    }
  }
}
