// Copying text. The async clipboard needs a secure page (https or localhost); a page opened from another machine
// over http falls back to a hidden textarea.

export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* fall back */ }
  const ta = Object.assign(document.createElement('textarea'), { value: text });
  ta.style.cssText = 'position:fixed;opacity:0;pointer-events:none';
  const was = document.activeElement;
  document.body.append(ta); ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch { ok = false; }
  ta.remove(); was?.focus?.({ preventScroll: true });
  return ok;
}
