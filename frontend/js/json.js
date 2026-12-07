// JSON that keeps 64-bit integers (contract type `long`) exact: integers outside the
// JavaScript safe range become BigInt and are written back as plain digits.

// Random per page load, so no text a user typed can look like a marker.
const BIG = `\uE000big${Math.random().toString(36).slice(2)}:`;
const TOKEN = /("[^"\\]*(?:\\.[^"\\]*)*")|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g;
const BIG_STRING = new RegExp(`"${BIG}(-?\\d+)"`, 'g');

export function parseJson(text) {
  const prepared = text.replace(TOKEN, (match, str, num) => {
    if (str || /[.eE]/.test(num) || Number.isSafeInteger(Number(num))) return match;
    return `"${BIG}${num}"`;
  });
  return JSON.parse(prepared, (_, v) =>
    typeof v === 'string' && v.startsWith(BIG) ? BigInt(v.slice(BIG.length)) : v);
}

export function toJson(value, space) {
  const text = JSON.stringify(value, (_, v) => (typeof v === 'bigint' ? BIG + v : v), space);
  return text === undefined ? 'null' : text.replace(BIG_STRING, '$1');
}
