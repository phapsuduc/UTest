// Screen 1: list of contracts.
import { api } from '../api.js';
import { h, replace, busy, toast, emptyState, contractBadge, LANGUAGES } from '../ui.js';
import { can } from '../session.js';

export async function contractListView(root, _params, ctx) {
  const contracts = await api.listContracts();
  const errors = h('div');

  const seedButton = () => h('button', {
    class: 'btn',
    onclick: (e) => busy(e.currentTarget, errors, async () => {
      await api.seedDemo();
      toast('Đã nạp dữ liệu mẫu');
      ctx.reload();
    }),
  }, 'Nạp dữ liệu mẫu');
  const createLink = () => h('a', { class: 'btn btn-primary', href: '#/contracts/new' }, '+ Tạo contract');

  const sorted = [...contracts].sort((a, b) =>
    a.module.localeCompare(b.module) || b.version - a.version || b.id - a.id);

  replace(root,
    h('div', { class: 'title-row' },
      h('h1', null, 'Danh sách contract'),
      h('div', { class: 'actions' },
        can('admin') ? seedButton() : null,
        can('tester', 'dev') ? createLink() : null)),
    h('p', { class: 'muted' },
      'Tester và dev thống nhất contract (hàm, tham số, kiểu) → chốt → tester soạn test case → dev nộp code → xem báo cáo.'),
    errors,
    sorted.length === 0
      ? emptyState(can('tester', 'dev', 'admin') ? 'Chưa có contract nào. Tạo mới hoặc nạp dữ liệu mẫu để dùng thử.' : 'Chưa có contract nào.')
      : h('div', { class: 'table-wrap' }, h('table', null,
        h('thead', null, h('tr', null,
          ['Module', 'Phiên bản', 'Trạng thái', 'Duyệt', 'Hàm', 'Ngôn ngữ', 'Đi tới'].map((t) => h('th', null, t)))),
        h('tbody', null, sorted.map(row)))));
}

function row(contract) {
  const base = `#/contracts/${contract.id}`;
  const approval = (done, who) => h('div', { class: `nowrap small${done ? '' : ' muted'}` }, `${done ? '✓' : '○'} ${who}`);
  return h('tr', null,
    h('td', null, h('a', { href: base }, h('strong', null, contract.module))),
    h('td', null, `v${contract.version}`),
    h('td', null, contractBadge(contract)),
    h('td', null, approval(contract.approved_by_tester, 'Tester'), approval(contract.approved_by_dev, 'Dev')),
    h('td', null, contract.functions.length
      ? h('span', { class: 'mono' }, contract.functions.map((f) => f.name).join(', '))
      : h('span', { class: 'muted' }, 'chưa có')),
    h('td', { class: 'nowrap' }, contract.languages.map((l) => LANGUAGES[l] || l).join(', ')),
    h('td', null, h('div', { class: 'actions' },
      h('a', { class: 'btn btn-sm', href: base }, 'Contract'),
      h('a', { class: 'btn btn-sm', href: `${base}/testcases` }, 'Test case'),
      h('a', { class: 'btn btn-sm', href: `${base}/submit` }, 'Nộp code'),
      h('a', { class: 'btn btn-sm', href: `${base}/report` }, 'Báo cáo'))));
}
