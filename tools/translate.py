"""Translate the words of Blueprint Studio with Gemini, through the Antigravity CLI `agy` (1.0.0).

    python tools/translate.py de fr es-ES pt-BR ja zh-CN     # every word anew
    python tools/translate.py de --missing                    # only keys the language lacks (after new words in en.js)

English (static/lang/en.js) is the source and Polish (pl.js, the author's language) shows what a word means. Gemini gets
the app, the tone, and a glossary from Factorio's own translation of the game (read from the installed game), so that
an inserter is called what the game calls it. Every answer is checked: the same keys, the same {placeholders}, the same
HTML tags; what fails is asked again once, what fails twice stays English (and is listed). The messages with code
(`say`) are written as JavaScript and run once on sample values before they are kept.

Writes static/lang/<code>.js and words/<code>.json (the texts the server writes into books and malls).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "bp_studio" / "static"
WORDS = ROOT / "src" / "bp_studio" / "words"
sys.path.insert(0, str(ROOT / "src"))

NAMES = {"de": "German", "fr": "French", "es-ES": "Spanish (Spain)", "pt-BR": "Portuguese (Brazil)", "ja": "Japanese",
         "zh-CN": "Simplified Chinese"}
CHUNK = 60  # keys at most in one question
CHARS = 14000  # and this much text: the whole question goes on the command line (Windows: 32767 characters)
EMPTY = Path(__file__).resolve().parents[1] / ".translate-tmp"  # an empty folder to run in: Gemini sees no files
PLACE = re.compile(r"\{\w+\}")
TAG = re.compile(r"</?[a-z]+[^>]*>")

APP = """Blueprint Studio is a free, open-source desktop tool for the game Factorio 2.1 with the Space Age expansion. The
player picks a product and a rate; the tool lays out machines, belts, inserters, pipes, beacons and power poles, tests
the layout in the real game and gives a blueprint string. It also builds "malls" (rows of machines that keep chests of
buildings full). The page has a production-line mode, a mall mode, saved layouts, a ranking against layouts made by
people, tips, and a live chart of the search.

Tone: plain, short, friendly words for players; informative, never preachy; no marketing. Keep the same meaning and
length as the English. Use the names Factorio itself uses in this language (the glossary below is from the game's
official translation); keep "Blueprint Studio", "Factorio", "Space Age", "Factorio Prints", "Ctrl+F", "Esc" and similar
key names as they are. Keep every {placeholder} exactly, keep HTML tags, keep "\\n" line breaks, keep symbols like ×, →, %,
/s. Units: "tiles" are the squares of the game map."""


def _node_dump() -> dict:
    """en.js and pl.js as JSON; functions as {"__fn__": source}."""
    script = r"""
const fs = require("fs");
global.I18N = {};
for (const f of process.argv.slice(1)) eval(fs.readFileSync(f, "utf8"));
const ser = v => typeof v === "function" ? {__fn__: v.toString()} : v && typeof v === "object" ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, ser(x)])) : v;
process.stdout.write(JSON.stringify(ser(I18N)));
"""
    out = subprocess.run(["node", "-e", script, str(STATIC / "lang" / "en.js"), str(STATIC / "lang" / "pl.js")],
                         capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(out.stdout)


def _flat(d: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in d.items():
        if isinstance(v, dict) and "__fn__" not in v:
            out.update(_flat(v, f"{prefix}{k}."))
        elif isinstance(v, str):
            out[prefix + k] = v
    return out


def _glossary(lang: str) -> str:
    """English name -> the game's name in `lang`, for the buildings and items the page talks about."""
    from bp_studio.locale_names import names

    en, there = names("en"), names(lang)
    ids = ["assembling-machine-1", "assembling-machine-2", "assembling-machine-3", "inserter", "long-handed-inserter",
           "fast-inserter", "bulk-inserter", "stack-inserter", "transport-belt", "fast-transport-belt", "express-transport-belt",
           "turbo-transport-belt", "underground-belt", "splitter", "pipe", "pipe-to-ground", "beacon", "speed-module",
           "productivity-module", "efficiency-module", "quality-module", "small-electric-pole", "medium-electric-pole",
           "big-electric-pole", "substation", "iron-chest", "steel-chest", "requester-chest", "passive-provider-chest",
           "buffer-chest", "storage-chest", "electromagnetic-plant", "foundry", "chemical-plant", "oil-refinery",
           "cryogenic-plant", "electric-furnace", "iron-plate", "copper-plate", "steel-plate", "iron-gear-wheel",
           "copper-cable", "electronic-circuit", "advanced-circuit", "processing-unit", "lubricant", "sulfuric-acid",
           "water", "molten-iron", "lava", "stone", "coal", "plastic-bar", "battery", "engine-unit", "rocket-silo",
           "constant-combinator", "roboport", "logistic-robot", "construction-robot", "display-panel"]
    rows = [f"{en[i]} = {there[i]}" for i in ids if i in en and i in there]
    return "\n".join(rows)


