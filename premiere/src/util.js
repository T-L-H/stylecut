// Small helpers shared by every module. CommonJS (UXP supports require for plugin files).
const TICKS_PER_SECOND = 254016000000;

function uuid() {
  const b = new Uint8Array(16);
  if (typeof crypto !== "undefined" && crypto.getRandomValues) crypto.getRandomValues(b);
  else for (let i = 0; i < 16; i++) b[i] = Math.floor(Math.random() * 256);
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

const nowIso = () => new Date().toISOString();

const ticksOf = (t) => (t == null ? null : String(t.ticks));

async function safe(fn, fallback = null, errors = null, label = "") {
  try {
    return await fn();
  } catch (e) {
    if (errors) errors.push(`${label}: ${e && e.message ? e.message : e}`);
    return fallback;
  }
}

function debounce(fn, ms) {
  let t = null;
  return (...args) => {
    if (t) clearTimeout(t);
    t = setTimeout(() => { t = null; fn(...args); }, ms);
  };
}

function stableStringify(v) {
  if (Array.isArray(v)) return `[${v.map(stableStringify).join(",")}]`;
  if (v && typeof v === "object") return `{${Object.keys(v).sort().map((k) => JSON.stringify(k) + ":" + stableStringify(v[k])).join(",")}}`;
  return JSON.stringify(v);
}

module.exports = { TICKS_PER_SECOND, uuid, nowIso, ticksOf, safe, debounce, stableStringify };
