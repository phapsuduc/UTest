// Who is signed in. Hiding buttons is only a convenience: the server decides (401 / 403).

export const ROLES = { admin: 'Quản trị', tester: 'Tester', dev: 'Dev' };

let user = null;

export const currentUser = () => user;
export const setUser = (next) => { user = next; };

/** True when the signed-in user holds at least one of the roles. */
export const can = (...roles) => Boolean(user) && roles.some((role) => user.roles.includes(role));

/** Changes whenever what the UI shows for this user would change. */
export const identity = (u) => (u ? `${u.id}|${[...u.roles].sort().join(',')}|${u.display_name}` : '');
