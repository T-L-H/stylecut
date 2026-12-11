// File IO through UXP's Node-style fs module (requires "localFileSystem": "fullAccess").
// Paths without a scheme are treated as file: paths by UXP.
const fs = require("fs");

function join(...parts) {
  return parts.filter((p) => p !== "" && p != null).join("/").replace(/\/+/g, "/");
}

async function exists(path) {
  try { await fs.lstat(path); return true; } catch (e) { return false; }
}

// Deletes a file; false when it was not there (e.g. the Bridge took the request first).
async function remove(path) {
  try { await fs.unlink(path); return true; } catch (e) { return false; }
}

async function mkdirp(path) {
  if (!(await exists(path))) await fs.mkdir(path, { recursive: true });
}

async function readJson(path) {
  const text = await fs.readFile(path, { encoding: "utf-8" });
  return JSON.parse(text);
}

// Write to a temp file then rename, so a crash never leaves half a JSON document.
async function writeJson(path, data) {
  const dir = path.slice(0, path.lastIndexOf("/"));
  await mkdirp(dir);
  const tmp = `${path}.tmp-${Date.now()}`;
  await fs.writeFile(tmp, JSON.stringify(data, null, 2) + "\n", { encoding: "utf-8" });
  await fs.rename(tmp, path);
}

// UTF-8 bytes as an ArrayBuffer. Live findings (UXP 9.4 in Premiere 27.0): there is no TextEncoder, and
// fs.write() only accepts an ArrayBuffer and a numeric position (>= -1; -1 = current position / append).
function utf8(s) {
  const bin = unescape(encodeURIComponent(s));
  const b = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) b[i] = bin.charCodeAt(i);
  return b.buffer;
}

// Append one JSON line (events, bookmarks). "a" opens for append, creating the file.
async function appendJsonLine(path, obj) {
  const dir = path.slice(0, path.lastIndexOf("/"));
  await mkdirp(dir);
  const fd = await fs.open(path, "a");
  try {
    const bytes = utf8(JSON.stringify(obj) + "\n");
    await fs.write(fd, bytes, 0, bytes.byteLength, -1);
  } finally {
    await fs.close(fd);
  }
}

async function readJsonLines(path) {
  if (!(await exists(path))) return [];
  const text = await fs.readFile(path, { encoding: "utf-8" });
  const out = [];
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    try { out.push(JSON.parse(line)); } catch (e) { /* torn last line after a crash */ }
  }
  return out;
}

async function list(path) {
  if (!(await exists(path))) return [];
  return fs.readdir(path);
}

// Plugin-private settings (last production folder, active session) live in plugin-data:.
const SETTINGS = "plugin-data:/settings.json";
async function loadSettings() {
  try { return await readJson(SETTINGS); } catch (e) { return {}; }
}
async function saveSettings(patch) {
  const s = { ...(await loadSettings()), ...patch };
  await fs.writeFile(SETTINGS, JSON.stringify(s, null, 2), { encoding: "utf-8" });
  return s;
}

async function pickFolder() {
  const { storage } = require("uxp");
  const folder = await storage.localFileSystem.getFolder();
  return folder ? folder.nativePath : null;
}

module.exports = { join, exists, remove, mkdirp, readJson, writeJson, appendJsonLine, readJsonLines, list, loadSettings, saveSettings, pickFolder };
