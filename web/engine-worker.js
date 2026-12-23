// Blueprint Studio in the browser (1.1): one thread of the engine. The desktop engine runs N threads in one program;
// here every thread is one of these workers with its own copy of the engine (WebAssembly) and of the simulator.
let engine = null, simModule = null, sim = null;

// One layout in the simulator. A panic in it ends the call with a trap: said as an error of this layout, and the next
// one gets a fresh copy (the old one may be left half done)
async function simulate(task) {
  try {
    sim = sim || await WebAssembly.instantiate(simModule, {});
    const x = sim.exports, bytes = new TextEncoder().encode(task), p = x.alloc(bytes.length);
    new Uint8Array(x.memory.buffer, p, bytes.length).set(bytes);
    const n = x.simulate(p, bytes.length);
    x.dealloc(p, bytes.length);
    return new TextDecoder().decode(new Uint8Array(x.memory.buffer, x.out_ptr(), n));
  } catch (e) {
    sim = null;
    return JSON.stringify({ error: `simulator: ${e}` });
  }
}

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
    simModule = m.sim;
    self.postMessage({ ready: true });
    return;
  }
  if (m.sim !== undefined) {
    self.postMessage({ job: m.job, part: await simulate(m.sim) });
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
