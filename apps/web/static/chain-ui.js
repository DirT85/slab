const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const usd = (n) => n == null ? "—" : "$" + (n >= 1e9 ? (n / 1e9).toFixed(2) + "B" : n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : Math.round(n).toLocaleString());
const bytes = (n) => n == null ? "—" : n > 1e9 ? (n / 1e9).toFixed(1) + " GB" : n > 1e6 ? (n / 1e6).toFixed(1) + " MB" : (n / 1e3).toFixed(0) + " KB";
const ago = (iso) => { const s = (Date.now() - Date.parse(iso)) / 1000; return s < 90 ? `${Math.round(s)}s ago` : s < 5400 ? `${Math.round(s / 60)}m ago` : `${Math.round(s / 3600)}h ago`; };
async function get(path, signal) {
  const r = await fetch(path, {signal});
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.detail || d.error || `HTTP ${r.status}`);
  return d;
}

export { $, esc, usd, bytes, ago, get };

export async function copyAddress(address, button) {
  const label = button.textContent;
  button.disabled = true;
  try {
    await navigator.clipboard.writeText(address);
  } catch {
    // Clipboard API is unavailable over plain HTTP.
    const text = document.createElement("span");
    text.textContent = address;
    button.after(text);
    const selection = window.getSelection();
    selection.selectAllChildren(text);
    if (!document.execCommand("copy")) {
      button.disabled = false;
      button.textContent = "Select address";
      button.onclick = () => selection.selectAllChildren(text);
      return;
    }
    text.remove();
  }
  button.textContent = "Copied";
  setTimeout(() => { button.textContent = label; button.disabled = false; }, 1600);
}
