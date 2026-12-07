// Theme preference: stored under `vaultctl.theme`, applied as
// `<html data-theme="light|dark">` before first paint. An OS preference is the
// initial default; an explicit choice always wins afterwards.

const KEY = 'vaultctl.theme';

function readStored() {
  try {
    const v = localStorage.getItem(KEY);
    return v === 'light' || v === 'dark' ? v : null;
  } catch {
    return null;
  }
}

export function initialTheme() {
  const stored = readStored();
  if (stored) return stored;
  try {
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  } catch {
    return 'light';
  }
}

export function applyTheme(mode) {
  document.documentElement.dataset.theme = mode;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute('content', mode === 'dark' ? '#0d1016' : '#f5f6f8');
}

export function saveTheme(mode) {
  try { localStorage.setItem(KEY, mode); } catch { /* storage blocked */ }
}
