// "Report a problem": the text of a new issue on GitHub, shown and editable before anything leaves the page.
// The page sends nothing: the button is a plain link to GitHub's form, and the player submits it there.

// ---- the text of a report ----
const ISSUE_FORM = "https://github.com/Mopigcraft/Blueprint-Studio/issues/new", ISSUE_MOST = 7000;  // characters of the address
// Paths of the disk hold user names. From where one starts, the rest of the line goes (up to a quote): a name may hold spaces
function withoutPaths(text) {
  const rest = "[^\\n\"<>|*?]*";
  const starts = [
    "file:/",
    "(?<![A-Za-z])[A-Za-z]:[\\\\/]",                  // C:\ and C:/
    "\\\\\\\\[^\\\\/\\s]",                            // \\server\share
    "(?:%[A-Za-z_()0-9]+%|\\$[A-Za-z_]+|~)[\\\\/]",   // %APPDATA%\  $HOME/  ~/
    "(?<![\\w.:/\\\\-])/(?!api/|static/)[^/\\s\"'<>]+/",  // /home/name/...
    "(?<![A-Za-z])(?:Users|home)[\\\\/]+",            // the tail of a path without its drive
  ];
  return String(text).replace(new RegExp(`(?:${starts.join("|")})${rest}`, "gi"), "[path]");
}
// A half of a character pair cannot stand in an address
const whole = text => String(text).replace(/[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g, "�");
const CUT_NOTE = "\n\n[Cut here: the rest did not fit into the address. Paste it below.]";
// {url, rest}: the address of the filled in form, at most `most` characters, and what did not fit into it
function issueAddress(title, body, most = ISSUE_MOST) {
  const start = `${ISSUE_FORM}?title=${encodeURIComponent(Array.from(whole(title)).slice(0, 120).join(""))}&body=`;
  const chars = Array.from(whole(body));
  const at = (n, note) => start + encodeURIComponent(chars.slice(0, n).join("") + note);
  if (chars.length <= most && at(chars.length, "").length <= most) return {url: at(chars.length, ""), rest: ""};
  let fits = 0, over = Math.min(chars.length, most);
  while (fits < over) {
    const mid = Math.ceil((fits + over) / 2);
    if (at(mid, CUT_NOTE).length <= most) fits = mid; else over = mid - 1;
  }
  return {url: at(fits, CUT_NOTE), rest: chars.slice(fits).join("")};
}
// ---- end of the text of a report ----

const pageErrors = [];
const noteError = text => { if (text) { pageErrors.push(String(text).slice(0, 600)); pageErrors.splice(0, pageErrors.length - 3); } };
window.addEventListener("error", e => noteError(e.message));
window.addEventListener("unhandledrejection", e => noteError(e.reason && (e.reason.message || e.reason)));

// What the page says went wrong, as far as it says anything
function errorsNow() {
  const said = [];
  if (currentSim && currentSim.error) said.push(currentSim.error);
  if (!el("noResult").classList.contains("hidden")) said.push(el("noResultWhy").textContent);
  for (const id of ["statusTxt", "mlStatus", "owStatus"]) if (el(id).classList.contains("bad")) said.push(el(id).textContent);
  return [...new Set([...said, ...pageErrors].filter(Boolean))].map(withoutPaths);
}

function reportText() {
  const v = linkValues(), edition = window.BP_WEB ? "browser" : window.BP_HELPER ? "browser page with the helper" : "desktop";
  const settings = Object.entries(v).map(([k, x]) => `- ${k}: ${Array.isArray(x) ? x.join(", ") || "-" : x}`);
  const errors = errorsNow();
  return [
    "**What happened?**", t("rp_here"), "",
    `**Version:** ${catalog.version} (${edition}), mode: ${mallPrefs().mode}, language: ${currentLang}`,
    "**Error message:**", errors.length ? errors.join("\n") : "none shown", "",
    `**Link with these settings:** ${linkAddress()}`, "",
    "**Settings of the search:**", ...settings,
  ].join("\n");
}

let reportBlueprint = "";  // the block added to the text by the tick
function renderReport() {
  const {url, rest} = issueAddress(el("rpTitle").value, el("rpText").value);
  el("rpOpen").href = url;
  el("rpCut").classList.toggle("on", !!rest);
  el("rpRest").dataset.rest = rest;
}
async function openReport() {
  await ready;
  for (const d of document.querySelectorAll("dialog[open]")) d.close();
  reportBlueprint = "";
  el("rpBlueprint").checked = false;
  el("rpBlueprintRow").hidden = !(shownSim() && bpState) || mallPrefs().mode !== "line";
  el("rpTitle").value = `Problem: ${selectedRecipe}`;
  el("rpText").value = reportText();
  renderReport();
  openDlg("dlgReport");
  const text = el("rpText"), from = text.value.indexOf(t("rp_here"));
  if (!touchOnly()) text.focus();  // on a phone the keyboard would cover the window
  if (from >= 0) text.setSelectionRange(from, from + t("rp_here").length);  // the first words replace the hint
  text.scrollTop = 0;
}

el("rpBlueprint").onchange = async () => {
  const text = el("rpText");
  if (el("rpBlueprint").checked) {
    let bp = "";
    try { bp = await shownString(); } catch (err) { console.error(err); }
    if (!bp || !el("rpBlueprint").checked) { el("rpBlueprint").checked = false; return; }
    reportBlueprint = `\n\n**Blueprint:**\n\`\`\`\n${bp}\n\`\`\``;
    text.value += reportBlueprint;
  } else {
    text.value = text.value.replace(reportBlueprint, "");
  }
  renderReport();
};
el("rpTitle").oninput = el("rpText").oninput = renderReport;
el("rpCopy").onclick = () => copyText(el("rpCopy"), async () => el("rpText").value);
el("rpRest").onclick = () => copyText(el("rpRest"), async () => el("rpRest").dataset.rest);
el("btnReport").onclick = openReport;
el("btnReportNone").onclick = openReport;
