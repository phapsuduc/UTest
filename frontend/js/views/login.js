// Sign-in form (page and dialog) and the "change my password" dialog.
import { api } from '../api.js';
import { h, replace, field, alert, errorAlert, busy, toast, modal } from '../ui.js';

export const PASSWORD_MIN = 8;
export const PASSWORD_MAX = 128;

/** What is wrong with a new password and its repetition (the server checks again). */
export function passwordProblems(password, repeat, username) {
  const problems = [];
  const length = [...password].length;
  if (length < PASSWORD_MIN || length > PASSWORD_MAX) {
    problems.push(`Mật khẩu phải dài từ ${PASSWORD_MIN} đến ${PASSWORD_MAX} ký tự`);
  } else if (password.toLowerCase() === username.trim().toLowerCase()) {
    problems.push('Mật khẩu không được trùng tên đăng nhập');
  }
  if (password !== repeat) problems.push('Hai lần nhập mật khẩu không giống nhau');
  return problems;
}

export const passwordInput = (autocomplete) =>
  h('input', { type: 'password', autocomplete, maxlength: PASSWORD_MAX });

/** `onSuccess(user)` runs after a successful sign-in. Returns {el, focus}. */
function loginForm({ onSuccess }) {
  const username = h('input', { type: 'text', autocomplete: 'username', spellcheck: 'false', autocapitalize: 'none', maxlength: 64 });
  const password = passwordInput('current-password');
  const errors = h('div');
  const button = h('button', { type: 'submit', class: 'btn btn-primary' }, 'Đăng nhập');
  const submit = (event) => {
    event.preventDefault();
    if (button.disabled) return;
    if (!username.value.trim() || !password.value) {
      replace(errors, alert('error', 'Nhập tên đăng nhập và mật khẩu'));
      return;
    }
    busy(button, errors, async () => {
      let user;
      try {
        user = await api.login(username.value, password.value);
      } catch (err) {
        if (err.status !== 401 && err.status !== 429) throw err;
        replace(errors, alert('error', err.lines[0] || err.title));
        password.select();
        return;
      }
      password.value = '';
      await onSuccess(user);
    });
  };
  const el = h('form', { class: 'stack', novalidate: true, onsubmit: submit },
    field('Tên đăng nhập', username),
    field('Mật khẩu', password),
    errors,
    h('div', null, button));
  return { el, focus: () => username.focus() };
}

/** The `#/login` page. */
export async function loginView(root, { onSuccess }) {
  const { setup_required: setupRequired } = await api.authStatus();
  const form = loginForm({ onSuccess });
  replace(root, h('section', { class: 'card login-card' },
    h('h1', null, 'Đăng nhập UTest'),
    setupRequired ? alert('warn', 'Chưa có tài khoản', [
      'Trên máy chủ, mở thư mục backend rồi chạy lệnh sau để tạo quản trị viên đầu tiên:',
      h('code', null, '.venv\\Scripts\\python.exe -m app.admin_cli ensure-admin'),
      'Tạo xong thì đăng nhập tại đây.',
    ]) : null,
    form.el,
    h('p', { class: 'muted small' }, 'Quên mật khẩu hoặc chưa có tài khoản: liên hệ quản trị viên.')));
  form.focus();
}

/**
 * Sign-in dialog shown on top of unfinished work. Resolves with the user, or null when closed.
 */
export function loginDialog() {
  return new Promise((resolve) => {
    const done = (user) => { box.close(); resolve(user); };
    const box = modal('Đăng nhập lại', () => done(null));
    box.dialog.classList.add('modal-small');
    const form = loginForm({ onSuccess: done });
    box.body.append(
      alert('warn', 'Phiên đăng nhập đã hết hạn',
        ['Nội dung bạn đang làm vẫn còn. Đăng nhập lại rồi bấm lại nút vừa rồi.']),
      form.el);
    box.footer.append(h('button', { type: 'button', class: 'btn', onclick: () => done(null) }, 'Đóng'));
    document.body.append(box.dialog);
    box.dialog.showModal();
    form.focus();
  });
}

export function changePasswordDialog(user) {
  const box = modal('Đổi mật khẩu');
  box.dialog.classList.add('modal-small');
  const current = passwordInput('current-password');
  const next = passwordInput('new-password');
  const repeat = passwordInput('new-password');
  const errors = h('div');
  const button = h('button', { type: 'submit', class: 'btn btn-primary' }, 'Đổi mật khẩu');
  const submit = (event) => {
    event.preventDefault();
    if (button.disabled) return;
    const problems = passwordProblems(next.value, repeat.value, user.username);
    if (!current.value) problems.unshift('Nhập mật khẩu hiện tại');
    if (problems.length) {
      replace(errors, alert('error', 'Chưa đổi được:', problems));
      return;
    }
    busy(button, errors, async () => {
      try {
        await api.changePassword(current.value, next.value);
      } catch (err) {
        replace(errors, errorAlert(err));
        return;
      }
      box.close();
      toast('Đã đổi mật khẩu. Các trình duyệt khác đã bị đăng xuất.');
    });
  };
  box.body.append(h('form', { class: 'stack', novalidate: true, onsubmit: submit },
    field('Mật khẩu hiện tại', current),
    field('Mật khẩu mới', next, { hint: `${PASSWORD_MIN}–${PASSWORD_MAX} ký tự, khác tên đăng nhập` }),
    field('Nhập lại mật khẩu mới', repeat),
    errors,
    h('div', { class: 'actions' }, button,
      h('button', { type: 'button', class: 'btn', onclick: box.close }, 'Hủy'))));
  document.body.append(box.dialog);
  box.dialog.showModal();
  current.focus();
}