def _ask(prompt: str) -> str:
    exe = shutil.which("agy") or shutil.which("agy.exe")
    if not exe:
        sys.exit("The Antigravity CLI (agy) is not installed or not signed in (agy login).")
    EMPTY.mkdir(exist_ok=True)
    run = subprocess.run([exe, "--sandbox", "--disable-slash-commands", "-p", prompt], capture_output=True, text=True,
                         encoding="utf-8", timeout=900, cwd=EMPTY)
    return run.stdout


def _json_in(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON in the answer")
    return json.loads(m.group(0))


def _same_shape(src: str, dst: str) -> bool:
    return (isinstance(dst, str) and dst.strip() != "" and sorted(PLACE.findall(src)) == sorted(PLACE.findall(dst))
            and sorted(TAG.findall(src)) == sorted(TAG.findall(dst)) and src.count("\n") == dst.count("\n"))


def _translate_strings(lang: str, en: dict[str, str], pl: dict[str, str], gloss: str) -> tuple[dict[str, str], list[str]]:
    done: dict[str, str] = {}
    keys = list(en)
    for attempt in range(2):
        todo = [k for k in keys if k not in done]
        parts: list[list[str]] = [[]]
        for k in todo:
            size = sum(len(en[x]) + len(pl.get(x, "")) for x in parts[-1]) + len(en[k]) + len(pl.get(k, ""))
            if parts[-1] and (len(parts[-1]) >= CHUNK or size > CHARS):
                parts.append([])
            parts[-1].append(k)
        for a, part in enumerate(p for p in parts if p):
            items = {k: {"en": en[k], **({"pl": pl[k]} if k in pl else {})} for k in part}
            prompt = (f"{APP}\n\nGlossary (English = {NAMES[lang]}, from the game):\n{gloss}\n\n"
                      f"Translate the \"en\" text of every key below into {NAMES[lang]}. \"pl\" is the same text in Polish, "
                      "only to show the meaning. Keys ending in \"_forms\" hold the forms of one word for counts: give the "
                      f"plural categories {NAMES[lang]} has (Unicode CLDR: one, few, many, other; Japanese and Chinese: "
                      "other only), each the word alone.\n"
                      "Answer with one JSON object only: the same keys, each with its translation as a string.\n\n"
                      + json.dumps(items, ensure_ascii=False, indent=1))
            try:
                got = _json_in(_ask(prompt))
            except (ValueError, subprocess.TimeoutExpired) as exc:
                print(f"  {lang}: part {a + 1} failed ({exc})", flush=True)
                continue
            for k in part:
                v = got.get(k)
                if isinstance(v, str) and (k.split(".")[0].endswith("_forms") or _same_shape(en[k], v)):
                    done[k] = v
            print(f"  {lang}: {len(done)}/{len(keys)}", flush=True)
    return done, [k for k in keys if k not in done]


def _forms(flat: dict[str, str]) -> dict:
    """Back into nested objects (lists.normal -> {"lists": {"normal": ...}})."""
    out: dict = {}
    for k, v in flat.items():
        node = out
        *path, last = k.split(".", 1)  # one level: lists.normal, groups.Circuits & Modules
        for p in path:
            node = node.setdefault(p, {})
        node[last] = v
    return out


CHECK_SAY = r"""
const fs = require("fs");
global.I18N = {en: {}}; global.currentLang = "x";
const src = fs.readFileSync(0, "utf8");
const say = eval("(" + src + ")");
const itemName = s => String(s), entName = s => String(s), listName = s => String(s), flowText = s => String(s);
const fmtNum = (v, d) => Number(v).toFixed(d || 0), fieldsOf = n => `${n} tiles`, plural = () => "x", pluralPl = (n, a) => a, t = k => k;
global.itemName = itemName; global.entName = entName; global.listName = listName; global.flowText = flowText;
global.fmtNum = fmtNum; global.fieldsOf = fieldsOf; global.plural = plural; global.pluralPl = pluralPl; global.t = t;
const sample = new Proxy({}, {get: (_, k) => k === "recipes" ? ["iron-plate"] : k === "items" ? {"iron-plate": 1.5} : k === "tall" || k === "dual" ? 2 :
  ["problem", "recipe", "machine", "belt", "preset"].includes(k) ? "iron-plate" : 3});
const bad = [];
for (const [k, f] of Object.entries(say)) {
  try { const r = f(sample); if (!Array.isArray(r) || typeof r[0] !== "string" || !r[0]) bad.push(k); } catch (e) { bad.push(k + ": " + e.message); }
}
process.stdout.write(JSON.stringify({keys: Object.keys(say), bad}));
"""


def _translate_say(lang: str, pl_say: dict, gloss: str) -> str | None:
    """The messages with code, as a JavaScript object literal, checked on sample values; None when it fails."""
    src = "{\n" + "\n".join(f"  {k}: {v['__fn__']}," for k, v in pl_say.items()) + "\n}"
    prompt = (f"{APP}\n\nGlossary (English = {NAMES[lang]}, from the game):\n{gloss}\n\n"
              f"Below is a JavaScript object of arrow functions that build messages in Polish from values `a`. Write the "
              f"same object for {NAMES[lang]}: the same keys, the same arguments and helper calls (itemName, entName, "
              "listName, fmtNum, fieldsOf, flowText), each function returning an array of one or two strings like the "
              f"original. Replace pluralPl(n, one, few, many) with plural forms right for {NAMES[lang]} (for example "
              "n === 1 ? \"...\" : \"...\", or the word alone where the language has no plural). Answer with the object "
              "literal only, starting with { and ending with }, no comments, no other text.\n\n" + src)
    for _ in range(2):
        answer = _ask(prompt)
        m = re.search(r"\{.*\}", answer, re.S)
        if not m:
            continue
        code = m.group(0)
        run = subprocess.run(["node", "-e", CHECK_SAY], input=code, capture_output=True, text=True, encoding="utf-8")
        try:
            res = json.loads(run.stdout)
        except ValueError:
            continue
        if not res["bad"] and sorted(res["keys"]) == sorted(pl_say):
            return code
        print(f"  {lang}: messages with code failed: {res['bad'][:3]}", flush=True)
    return None


def _js_value(v, ind: int = 0) -> str:
    pad = "  " * ind
    if isinstance(v, dict):
        rows = [f"{pad}  {k if re.fullmatch(r'[A-Za-z_$][\w$]*', k) else json.dumps(k, ensure_ascii=False)}: {_js_value(x, ind + 1)},"
                for k, x in v.items()]
        return "{\n" + "\n".join(rows) + f"\n{pad}}}"
    return json.dumps(v, ensure_ascii=False)


def run(lang: str, missing_only: bool) -> None:
    data = _node_dump()
    en, pl = _flat(data["en"]), _flat(data["pl"])
    # the English of what only the Polish file has: server messages (dyn) are said in English by the server
    dyn_src = list((data["pl"].get("dyn") or {}))
    for i, src in enumerate(dyn_src):
        en[f"dyn#{i}"] = src
    gloss = _glossary(lang)
    old: dict[str, str] = {}
    out = STATIC / "lang" / f"{lang}.js"
    if missing_only and out.exists():
        old = _flat(json.loads(subprocess.run(["node", "-e", "global.I18N={};eval(require('fs').readFileSync(0,'utf8'));"
                                                "const v=Object.values(I18N)[0];process.stdout.write(JSON.stringify(v,(k,x)=>typeof x==='function'?undefined:x))"],
                                               input=out.read_text(encoding="utf-8"), capture_output=True, text=True,
                                               encoding="utf-8", check=True).stdout))
    # the server messages it already has stay too, found again by their English
    place = {src: i for i, src in enumerate(dyn_src)}
    old = {f"dyn#{place[k[4:]]}" if k.startswith("dyn.") else k: v for k, v in old.items() if not k.startswith("dyn.") or k[4:] in place}
    todo = {k: v for k, v in en.items() if k not in old}
    print(f"{lang}: {len(todo)} words to translate", flush=True)
    done, failed = _translate_strings(lang, todo, pl, gloss)
    both = {**old, **done}
    dyn = {dyn_src[int(k[4:])]: v for k, v in both.items() if k.startswith("dyn#")}
    words = _forms({k: v for k, v in both.items() if not k.startswith("dyn#")})
    if dyn:
        words["dyn"] = dyn
    text = out.read_text(encoding="utf-8") if missing_only and out.exists() else ""
    kept = re.search(r"^  say: (\{.*?^ *\}),$", text, re.M | re.S)
    has = set(re.findall(r"^ +(\w+):", kept.group(1), re.M)) if kept else set()
    say = kept.group(1) if kept and set(data["pl"]["say"]) <= has else _translate_say(lang, data["pl"]["say"], gloss)
    body = _js_value(words)
    if say:
        body = body[:-1] + f"  say: {say},\n}}"
    out.write_text(f"// Words of the page: {lang}. Made by tools/translate.py from en.js (Gemini, glossary from the game).\n"
                   f"I18N[{json.dumps(lang)}] = {body};\n", encoding="utf-8")
    # the server's own words
    from bp_studio.book import TEXT as BOOK
    from bp_studio.mall import TEXT as MALL
    from bp_studio.mall_blocks import TEXT as BLOCKS
    from bp_studio.scrap_order import TEXT as SCRAP

    # with --missing, the words it already has stay as they are: a new pass would only say them differently
    path = WORDS / f"{lang}.json"
    old = json.loads(path.read_text(encoding="utf-8")) if missing_only and path.exists() else {}
    server: dict = dict(old)
    for name, table in (("book", BOOK["en"]), ("mall", MALL["en"]), ("mall_blocks", BLOCKS["en"]), ("scrap", SCRAP["en"])):
        have = old.get(name, {})
        todo_s = {f"{name}.{k}": v for k, v in table.items() if k not in have}
        got, _bad = _translate_strings(lang, todo_s, {}, gloss) if todo_s else ({}, [])
        server[name] = {k: have.get(k) or got.get(f"{name}.{k}", v) for k, v in table.items()}
    WORDS.mkdir(exist_ok=True)
    (WORDS / f"{lang}.json").write_text(json.dumps(server, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{lang}: done; English left for {len(failed)} keys{': ' + ', '.join(failed[:10]) if failed else ''}"
          f"{'; messages with code stay English' if not say else ''}", flush=True)


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    bad = [a for a in args if a not in NAMES]
    if not args or bad:
        sys.exit(__doc__ if not args else f"Unknown language: {', '.join(bad)}. Known: {', '.join(NAMES)}")
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda l: run(l, "--missing" in sys.argv), args))


if __name__ == "__main__":
    main()
