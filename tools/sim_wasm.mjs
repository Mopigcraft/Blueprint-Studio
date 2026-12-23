// Runs the simulator built for the browser (WebAssembly) in node: one request per line of the file given,
// one answer per line. Used by sim_wasm_check.py; the page calls the module the same way (web/engine-worker.js).
import { readFileSync } from "node:fs";

const [wasm, requests] = process.argv.slice(2);
const { instance } = await WebAssembly.instantiate(readFileSync(wasm), {});
const x = instance.exports, enc = new TextEncoder(), dec = new TextDecoder();
for (const line of readFileSync(requests, "utf8").split("\n").filter(Boolean)) {
  const bytes = enc.encode(line), p = x.alloc(bytes.length);
  new Uint8Array(x.memory.buffer, p, bytes.length).set(bytes);
  const t = performance.now(), n = x.simulate(p, bytes.length), ms = performance.now() - t;
  x.dealloc(p, bytes.length);
  process.stdout.write(JSON.stringify({ ms, out: JSON.parse(dec.decode(new Uint8Array(x.memory.buffer, x.out_ptr(), n))) }) + "\n");
}
