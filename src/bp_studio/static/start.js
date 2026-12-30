// The first opening of the page starts with the choice of mode; later the page opens in the mode it was left in.
// Loaded after the scripts of all modes. A kept mode that is gone (the first base, until 1.5.4) shows the choice again,
// and so does one that is hidden for now (balancers).
el("btnModeName").textContent = t("md_line");
if (PREFS.mall && ["mall", "line", "own", "power", "platform", "scrap", "upgrades"].includes(PREFS.mall.mode)) pickMode(PREFS.mall.mode);
else showModePick();
