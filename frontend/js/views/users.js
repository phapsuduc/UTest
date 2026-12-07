// Account management (administrators only): list, add, change roles, disable, reset password.
import { api } from '../api.js';
import { h, replace, field, alert, busy, toast, modal, confirmDialog, emptyState } from '../ui.js';
import { ROLES, can, currentUser } from '../session.js';
import { passwordProblems, passwordInput, PASSWORD_MIN, PASSWORD_MAX } from './login.js';

export const roleChips = (roles) =>
  h('span', { class: 'chips' }, roles.map((role) => h('span', { class: `badge role-${role}` }, ROLES[role] || role)));

export async function usersView(root, _params, ctx) {
  if (!can('admin')) {
    replace(root, h('h1', null, 'Người dùng'),
      alert('error', 'Không có quyền', ['Chỉ tài khoản Quản trị được quản lý người dùng.']));
    return;
  }
  let users = await api.listUsers();
  let openDialog = null;
  ctx.setGuard(() => Boolean(openDialog?.isDirty()));
  const table = h('div');

  const reload = async () => {
    users = await api.listUsers();
    draw();
  };
  const edit = (user) => { openDialog = userDialog({ host: root, user, onSaved: reload }); };

  function draw() {
    if (!users.length) {
      replace(table, emptyState('Chưa có tài khoản.'));
      return;
    }
    replace(table, h('div', { class: 'table-wrap' }, h('table', null,
      h('thead', null, h('tr', null, ['Tên đăng nhập', 'Tên hiển thị', 'Vai', 'Trạng thái', ''].map((t) => h('th', null, t)))),
      h('tbody', null, users.map((user) => h('tr', null,
        h('td', { class: 'mono' }, user.username, user.id === currentUser()?.id ? h('span', { class: 'muted' }, ' (bạn)') : null),
        h('td', null, user.display_name),
        h('td', null, roleChips(user.roles)),
        h('td', null, user.disabled ? h('span', { class: 'status status-FAIL' }, 'Đã khóa') : h('span', { class: 'status status-PASS' }, 'Hoạt động')),
        h('td', null, h('div', { class: 'actions', style: 'justify-content:flex-end' },
          h('button', { type: 'button', class: 'btn btn-sm', onclick: () => edit(user) }, 'Sửa')))))))));
  }

  replace(root,
    h('div', { class: 'title-row' },
      h('h1', null, 'Người dùng'),
      h('div', { class: 'actions' },
        h('button', { type: 'button', class: 'btn btn-primary', onclick: () => edit(null) }, '+ Thêm người dùng'))),
    h('p', { class: 'muted' },
      'Contract chỉ được chốt khi Tester và Dev duyệt là hai người khác nhau. Tài khoản không xóa được, chỉ khóa, để giữ tên trong lịch sử.'),
    table);
  draw();
}

function userDialog({ host, user, onSaved }) {
  let dirty = false;
  const box = modal(user ? `Sửa tài khoản ${user.username}` : 'Thêm người dùng', requestClose);
  async function requestClose() {
    if (dirty && !await confirmDialog('Bỏ các thay đổi chưa lưu?', { ok: 'Bỏ thay đổi', danger: true })) return;
    dirty = false;
    box.close();
  }

  const username = h('input', { type: 'text', autocomplete: 'off', spellcheck: 'false', maxlength: 32, value: user?.username || '', disabled: Boolean(user) });
  const displayName = h('input', { type: 'text', autocomplete: 'off', maxlength: 80, value: user?.display_name || '' });
  const roles = Object.entries(ROLES).map(([key, label]) => ({
    key, label, input: h('input', { type: 'checkbox', checked: user?.roles.includes(key) }),
  }));
  const disabled = h('input', { type: 'checkbox', checked: user?.disabled });
  const password = passwordInput('new-password');
  const repeat = passwordInput('new-password');
  const errors = h('div');

  const save = (button) => busy(button, errors, async () => {
    const chosen = roles.filter((r) => r.input.checked).map((r) => r.key);
    const name = username.value.trim().toLowerCase();
    const problems = [];
    if (!user && !/^[a-z0-9._-]{3,32}$/.test(name)) problems.push('Tên đăng nhập 3–32 ký tự: chữ không dấu, số, ".", "_", "-"');
    if (!displayName.value.trim()) problems.push('Chưa nhập tên hiển thị');
    if (!chosen.length) problems.push('Chọn ít nhất một vai');
    const changingPassword = !user || password.value !== '' || repeat.value !== '';
    if (changingPassword) problems.push(...passwordProblems(password.value, repeat.value, name));
    if (problems.length) {
      replace(errors, alert('error', 'Chưa lưu được, cần sửa:', problems));
      return;
    }
    if (!user) {
      await api.createUser({ username: name, display_name: displayName.value.trim(), roles: chosen, password: password.value });
    } else {
      const self = user.id === currentUser()?.id;
      if (self && (disabled.checked || !chosen.includes('admin') || changingPassword)
        && !await confirmDialog('Bạn đang sửa chính tài khoản của mình. Sau khi lưu bạn có thể bị đăng xuất hoặc mất quyền Quản trị. Tiếp tục?', { ok: 'Lưu', danger: true })) return;
      await api.updateUser(user.id, {
        display_name: displayName.value.trim(),
        roles: chosen,
        disabled: disabled.checked,
        password: changingPassword ? password.value : undefined,
      });
    }
    dirty = false;
    box.close();
    toast('Đã lưu tài khoản');
    // Changing one's own account may end the session or the role: ask the server who we are.
    if (user && user.id === currentUser()?.id) window.dispatchEvent(new Event('utest:check-session'));
    else await onSaved();
  });

  box.body.addEventListener('input', () => { dirty = true; });
  box.body.append(
    h('div', { class: 'grid' },
      field('Tên đăng nhập *', username),
      field('Tên hiển thị *', displayName)),
    h('fieldset', null, h('legend', null, 'Vai (ít nhất một) *'),
      h('div', { class: 'checks' }, roles.map((r) => h('label', { class: 'check' }, r.input, r.label))),
      h('p', { class: 'hint' }, 'Quản trị chỉ quản lý tài khoản, không tự có quyền Tester hay Dev.')),
    user ? h('label', { class: 'check' }, disabled, 'Khóa tài khoản (không đăng nhập được)') : '',
    h('div', { class: 'grid' },
      field(user ? 'Đặt lại mật khẩu' : 'Mật khẩu *', password,
        { hint: user ? 'Để trống nếu không đổi' : `${PASSWORD_MIN}–${PASSWORD_MAX} ký tự` }),
      field('Nhập lại mật khẩu', repeat)));
  box.footer.append(
    h('div', { style: 'flex-basis:100%' }, errors),
    h('button', { type: 'button', class: 'btn', onclick: requestClose }, 'Hủy'),
    h('button', { type: 'button', class: 'btn btn-primary', onclick: (e) => save(e.currentTarget) }, 'Lưu'));
  host.append(box.dialog);
  box.dialog.showModal();
  (user ? displayName : username).focus();
  return { isDirty: () => dirty && box.dialog.isConnected };
}
