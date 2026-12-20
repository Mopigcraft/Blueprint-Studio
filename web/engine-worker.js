// Blueprint Studio in the browser (1.1): one thread of the engine. The desktop engine runs N threads in one program;
// here every thread is one of these workers with its own copy of the engine (WebAssembly).
let engine = null;

function call(fn, text, ...rest) {
  const x = engine.exports, bytes = new TextEncoder().encode(text), p = x.alloc(bytes.length);
  new Uint8Array(x.memory.buffer, p, bytes.length).set(bytes);
  const n = x[fn](p, bytes.length, ...rest);
  x.dealloc(p, bytes.length);
  return new TextDecoder().decode(new Uint8Array(x.memory.buffer, x.out_ptr(), n));
}

self.onmessage = async event => {
  const m = event.data;
  if (m.module) {
    engine = await WebAssembly.instantiate(m.module, { env: { now_ms: () => performance.now() } });
    self.postMessage({ ready: true });
    return;
  }
  let part;
  try {
    part = call("run_part", m.task, m.id);
  } catch (e) {
    part = JSON.stringify({ error: `engine thread ${m.id}: ${e}` });
  }
  self.postMessage({ job: m.job, part });
};
