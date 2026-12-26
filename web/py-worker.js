// Blueprint Studio in the browser (1.1): the program itself (Python, run by Pyodide) in one Web Worker (type: module).
// After it starts it never returns to the browser's event loop: it waits on shared memory for the page's requests
// (`inbox`) and for the engine's answers (`engine`), so a search can run for minutes and still answer the page between
// two calls of the engine. Answers go back with postMessage, which works while the worker is busy.
let py = null, web = null, highs = null;
let inbox, inboxBytes, engineCtl, engineBytes;
const HOME = "/home/web";

const say = (text, part) => self.postMessage({ type: "progress", text, part });

function solveLp(text, options) {
  return JSON.stringify(highs.solve(text, JSON.parse(options)));
}

let kind = "";  // the search that runs now: "sim", "mall" or "own"; its Stop ends the engine's threads

// The program asks the engine or the simulator: the page runs it on its threads; meanwhile the page's requests are answered
function ask(type, task) {
  Atomics.store(engineCtl, 0, 0);
  self.postMessage({ type, task, kind });
  while (Atomics.load(engineCtl, 0) !== 1) {
    Atomics.wait(engineCtl, 0, 0, 100);
    serve();
  }
  const n = engineCtl[1];
  const text = new TextDecoder().decode(engineBytes.slice(0, n));
  Atomics.store(engineCtl, 0, 0);
  return text;
}

const engine = task => ask("engine", task);
const simulate = task => ask("sim", task);

function persist() {
  try {
    const got = web.changed_files(HOME);
    const [put, gone] = got.toJs({ create_proxies: false });
    got.destroy();
    if (put.length || gone.length) {
      self.postMessage({ type: "files", put: put.map(([path, bytes]) => [path, bytes]), gone });
    }
  } catch (e) { console.warn("Blueprint Studio: could not read back what was written", e); }  // the answer still goes out
}

function answer(req) {
  const body = req.bodyText != null ? new TextEncoder().encode(req.bodyText) : undefined;  // undefined: None in Python (null is not)
  let status = 500, headers = "{}", out = new Uint8Array(0);
  try {
    const r = web.request_js(req.method, req.path, req.query || "", body, JSON.stringify(req.headers || {}));
    const [s, h, b] = r.toJs();
    r.destroy();
    status = s; headers = h; out = b instanceof Uint8Array ? b : new TextEncoder().encode(String(b));
  } catch (e) {
    out = new TextEncoder().encode(JSON.stringify({ detail: `Blueprint Studio (browser): ${e}` }));
    headers = JSON.stringify({ "content-type": "application/json" });
  }
  const copy = out.slice();
  if (req.method !== "GET") persist();  // the files first: the page waits for them before it believes a save
  self.postMessage({ type: "response", id: req.id, status, headers, body: copy.buffer }, [copy.buffer]);
}

// One waiting request of the page, if there is one
function serve() {
  if (Atomics.load(inbox, 0) !== 1) return false;
  const n = inbox[1];
  const req = JSON.parse(new TextDecoder().decode(inboxBytes.slice(0, n)));
  Atomics.store(inbox, 0, 0);
  self.postMessage({ type: "took" });
  answer(req);
  return true;
}

function loop() {
  for (;;) {
    Atomics.wait(inbox, 0, 0, 250);
    serve();
    if (web.JOBS.length) {
      while (web.JOBS.length) {  // one at a time, so that it is known whose engine runs
        const job = web.JOBS.popleft();
        kind = job.name === "mall-build" ? "mall" : job.name === "own-blueprint" ? "own" : "sim";
        try { job.run(); } finally { kind = ""; job.destroy(); }
      }
      persist();
    }
  }
}

async function boot(cfg) {
  inbox = new Int32Array(cfg.inbox, 0, 2);
  inboxBytes = new Uint8Array(cfg.inbox, 8);
  engineCtl = new Int32Array(cfg.engine, 0, 2);
  engineBytes = new Uint8Array(cfg.engine, 8);

  say("python", 0.05);
  const zipped = fetch(cfg.bundle).then(r => r.ok ? r.arrayBuffer() : Promise.reject(new Error(`bundle ${r.status}`)));  // while Python loads
  zipped.catch(() => {});  // said below, where it is waited for
  // A module worker (Pyodide does not run in a classic one): both come as ES modules
  const [{ loadPyodide }, { default: loadHighs }] = await Promise.all([import(cfg.pyodide + "pyodide.mjs"), import(cfg.highs + "highs.mjs")]);
  const solver = loadHighs({ locateFile: f => cfg.highs + f });
  solver.catch(() => {});
  py = await loadPyodide({ indexURL: cfg.pyodide });
  say("packages", 0.35);
  await py.loadPackage(["numpy", "pydantic", "attrs", "pygments", "typing-extensions"], { messageCallback: () => {} });
  highs = await solver;
  say("program", 0.6);
  py.unpackArchive(await zipped, "zip", { extractDir: "/bundle" });
  for (const [path, bytes] of cfg.files || []) {  // what this browser kept from earlier visits
    py.FS.mkdirTree(path.slice(0, path.lastIndexOf("/")));
    py.FS.writeFile(path, bytes);
  }
  say("start", 0.85);
  py.globals.set("engine", engine);
  py.globals.set("solve_lp", solveLp);
  py.globals.set("simulate", simulate);
  py.runPython(`
import sys
sys.path[:0] = ["/bundle/src", "/bundle/lib"]
from bp_studio import web
web.DATA = __import__("pathlib").Path("/bundle/data")
web.install(engine, ${JSON.stringify(HOME)}, ${cfg.cores | 0}, solve_lp, simulate)
web.changed_files(${JSON.stringify(HOME)})
`);
  web = py.pyimport("bp_studio.web");
  web.SERVE = serve;  // a long search answers the page whenever it looks at the clock
  self.postMessage({ type: "ready", version: py.runPython("__import__('bp_studio').__version__") });
  loop();
}

self.onmessage = event => {
  if (event.data.type === "init") {
    boot(event.data).catch(e => self.postMessage({ type: "failed", error: String(e && e.stack || e) }));
  }
};
