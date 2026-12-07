// Small shared helpers: names, tiers, timestamps and clipboard.

export const TIERS = ['none', 'service', 'agent', 'trusted'];
export const KINDS = ['human', 'agent', 'service'];

// Same rule the store enforces (app.py: valid_name) — keep the two in step.
const NAME_RE = /^[A-Za-z0-9._-]{1,128}$/;
export function validName(name) {
  return typeof name === 'string' && NAME_RE.test(name.trim());
}
export const NAME_HINT = 'Letters, numbers and . - _ (1–128 characters)';

export function fmtTime(unix) {
  if (!unix) return '—';
  return new Date(unix * 1000).toLocaleString();
}

export function relTime(unix) {
  if (!unix) return 'never';
  const s = Math.round(Date.now() / 1000 - unix); // positive = in the past
  const abs = Math.abs(s);
  if (abs < 45) return 'just now';
  const units = [
    ['y', 31536000], ['mo', 2592000], ['d', 86400],
    ['h', 3600], ['m', 60], ['s', 1],
  ];
  for (const [label, secs] of units) {
    if (abs >= secs) {
      const v = Math.floor(abs / secs);
      return s >= 0 ? `${v}${label} ago` : `in ${v}${label}`;
    }
  }
  return 'just now';
}

export function fmtCountdown(unix) {
  if (!unix) return 'no expiry';
  const s = Math.round(unix - Date.now() / 1000);
  if (s <= 0) return 'expired';
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h > 48) return `${Math.floor(h / 24)}d left`;
  if (h >= 1) return `${h}h ${m}m left`;
  return `${Math.max(1, m)}m left`;
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
      return true;
    } catch {
      return false;
    }
  }
}
