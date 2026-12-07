// Hash router and sign-in handling. Each view renders into its own container, so a slow request
// that finishes after the user has moved on writes into a detached element and has no effect.
import { api, hooks } from './api.js';
import { h, replace, errorAlert, confirmDialog, toast, busy } from './ui.js';
import { currentUser, setUser, identity, can } from './session.js';
import { contractListView } from './views/contracts.js';
import { contractEditorView } from './views/editor.js';
import { testCasesView } from './views/testcases.js';
import { submitView } from './views/submit.js';
import { reportView } from './views/report.js';
import { loginView, loginDialog, changePasswordDialog } from './views/login.js';
import { usersView, roleChips } from './views/users.js';

const routes = [
  [/^#\/contracts$/, contractListView],
  [/^#\/contracts\/(new)$/, contractEditorView],
  [/^#\/contracts\/(\d+)$/, contractEditorView],
  [/^#\/contracts\/(\d+)\/testcases$/, testCasesView],
  [/^#\/contracts\/(\d+)\/submit$/, submitView],
  [/^#\/contracts\/(\d+)\/report$/, reportView],
  [/^#\/users$/, usersView],
];
const LOGIN = /^#\/login(?:\?next=(.*))?$/;

const app = document.getElementById('app');
let currentHash = null;
let guard = null; // () => boolean: true while there are unsaved changes
let signingIn = false; // the "sign in again" dialog is open

/** Where to go after signing in; only in-app addresses are accepted. */
function nextOf(hash) {
  let next = '';
  try {
    next = decodeURIComponent(LOGIN.exec(hash)?.[1] || '');
  } catch { /* malformed: ignore */ }
  return next.startsWith('#/') && !LOGIN.test(next) ? next : '#/contracts';
}
const loginHash = (next) =>
  (next && !LOGIN.test(next) && next !== '#/contracts' ? `#/login?next=${encodeURIComponent(next)}` : '#/login');

// ---------------------------------------------------------------- top bar

function drawUserBox() {
  const user = currentUser();
  const box = document.getElementById('userbox');
  document.getElementById('mainnav').hidden = !user;
  if (!user) {
    replace(box);
    return;
  }
  replace(box,
    h('span', { class: 'user-name', title: user.username }, user.display_name),
    roleChips(user.roles),
    h('button', { type: 'button', class: 'btn btn-sm', onclick: () => changePasswordDialog(currentUser()) }, 'Đổi mật khẩu'),
    h('button', { type: 'button', class: 'btn btn-sm', onclick: (e) => signOut(e.currentTarget) }, 'Đăng xuất'));
  document.getElementById('usersLink').hidden = !can('admin');
}

function switchUser(user) {
  setUser(user);
  drawUserBox();
}

async function signOut(button) {
  if (guard?.() && !await confirmDialog('Bạn có thay đổi chưa lưu. Đăng xuất và bỏ các thay đổi?', { ok: 'Đăng xuất', danger: true })) return;
  await busy(button, null, async () => {
    guard = null;
    await api.logout().catch((e) => { if (e.status !== 401) throw e; });
    switchUser(null);
    history.replaceState(null, '', '#/login');
    render();
  });
}

// ---------------------------------------------------------------- session changes

async function onUnauthorized() {
  if (!currentUser() || signingIn) return;
  const unfinished = guard?.() || document.querySelector('dialog[open]');
  if (!unfinished) {
    switchUser(null);
    history.replaceState(null, '', loginHash(currentHash));
    render();
    return;
  }
  // Never throw typed work away: sign in on top of it.
  signingIn = true;
  const before = currentUser();
  const user = await loginDialog();
  signingIn = false;
  if (!user) return;
  switchUser(user);
  if (user.id === before.id && identity(user) === identity(before)) {
    toast('Đã đăng nhập lại — bấm lại nút vừa rồi');
  } else {
    guard = null;
    render();
  }
}

/** Another tab may have signed out or switched accounts, or an admin changed the roles. */
async function checkSession() {
  const before = currentUser();
  if (!before || signingIn) return;
  let user;
  try {
    user = await api.me(); // a 401 goes through onUnauthorized
  } catch {
    return; // offline or signed out: nothing more to do here
  }
  if (!currentUser() || identity(user) === identity(before)) return;
  switchUser(user);
  if (user.id !== before.id) {
    guard = null;
    toast(`Đang đăng nhập bằng tài khoản ${user.display_name}`);
    render();
  } else if (guard?.() || document.querySelector('dialog[open]')) {
    toast('Quyền của bạn đã thay đổi. Mở lại trang để cập nhật các nút.', 'error');
  } else {
    render();
  }
}

/** 403: the view shows the message; the roles may have changed, so refresh the top bar. */
async function onForbidden() {
  const before = identity(currentUser());
  try {
    const user = await api.me();
    if (identity(user) === before) return;
    switchUser(user);
    toast('Quyền của bạn đã thay đổi. Mở lại trang để cập nhật các nút.', 'error');
  } catch { /* handled by onUnauthorized */ }
}

// ---------------------------------------------------------------- routing

async function render() {
  let hash = location.hash || '#/contracts';
  const user = currentUser();
  if (!user && !LOGIN.test(hash)) {
    hash = loginHash(hash);
    history.replaceState(null, '', hash);
  } else if (user && LOGIN.test(hash)) {
    hash = nextOf(hash);
    history.replaceState(null, '', hash);
  }
  currentHash = hash;
  guard = null;
  document.querySelectorAll('dialog').forEach((d) => d.remove());
  signingIn = false;
  const container = h('div', { class: 'view' }, h('div', { class: 'loading' }, 'Đang tải…'));
  replace(app, container);
  window.scrollTo(0, 0);

  const ctx = {
    isActive: () => container.isConnected,
    setGuard: (fn) => { if (container.isConnected) guard = fn; },
    reload: () => { if (container.isConnected) render(); },
    // Go somewhere else without asking about unsaved changes (they were just saved).
    go: (target) => {
      if (!container.isConnected) return;
      guard = null;
      if (location.hash === target) render();
      else location.hash = target;
    },
  };

  const showFailure = (err) => replace(container, errorAlert(err),
    h('div', { class: 'actions' },
      h('button', { class: 'btn', onclick: render }, 'Thử lại'),
      currentUser() ? h('a', { class: 'btn btn-ghost', href: '#/contracts' }, 'Về danh sách contract') : null));

  if (LOGIN.test(hash)) {
    try {
      await loginView(container, {
        onSuccess: (signedIn) => {
          switchUser(signedIn);
          history.replaceState(null, '', nextOf(currentHash));
          render();
        },
      });
    } catch (err) {
      showFailure(err);
    }
    return;
  }

  const match = routes.map(([pattern, view]) => [pattern.exec(hash), view]).find(([m]) => m);
  if (!match) {
    replace(container, h('div', { class: 'empty' },
      h('p', null, 'Không có trang này.'),
      h('a', { href: '#/contracts', class: 'btn btn-primary' }, 'Về danh sách contract')));
    return;
  }
  const [params, view] = match;
  try {
    await view(container, params.slice(1), ctx);
  } catch (err) {
    showFailure(err);
  }
}

window.addEventListener('hashchange', async () => {
  const target = location.hash || '#/contracts';
  if (target === currentHash) return;
  if (guard?.()) {
    history.replaceState(null, '', currentHash);
    const leave = await confirmDialog('Bạn có thay đổi chưa lưu. Rời trang và bỏ các thay đổi?', { ok: 'Rời trang', danger: true });
    if (!leave) return;
    guard = null;
    history.replaceState(null, '', target);
  }
  render();
});

window.addEventListener('beforeunload', (e) => {
  if (guard?.()) { e.preventDefault(); e.returnValue = ''; }
});
window.addEventListener('focus', checkSession);
window.addEventListener('utest:check-session', checkSession);

async function start() {
  try {
    switchUser(await api.me({ quiet: true }));
  } catch (err) {
    if (err.status !== 401) {
      replace(app, h('div', { class: 'view' }, errorAlert(err),
        h('div', { class: 'actions' }, h('button', { class: 'btn', onclick: start }, 'Thử lại'))));
      return;
    }
    switchUser(null);
  }
  hooks.onUnauthorized = onUnauthorized;
  hooks.onForbidden = onForbidden;
  render();
}

start();
