// Blueprint Studio in the browser (1.1): the page's side. Loaded before every other script of the page.
// - the program (Python) runs in web/py-worker.js; the page's requests to /api/... go to it instead of a server;
// - the engine runs on every thread of the computer: one web/engine-worker.js per thread, joined here (merge);
// - the simulator, which checks what a layout makes, runs on the same workers, one layout on one of them;
// - what the program writes (saves, settings) is kept in this browser (IndexedDB) and given back on the next visit.
(() => {
  const CFG = window.BP_WEB;
  if (!CFG) return;
  const here = new URL(".", location.href);
  const realFetch = window.fetch.bind(window);
  const enc = new TextEncoder(), dec = new TextDecoder();
  let readyOk, readyBad, isReady = false;
  const ready = new Promise((ok, bad) => { readyOk = ok; readyBad = bad; });
  ready.catch(() => {});

  // ---- words before the language files are there ------------------------------------------------------------------
  const WORDS = {
    en: { title: "Blueprint Studio is starting in your browser", behind: "You can choose already. The first layout comes when this is done.", python: "Loading Python…", packages: "Loading libraries…",
      program: "Loading the program…", start: "Starting…", note: "The first visit downloads about 30 MB. Later visits start from the browser's memory. Everything runs on this computer.",
      isolation: "This browser cannot run Blueprint Studio: it needs memory shared between threads. Use a current Chrome, Edge, Firefox or Safari, not in a private window.",
      failed: "Blueprint Studio could not start:" },
    pl: { title: "Blueprint Studio uruchamia się w przeglądarce", behind: "Możesz już wybierać. Pierwszy układ pojawi się, gdy to się skończy.", python: "Wczytywanie Pythona…", packages: "Wczytywanie bibliotek…",
      program: "Wczytywanie programu…", start: "Uruchamianie…", note: "Pierwsza wizyta pobiera około 30 MB. Kolejne startują z pamięci przeglądarki. Wszystko liczy się na tym komputerze.",
      isolation: "Ta przeglądarka nie uruchomi Blueprint Studio: potrzebuje pamięci wspólnej dla wątków. Użyj aktualnego Chrome, Edge, Firefoksa lub Safari, nie w oknie prywatnym.",
      failed: "Blueprint Studio nie mogło się uruchomić:" },
    de: { title: "Blueprint Studio startet in deinem Browser", behind: "Du kannst schon auswählen. Der erste Entwurf kommt, wenn das fertig ist.", python: "Python wird geladen…", packages: "Bibliotheken werden geladen…",
      program: "Das Programm wird geladen…", start: "Start…", note: "Der erste Besuch lädt etwa 30 MB. Spätere Besuche starten aus dem Speicher des Browsers. Alles läuft auf diesem Computer.",
      isolation: "Dieser Browser kann Blueprint Studio nicht ausführen: Es braucht Speicher, den sich Threads teilen. Nutze ein aktuelles Chrome, Edge, Firefox oder Safari, nicht im privaten Fenster.",
      failed: "Blueprint Studio konnte nicht starten:" },
    fr: { title: "Blueprint Studio démarre dans votre navigateur", behind: "Vous pouvez déjà choisir. Le premier plan arrive dès que c’est prêt.", python: "Chargement de Python…", packages: "Chargement des bibliothèques…",
      program: "Chargement du programme…", start: "Démarrage…", note: "La première visite télécharge environ 30 Mo. Les suivantes démarrent depuis la mémoire du navigateur. Tout tourne sur cet ordinateur.",
      isolation: "Ce navigateur ne peut pas lancer Blueprint Studio : il faut une mémoire partagée entre les threads. Utilisez un Chrome, Edge, Firefox ou Safari à jour, hors navigation privée.",
      failed: "Blueprint Studio n'a pas pu démarrer :" },
    es: { title: "Blueprint Studio se inicia en tu navegador", behind: "Ya puedes elegir. El primer diseño aparece cuando esto termine.", python: "Cargando Python…", packages: "Cargando bibliotecas…",
      program: "Cargando el programa…", start: "Iniciando…", note: "La primera visita descarga unos 30 MB. Las siguientes arrancan desde la memoria del navegador. Todo se ejecuta en este ordenador.",
      isolation: "Este navegador no puede ejecutar Blueprint Studio: necesita memoria compartida entre hilos. Usa un Chrome, Edge, Firefox o Safari actual, fuera de la ventana privada.",
      failed: "Blueprint Studio no pudo iniciarse:" },
    pt: { title: "O Blueprint Studio está iniciando no seu navegador", behind: "Você já pode escolher. O primeiro layout aparece quando isto terminar.", python: "Carregando o Python…", packages: "Carregando bibliotecas…",
      program: "Carregando o programa…", start: "Iniciando…", note: "A primeira visita baixa cerca de 30 MB. As próximas iniciam pela memória do navegador. Tudo roda neste computador.",
      isolation: "Este navegador não consegue rodar o Blueprint Studio: ele precisa de memória compartilhada entre threads. Use um Chrome, Edge, Firefox ou Safari atual, fora da janela anônima.",
      failed: "O Blueprint Studio não conseguiu iniciar:" },
    ja: { title: "Blueprint Studio をブラウザーで起動しています", behind: "もう選択できます。準備が終わると最初のレイアウトが表示されます。", python: "Python を読み込み中…", packages: "ライブラリを読み込み中…",
      program: "プログラムを読み込み中…", start: "起動中…", note: "初回は約 30 MB をダウンロードします。2 回目からはブラウザーのメモリーから起動します。すべてこのコンピューター上で動きます。",
      isolation: "このブラウザーでは Blueprint Studio を実行できません。スレッド間で共有するメモリーが必要です。最新の Chrome、Edge、Firefox、Safari を、プライベートウィンドウ以外で使ってください。",
      failed: "Blueprint Studio を起動できませんでした:" },
    zh: { title: "Blueprint Studio 正在浏览器中启动", behind: "现在就可以开始选择。加载完成后会显示第一个布局。", python: "正在加载 Python…", packages: "正在加载库…",
      program: "正在加载程序…", start: "正在启动…", note: "首次访问约下载 30 MB，之后从浏览器缓存启动。所有计算都在这台电脑上进行。",
      isolation: "此浏览器无法运行 Blueprint Studio：需要线程间共享内存。请使用最新版 Chrome、Edge、Firefox 或 Safari，且不要在隐私窗口中。",
      failed: "Blueprint Studio 无法启动：" },
  };
  const lang = (localStorage.getItem("bp_studio_lang") || navigator.language || "en").slice(0, 2);
  const w = k => ((typeof t === "function" && t(`web_${k}`) !== `web_${k}`) ? t(`web_${k}`) : (WORDS[lang] || WORDS.en)[k] || WORDS.en[k]);

  // ---- the box shown while it starts -------------------------------------------------------------------------------
  let box = null, step = null, bar = null;
  function showBox() {
    if (box) return;
    box = document.createElement("div");
    box.className = "offline web-start";
    box.setAttribute("role", "status");
    box.innerHTML = `<div class="offline-box"><b></b><p class="ws-step"></p><div class="ws-bar"><i></i></div><p class="ws-note"></p></div>`;
    box.querySelector("b").textContent = w("title");
    box.querySelector(".ws-note").textContent = w("note");
    step = box.querySelector(".ws-step");
    bar = box.querySelector(".ws-bar i");
    document.body.append(box);
    requestAnimationFrame(() => box.classList.add("open"));
  }
  function progress(key, part) {
    showBox();
    step.textContent = w(key);
    bar.style.width = `${Math.round(Math.max(0.03, Math.min(1, part)) * 100)}%`;
  }
  function closeBox() {
    if (!box) return;
    box.classList.remove("open");
    setTimeout(() => box && box.remove(), 350);
  }
  // The page is there before Python: the box becomes a strip at the bottom, the page can be used
  let slim = false;
  window.addEventListener("bp-page", () => {
    if (!box || isReady) return;
    slim = true;
    box.classList.remove("open");
    setTimeout(() => { if (!slim) return; box.classList.add("slim"); box.querySelector(".ws-note").textContent = w("behind"); box.classList.add("open"); }, 300);
  });
  function fail(text) {
    showBox();
    slim = false;
    box.classList.remove("slim"); box.classList.add("open");
    box.querySelector("b").textContent = w("failed");
    step.textContent = text;
    box.querySelector(".ws-bar").hidden = true;
    readyBad(new Error(text));
  }

  // ---- kept files ----
  // What the program wrote, kept in IndexedDB
  const db = new Promise((ok, bad) => {
    const r = indexedDB.open("blueprint-studio", 1);
    r.onupgradeneeded = () => r.result.createObjectStore("files");
    r.onsuccess = () => ok(r.result);
    r.onerror = () => bad(r.error);
  });
  async function keptFiles() {
    try {
      const store = (await db).transaction("files").objectStore("files");
      const [keys, values] = await Promise.all([store.getAllKeys(), store.getAll()].map(r => new Promise(ok => { r.onsuccess = () => ok(r.result); r.onerror = () => ok([]); })));
      return keys.map((k, i) => [k, values[i]]);
    } catch (_) { return []; }
  }
  // False when the browser did not keep them (no room, a private window): the page says so
  async function keep(put, gone) {
    try {
      const tx = (await db).transaction("files", "readwrite"), store = tx.objectStore("files");
      for (const [path, bytes] of put) store.put(bytes, path);
      for (const path of gone) store.delete(path);
      await new Promise((ok, bad) => { tx.oncomplete = ok; tx.onabort = () => bad(tx.error); });
      return true;
    } catch (e) {
      console.warn("Blueprint Studio: could not keep files", e);
      const only = !gone.length && put.every(([path]) => path.endsWith("/settings.json"));
      window.dispatchEvent(new CustomEvent("bp-not-kept", { detail: only ? "nosave_settings" : "nosave_work" }));
      return false;
    }
  }
  // ---- end of kept files ----

  // ---- the engine on every thread ----------------------------------------------------------------------------------
  let engineModule = null, simModule = null, merger = null, pool = [], current = null, jobNo = 0;
  const cores = Math.max(1, Math.min(32, navigator.hardwareConcurrency || 4));
  function call(instance, fn, text) {
    const x = instance.exports, bytes = enc.encode(text), p = x.alloc(bytes.length);
    new Uint8Array(x.memory.buffer, p, bytes.length).set(bytes);
    const n = x[fn](p, bytes.length);
    x.dealloc(p, bytes.length);
    return dec.decode(new Uint8Array(x.memory.buffer, x.out_ptr(), n));
  }
  function thread(i) {
    if (!pool[i]) {
      const worker = new Worker(new URL(`web/engine-worker.js?v=${encodeURIComponent(CFG.version)}`, here));
      const started = new Promise(ok => { worker.onmessage = e => { if (e.data.ready) ok(); }; });
      worker.postMessage({ module: engineModule, sim: simModule });
      pool[i] = { worker, started };
    }
    return pool[i];
  }
  async function runEngine(task, kind) {
    const line = task.split("\n")[0];
    let spec = {};
    try { spec = JSON.parse(line); } catch (_) { /* the engine says what is wrong */ }
    const n = Math.max(1, Math.min(cores, spec.max_workers || spec.workers || cores));
    const t0 = performance.now(), job = ++jobNo;
    const parts = await new Promise(resolve => {
      const got = new Array(n).fill(null);
      let left = n;
      current = { job, kind, finish: () => { current = null; resolve(got.filter(Boolean)); } };
      for (let i = 0; i < n; i++) {
        const t = thread(i);
        t.started.then(() => {
          t.worker.onmessage = e => {
            if (e.data.job !== job) return;
            got[i] = e.data.part;
            if (--left === 0 && current && current.job === job) current.finish();
          };
          t.worker.postMessage({ task: line, id: i, job });
        });
      }
    });
    return call(merger, "merge", JSON.stringify({ task: line, parts, elapsed_ms: Math.round(performance.now() - t0) }));
  }
  // The simulator: every layout of the request on a thread of its own, a free one takes the next. The answer is the
  // list of reports the program would print
  async function runSim(task, kind) {
    const { rules, jobs } = JSON.parse(task);
    const job = ++jobNo, got = new Array(jobs.length).fill(null);
    let next = 0, left = jobs.length, stopped = false;
    await new Promise(resolve => {
      current = { job, kind, finish: () => { current = null; stopped = left > 0; resolve(); } };
      const give = t => {
        if (next >= jobs.length) return;
        const i = next++;
        t.started.then(() => {
          if (!current || current.job !== job) return;
          t.worker.onmessage = e => {
            if (e.data.job !== job) return;
            got[i] = e.data.part;
            if (--left === 0) current && current.job === job && current.finish();
            else give(t);
          };
          t.worker.postMessage({ sim: JSON.stringify({ threads: 1, rules, jobs: [jobs[i]] }), job });
        });
      };
      for (let i = 0; i < Math.min(cores, jobs.length); i++) give(thread(i));
      if (!jobs.length) current.finish();
    });
    if (stopped) return JSON.stringify({ stopped: true });
    // every part is "[report]" or {"error": ...}
    return `[${got.map(p => p.startsWith("[") ? p.slice(1, -1) : p).join(",")}]`;
  }
  // ---- stop ----
  // Stop: the threads end now (a new set starts for the next task); what they found so far is lost, as with a stopped engine.
  // Every search has its own Stop: the threads end only when they work for that one (a line, a mall, an own blueprint)
  function stopFor(path) {
    const asked = /\/api\/(sim|mall|own)(?:\/job)?\/[^/]+\/stop$/.exec(path);
    if (!asked || !current || current.kind !== asked[1]) return;
    for (const t of pool) if (t) t.worker.terminate();
    pool = [];
    current.finish();
  }
  // ---- end of stop ----

  // ---- requests of the page ----------------------------------------------------------------------------------------
  let inbox, inboxBytes, engineCtl, engineBytes, py;
  const queue = [], waiting = new Map();
  let nextId = 1, keeping = null, pumpTimer = 0;  // keeping: chained IndexedDB writes; pumpTimer: only while inbox is busy
  function pump() {
    if (pumpTimer) { clearTimeout(pumpTimer); pumpTimer = 0; }
    if (!inbox || !queue.length) return;
    if (Atomics.load(inbox, 0) !== 0) {
      pumpTimer = setTimeout(pump, 15);
      return;
    }
    const req = queue.shift(), bytes = enc.encode(JSON.stringify(req));
    if (bytes.length > inboxBytes.length) {
      const r = waiting.get(req.id); waiting.delete(req.id);
      r && r.resolve(new Response(JSON.stringify({ detail: "The request is too big." }), { status: 413 }));
      return pump();
    }
    inboxBytes.set(bytes);
    inbox[1] = bytes.length;
    Atomics.store(inbox, 0, 1);
    Atomics.notify(inbox, 0);
  }
  // ---- answers before Python ----
  // What the page asks first never changes within a version (web/first.json, made with the page) or is a file kept here
  // (the settings): the page shows itself at once, and only a real piece of work waits for Python
  let startedOk;
  const started = new Promise(ok => { startedOk = ok; });
  const json = body => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
  const file = name => realFetch(new URL(`web/${name}?v=${encodeURIComponent(CFG.version)}`, here)).then(r => r.ok ? r.json() : Promise.reject(new Error(name)));
  let first = null;
  async function early(path, query) {
    const kept = await started;  // the files this browser kept
    if (path === "/api/boot") {
      const own = kept.find(([p]) => p.endsWith("/settings.json"));
      const values = own ? JSON.parse(dec.decode(own[1])) : {};
      if (!values || typeof values !== "object" || Array.isArray(values)) return null;
      return json({ version: CFG.version, prefs: { file: own ? own[0] : "", values } });
    }
    if (path === "/api/names") return json(await file(`names/${new URLSearchParams(query).get("lang") || "en"}.json`));
    if (path === "/api/catalog" || path === "/api/mall/options") {
      const all = await (first ||= file("first.json"));
      return json(path === "/api/catalog" ? { ...all[path], cpu_count: cores } : all[path]);
    }
    return null;
  }
  // ---- end of answers before Python ----
  async function ask(path, query, opts) {
    if (!isReady && (opts.method || "GET").toUpperCase() === "GET") {
      const got = await early(path, query).catch(() => null);  // anything odd: Python answers it
      if (got) return got;
    }
    await ready;
    stopFor(path);
    const headers = {};
    new Headers(opts.headers || {}).forEach((v, k) => { headers[k] = v; });
    const bodyText = opts.body == null ? null : typeof opts.body === "string" ? opts.body : await new Response(opts.body).text();
    return new Promise(resolve => {
      const id = nextId++;
      // a save or a setting is answered only when the browser really kept it
      const writes = (opts.method || "GET").toUpperCase() !== "GET" && /\/api\/(saves|settings)(\/|$)/.test(path);
      waiting.set(id, { resolve, writes });
      queue.push({ id, method: (opts.method || "GET").toUpperCase(), path, query, headers, bodyText });
      pump();
    });
  }
  window.fetch = (input, opts) => {
    const url = new URL(typeof input === "string" ? input : input.url, location.href);
    const at = url.pathname.indexOf("/api/");
    if (url.origin === location.origin && at >= 0 && !url.pathname.includes("/api/icon/")) {
      return ask(url.pathname.slice(at), url.search.slice(1), opts || (typeof input === "string" ? {} : input));
    }
    return realFetch(input, opts);
  };

  function onWorker(e) {
    const m = e.data;
    if (m.type === "progress") progress(m.text, m.part);
    else if (m.type === "ready") { progress("start", 1); isReady = true; slim = false; closeBox(); readyOk(); }
    else if (m.type === "failed") fail(m.error);
    else if (m.type === "took") pump();
    else if (m.type === "files") {
      const prev = keeping || Promise.resolve(true);
      keeping = prev.then(() => keep(m.put, m.gone));
    }
    else if (m.type === "response") {
      const r = waiting.get(m.id), kept = keeping;
      waiting.delete(m.id);
      const reply = ok => r.resolve(ok !== false ? new Response(m.body, { status: m.status, headers: JSON.parse(m.headers || "{}") })
        : new Response(JSON.stringify({ detail: "The browser could not keep it." }), { status: 507 }));
      if (r) r.writes && kept ? kept.then(reply) : reply();
      pump();
    } else if (m.type === "engine" || m.type === "sim") {
      (m.type === "sim" ? runSim : runEngine)(m.task, m.kind).catch(err => JSON.stringify({ error: String(err) })).then(text => {
        let bytes = enc.encode(text);
        if (bytes.length > engineBytes.length) bytes = enc.encode(JSON.stringify({ error: "the engine's answer is too big" }));
        engineBytes.set(bytes);
        engineCtl[1] = bytes.length;
        Atomics.store(engineCtl, 0, 1);
        Atomics.notify(engineCtl, 0);
      });
    }
  }

  async function start() {
    // Memory shared between threads needs a page isolated from other sites; GitHub Pages gets it from sw.js
    if (!window.crossOriginIsolated) {
      if (!("serviceWorker" in navigator)) return fail(w("isolation"));
      const tried = sessionStorage.getItem("bp_studio_isolate");
      try {
        await navigator.serviceWorker.register(new URL("sw.js", here));
        await navigator.serviceWorker.ready;
      } catch (_) { return fail(w("isolation")); }
      if (tried) return fail(w("isolation"));
      sessionStorage.setItem("bp_studio_isolate", "1");
      location.reload();
      return;
    }
    sessionStorage.removeItem("bp_studio_isolate");
    progress("python", 0.02);
    const shared = (n) => new SharedArrayBuffer(8 + n);
    const inboxBuf = shared(8 << 20), engineBuf = shared(64 << 20);
    inbox = new Int32Array(inboxBuf, 0, 2); inboxBytes = new Uint8Array(inboxBuf, 8);
    engineCtl = new Int32Array(engineBuf, 0, 2); engineBytes = new Uint8Array(engineBuf, 8);
    const compiled = name => WebAssembly.compileStreaming(realFetch(new URL(`web/${name}?v=${CFG.version}`, here)));
    const keptNow = keptFiles().then(files => { startedOk(files); return files; });
    const [module, sim, files] = await Promise.all([compiled("engine.wasm"), compiled("simulator.wasm"), keptNow]);
    engineModule = module;
    simModule = sim;
    merger = await WebAssembly.instantiate(module, { env: { now_ms: () => performance.now() } });
    py = new Worker(new URL(`web/py-worker.js?v=${encodeURIComponent(CFG.version)}`, here), { type: "module" });
    py.onmessage = onWorker;
    py.onerror = e => fail(e.message || "worker error");
    py.postMessage({ type: "init", inbox: inboxBuf, engine: engineBuf, pyodide: CFG.pyodide, highs: CFG.highs,
      bundle: new URL(`web/bundle.zip?v=${CFG.version}`, here).href, files, cores });
  }
  const go = () => start().catch(e => fail(String(e && e.message || e)));
  if (document.body) go(); else document.addEventListener("DOMContentLoaded", go);
})();
