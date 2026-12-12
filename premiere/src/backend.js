// Client for the local processing backend (backend/stylecut/server.py).
// Primary transport: HTTP on 127.0.0.1 with a bearer token read from
// <root>/.backend/server.json. Fallback (if the panel cannot reach localhost):
// the backend's file queue in <root>/.backend/queue/{inbox,outbox}.
const storage = require("./storage");
const { uuid } = require("./util");

class Backend {
  constructor(root) {
    this.root = root; // StyleCut root folder (contains .backend/)
    this.info = null;
    this.transport = null; // "http" | "file"
  }

  async connect() {
    const infoPath = storage.join(this.root, ".backend", "server.json");
    if (!(await storage.exists(infoPath))) throw new Error("Backend not running: start `stylecut-backend serve`.");
    this.info = await storage.readJson(infoPath);
    // Premiere disallows http:// on macOS (Adobe UXP network guide), so the file queue is the normal
    // route there; http is still tried for other platforms.
    const isMac = (() => { try { return require("os").platform() === "darwin"; } catch (e) { return false; } })();
    if (!isMac) {
      try {
        const r = await fetch(`http://127.0.0.1:${this.info.port}/health`);
        if (r.ok) { this.transport = "http"; return this.transport; }
      } catch (e) { this.lastError = `http: ${e.message}`; }
    }
    this.transport = "file";
    return this.transport;
  }

  async submit(type, params) {
    if (!this.transport) await this.connect();
    if (this.transport === "http") {
      const r = await fetch(`http://127.0.0.1:${this.info.port}/jobs`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${this.info.token}` },
        body: JSON.stringify({ type, params }),
      });
      const body = await r.json();
      if (!r.ok) throw new Error(body.error || `HTTP ${r.status}`);
      return body.jobId;
    }
    const jobId = uuid();
    await storage.writeJson(storage.join(this.root, ".backend", "queue", "inbox", `${jobId}.json`), { jobId, type, params });
    return jobId;
  }

  async status(jobId) {
    if (this.transport === "http") {
      const r = await fetch(`http://127.0.0.1:${this.info.port}/jobs/${jobId}`, {
        headers: { Authorization: `Bearer ${this.info.token}` },
      });
      return r.json();
    }
    const p = storage.join(this.root, ".backend", "queue", "outbox", `${jobId}.json`);
    return (await storage.exists(p)) ? storage.readJson(p) : { jobId, state: "queued", progress: 0 };
  }

  async cancel(jobId) {
    if (this.transport === "http") {
      await fetch(`http://127.0.0.1:${this.info.port}/jobs/${jobId}/cancel`, {
        method: "POST", headers: { Authorization: `Bearer ${this.info.token}` }, body: "{}",
      });
    } else {
      await storage.writeJson(storage.join(this.root, ".backend", "queue", "inbox", `cancel-${jobId}.json`), { jobId, cancel: true });
    }
  }

  // Submit and poll until done. onProgress(0..1). Throws on failure.
  async run(type, params, onProgress, signal) {
    const jobId = await this.submit(type, params);
    for (;;) {
      if (signal && signal.aborted) { await this.cancel(jobId); throw new Error("Cancelled"); }
      let j;
      // live (2026-12-12): the file transport can be read mid-write ("Unterminated string in JSON"): read it again
      try { j = await this.status(jobId); }
      catch (e) { if (e instanceof SyntaxError) { await new Promise((res) => setTimeout(res, 150)); continue; } throw e; }
      if (onProgress && typeof j.progress === "number") onProgress(j.progress);
      if (j.state === "succeeded") return j.result;
      if (j.state === "failed") throw new Error(j.error ? j.error.message : "Job failed");
      if (j.state === "cancelled") throw new Error("Cancelled");
      await new Promise((res) => setTimeout(res, this.transport === "file" ? 120 : 300));
    }
  }
}

module.exports = { Backend };
