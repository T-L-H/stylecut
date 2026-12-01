// Route require("premierepro"|"uxp"|"fs") from panel modules to test doubles.
const Module = require("module");
const nodefs = require("fs");
const path = require("path");
const os = require("os");

const dataDir = nodefs.mkdtempSync(path.join(os.tmpdir(), "stylecut-plugin-data-"));
const strip = (p) => p.replace(/^plugin-data:\//, dataDir + "/").replace(/^file:\/\//, "").replace(/^file:/, "");

const uxpFs = {
  async lstat(p) { return nodefs.promises.lstat(strip(p)); },
  async mkdir(p, o) { await nodefs.promises.mkdir(strip(p), o); return 0; },
  async readFile(p, o) { return nodefs.promises.readFile(strip(p), o && o.encoding ? o.encoding : undefined); },
  async writeFile(p, d, o) { await nodefs.promises.writeFile(strip(p), d, o && o.encoding ? o.encoding : undefined); return d.length; },
  async rename(a, b) { return nodefs.promises.rename(strip(a), strip(b)); },
  async readdir(p) { return nodefs.promises.readdir(strip(p)); },
  async open(p, flag) { return nodefs.openSync(strip(p), flag); },
  // Same rules as UXP's fs.write (live): ArrayBuffer only, numeric position >= -1 (-1 = current position).
  async write(fd, buf, off, len, pos) {
    if (!(buf instanceof ArrayBuffer)) throw new Error("buffer should be ArrayBuffer");
    if (typeof pos !== "number" || pos < -1) throw new Error("position should be a number and greater than or equal to -1.");
    return { bytesWritten: nodefs.writeSync(fd, new Uint8Array(buf), off, len, pos === -1 ? null : pos) };
  },
  async close(fd) { return nodefs.closeSync(fd); },
};
const uxp = { host: { version: "26.0-fake" }, versions: { uxp: "8.x-fake" }, storage: { localFileSystem: { getFolder: async () => null } } };
const fake = require("./fake-premiere");

const orig = Module._load;
Module._load = function (request, parent, isMain) {
  if (request === "premierepro") return fake;
  if (request === "uxp") return uxp;
  if (request === "fs" && parent && parent.filename.includes(`${path.sep}premiere${path.sep}src${path.sep}`)) return uxpFs;
  return orig.apply(this, arguments);
};
module.exports = { fake, dataDir };
