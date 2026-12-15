"use strict";

const $ = id => document.getElementById(id);
const dictionary = JSON.parse($("dictionary").textContent);
const locale = document.documentElement.lang;
const listSeparator = ["zh-CN", "ja"].includes(locale) ? "、" : ", ";
function t(key, ...values) {
  const text = dictionary.messages[key] ?? key;
  if (locale === "en" && key === "{0} 杀" && values[0] === 1) return "1 kill";
  return text.replace(/\{(\d+)\}/g, (_, index) => values[index]);
}

const state = { demos: [], saved: [], presets: [], results: [], timelines: [],
  detail: null, page: 0, playerRequest: 0, queryRequest: 0, weapons: [],
  playbackSource: null, playbackRequest: 0,
  view: location.pathname === "/demos" ? "demos" : "search",
  demoPage: 0, demoSelection: new Set(), demoDetail: null, pendingRemoval: [], linkDemo: null,
  parsingDemos: false };
const pageSize = 9;
const renderLimit = 100;
const resultBatch = { ids: new Set(), submitted: new Set(), edits: new Map(), scope: null };
const demoPageSize = 12;
const sourceLabels = { linked: t("已关联"), missing: t("文件缺失"), unlinked: t("未关联") };
const filter = $("filters");
const params = () => new URLSearchParams(new FormData(filter));
let toastTimer;

function node(tag, name, content) {
  const element = document.createElement(tag);
  if (name) element.className = name;
  if (content !== undefined) element.textContent = content;
  return element;
}

function action(label, className, handler) {
  const button = node("button", className, label);
  button.type = "button";
  button.addEventListener("click", handler);
  return button;
}

async function api(url, method = "GET", data = null) {
  const headers = { "X-Clip-Workbench": "1", "X-Clip-Language": locale, "X-Clip-Library": document.body.dataset.library };
  if (data && !(data instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    data = JSON.stringify(data);
  }
  const response = await fetch(url, { method, headers, body: data });
  const json = await response.json().catch(() => null);
  if (!response.ok) {
    const error = new Error(json?.error || t("操作失败，请重试。"));
    error.data = json;
    throw error;
  }
  return json;
}

function toast(message, error = false) {
  const box = $("toast");
  box.textContent = message;
  box.classList.toggle("error", error);
  box.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { box.hidden = true; }, 4800);
}

function message(id, text, isError = false) {
  $(id).textContent = text;
  $(id).classList.toggle("error", isError);
}

function setOptions(select, list, selected, emptyLabel) {
  select.replaceChildren();
  if (emptyLabel !== undefined) select.add(new Option(emptyLabel, ""));
  for (const [value, label] of list) select.add(new Option(label, value));
  if ([...select.options].some(option => option.value === String(selected))) select.value = String(selected);
}

function clock(tick, interval, precise = true) {
  if (!interval) return "tick " + tick;
  const total = precise ? Math.round(tick * interval * 1000) : Math.round(tick * interval) * 1000;
  const minutes = Math.floor(total / 60000);
  const seconds = Math.floor(total / 1000) % 60;
  const pad = (value, digits) => String(value).padStart(digits, "0");
  return pad(minutes, 2) + ":" + pad(seconds, 2) + (precise ? "." + pad(total % 1000, 3) : "");
}

function spanLabel(clip) {
  const span = clip.last - clip.first;
  if (!span && clip.kills.length > 1) return t("同 tick");
  if (!span) return t("单次击杀");
  return clip.interval ? (span * clip.interval).toFixed(3) + t(" 秒") : span + " ticks";
}

const mapLabel = name => name === "未知地图" ? t("未知地图") : name;

async function loadLibrary(preferred) {
  const { demos } = await api("/api/library");
  $("lookup-results").replaceChildren();
  message("lookup-message", "");
  state.demos = demos;
  const knownIds = new Set(demos.map(demo => demo.id));
  state.demoSelection = new Set([...state.demoSelection].filter(id => knownIds.has(id)));
  const initial = demos.find(demo => demo.format >= 2)?.id || demos[0]?.id || "";
  const previous = $("demo").options.length ? $("demo").value : initial;
  const selected = preferred ?? previous;
  setOptions($("demo"), demos.map(demo => [demo.id, demo.name]), selected === "" || knownIds.has(Number(selected)) ? selected : initial, t("全部录像"));
  const maps = [...new Set(demos.map(demo => demo.map))].sort();
  setOptions($("map"), maps.map(map => [map, mapLabel(map)]), $("map").value, t("全部地图"));
  $("library-count").textContent = t("{0} 份本地录像", demos.length);
  $("first-demo").hidden = Boolean(demos.length);
  $("workspace").hidden = !demos.length;
  $("demo").disabled = !demos.length;
  renderDemos();
  if (state.view !== "demos") await loadPlayers($("demo").value === previous ? $("player").value : "");
}

function weaponOptionName(weapon) {
  const name = weapon.en && weapon.en !== weapon.label ? weapon.label + " · " + weapon.en : weapon.label;
  if (weapon.id.startsWith("item:")) return name + " · #" + weapon.id.slice(5);
  return weapon.id.startsWith("weapon:") || weapon.id === name ? name : name + " · " + weapon.id;
}

function showWeapon(id) {
  $("weapon").value = id;
  const option = state.weapons.find(weapon => weapon.id === id);
  $("weapon-text").value = option ? weaponOptionName(option) : id;
  $("weapon-text").setCustomValidity("");
}

function renderWeapons(weapons) {
  state.weapons = weapons;
  const options = weapons.map(weapon => {
    const option = node("option");
    option.value = weaponOptionName(weapon);
    return option;
  });
  $("weapon-options").replaceChildren(...options);
  showWeapon($("weapon").value);
}

function setWeaponFromInput() {
  const field = $("weapon-text");
  const value = field.value.trim().toLocaleLowerCase();
  if (!value) {
    showWeapon("");
    return true;
  }
  const keys = weapon => [weaponOptionName(weapon), weapon.id, weapon.label, weapon.en, ...(weapon.aliases || []),
    ...(weapon.id.startsWith("item:") ? [weapon.id.slice(5), "#" + weapon.id.slice(5)] : [])]
    .filter(Boolean).map(key => key.toLocaleLowerCase());
  const exact = state.weapons.find(weapon => weaponOptionName(weapon).toLocaleLowerCase() === value);
  const direct = state.weapons.find(weapon => weapon.id.toLocaleLowerCase() === value);
  const matching = state.weapons.filter(weapon => keys(weapon).includes(value));
  const partial = matching.length ? matching : state.weapons.filter(weapon => keys(weapon).some(key => key.includes(value)));
  const families = matching.filter(weapon => weapon.id.startsWith("weapon:"));
  const chosen = exact || direct || (families.length === 1 ? families[0] : null) ||
    (partial.length === 1 ? partial[0] : null);
  if (chosen) {
    showWeapon(chosen.id);
    return true;
  }
  field.setCustomValidity(partial.length ? t("有多个匹配，请从武器建议中选择。") : t("这个玩家的录像中没有找到该武器。"));
  field.reportValidity();
  return false;
}

// The select owns the submitted ID. Search text never becomes a query parameter.
const playerSelect = $("player");
const playerInput = $("player-search");
const playerPopup = $("player-popup");
const playerList = $("player-options");
let playerChoices = [], activePlayer = -1;

function playerKey(value) {
  return value.normalize("NFKC").trim().toLowerCase();
}

function playerChoice(player, recorder) {
  const local = player.id.startsWith("u:");
  const number = local ? "#" + player.id.slice(2) : "";
  const badge = player.id === recorder ? t("录制者") : "";
  const steam = player.steam ? "Steam " + player.steam : "";
  const info = [badge, local ? number : t("{0} 份录像", player.demos), steam].filter(Boolean).join(" · ");
  const label = player.name + " · " + (local ? badge || number : info);
  const aliases = player.aliases || [];
  const keys = [player.name, badge, number, player.id, player.id.slice(2), ...aliases];
  if (/^\d+$/.test(player.steam)) {
    keys.push("[U:1:" + player.steam + "]", String(76561197960265728n + BigInt(player.steam)));
    if (local) keys.push(String(player.steam));
  }
  return {id: player.id, name: player.name, label, info, aliases, keys: keys.filter(Boolean).map(playerKey)};
}

function closePlayers() {
  playerPopup.hidden = true;
  playerInput.setAttribute("aria-expanded", "false");
  $("player-toggle").setAttribute("aria-label", t("展开玩家名单"));
  playerInput.removeAttribute("aria-activedescendant");
  playerInput.value = playerSelect.value ? playerSelect.selectedOptions[0].text : "";
  activePlayer = -1;
}

function highlightPlayer(index) {
  const rows = playerList.children;
  rows[activePlayer]?.classList.remove("active");
  activePlayer = index;
  const row = rows[index];
  if (!row) {
    playerInput.removeAttribute("aria-activedescendant");
    return;
  }
  row.classList.add("active");
  playerInput.setAttribute("aria-activedescendant", row.id);
  const dy = row.getBoundingClientRect().top - playerList.getBoundingClientRect().top;
  if (dy < 0) playerList.scrollTop += dy;
  else if (dy + row.offsetHeight > playerList.clientHeight) {
    playerList.scrollTop += dy + row.offsetHeight - playerList.clientHeight;
  }
}

function filterPlayers() {
  const term = playerKey(playerInput.value);
  const groups = [[], [], []];
  for (const player of playerChoices) {
    const rank = !term || player.keys.includes(term) ? 0 :
      player.keys.some(key => key.startsWith(term)) ? 1 :
      player.keys.some(key => key.includes(term)) ? 2 : -1;
    if (rank >= 0) groups[rank].push(player);
  }
  const matches = groups.flat();
  const rows = matches.map((player, i) => {
    const row = node("li", "", player.name);
    row.id = "player-option-" + i;
    row.dataset.value = player.id;
    row.setAttribute("role", "option");
    row.setAttribute("aria-selected", String(player.id === playerSelect.value));
    const old = term && !playerKey(player.name).includes(term) &&
      player.aliases.find(name => playerKey(name).includes(term));
    row.append(node("small", "", (old ? t("曾用名 ") + old + " · " : "") + player.info));
    return row;
  });
  playerList.replaceChildren(...rows);
  playerList.scrollTop = 0;
  $("player-count").textContent = matches.length ? t("{0} 名玩家", matches.length) :
    t("没有匹配的玩家，试试昵称或编号");
  playerPopup.hidden = false;
  const bounds = playerInput.getBoundingClientRect();
  playerPopup.classList.toggle("above", bounds.top > 300 && innerHeight - bounds.bottom < 260);
  playerInput.setAttribute("aria-expanded", "true");
  $("player-toggle").setAttribute("aria-label", t("收起玩家名单"));
  highlightPlayer(term && matches.length ? 0 : matches.findIndex(p => p.id === playerSelect.value));
}

function openPlayers() {
  if (!playerPopup.hidden || playerSelect.disabled) return;
  playerInput.value = "";
  filterPlayers();
}

function choosePlayer(row) {
  if (!row) return;
  const previous = playerSelect.value;
  playerSelect.value = row.dataset.value;
  closePlayers();
  playerInput.blur();
  if (previous !== playerSelect.value) playerSelect.dispatchEvent(new Event("change", {bubbles: true}));
}

playerInput.addEventListener("focus", openPlayers);
playerInput.addEventListener("click", openPlayers);
playerInput.addEventListener("input", filterPlayers);
playerInput.addEventListener("blur", closePlayers);
for (const item of [playerList, $("player-toggle")]) {
  item.addEventListener("mousedown", event => event.preventDefault());
}
$("player-toggle").addEventListener("click", () => {
  if (playerPopup.hidden) { playerInput.focus(); openPlayers(); }
  else { closePlayers(); playerInput.blur(); }
});
playerList.addEventListener("click", event => choosePlayer(event.target.closest("[role=option]")));
playerInput.addEventListener("keydown", event => {
  if (event.isComposing || event.keyCode === 229) return;
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    event.preventDefault();
    openPlayers();
    const n = playerList.children.length;
    if (n) highlightPlayer(event.key === "ArrowDown" ? (activePlayer + 1) % n :
      (activePlayer <= 0 ? n - 1 : activePlayer - 1));
  } else if (!playerPopup.hidden && event.key === "Enter") {
    event.preventDefault();
    choosePlayer(playerList.children[activePlayer]);
  } else if (!playerPopup.hidden && event.key === "Escape") {
    event.preventDefault();
    closePlayers();
    playerInput.select();
  }
});

async function loadPlayers(preferred = "") {
  const generation = ++state.playerRequest;
  const id = $("demo").value;
  const demo = state.demos.find(item => String(item.id) === id);
  $("map-field").hidden = Boolean(demo) || !state.demos.length;
  $("map").disabled = $("map-field").hidden;
  playerSelect.disabled = playerInput.disabled = $("player-toggle").disabled = true;
  playerChoices = [];
  playerSelect.replaceChildren();
  closePlayers();
  playerInput.placeholder = t("正在读取玩家…");
  $("submit-search").disabled = true;
  const { players } = await api("/api/players?demo=" + encodeURIComponent(id));
  if (generation !== state.playerRequest) return;
  const recorders = players.filter(player => player.name === demo?.recorder);
  const defaults = recorders.length === 1 ? recorders[0].id : "";
  playerChoices = players.map(player => playerChoice(player, defaults));
  setOptions(playerSelect, playerChoices.map(p => [p.id, p.label]), preferred || defaults || "", t("选择玩家"));
  playerSelect.disabled = playerInput.disabled = $("player-toggle").disabled = !players.length;
  playerInput.placeholder = !players.length ? t("没有可选玩家") :
    demo ? t("搜索昵称、#编号或 Steam ID") : t("搜索昵称、曾用名或 Steam ID");
  closePlayers();
  $("submit-search").disabled = !players.length;
}

function updateMode() {
  const mode = $("mode").value;
  $("seconds-field").hidden = !["fast", "switch"].includes(mode);
  $("k-field").hidden = mode === "single";
  $("k").disabled = $("k-field").hidden;
  $("seconds").disabled = $("seconds-field").hidden;
  $("start").placeholder = $("unit").value === "tick" ? t("起始 Tick") : "00:00";
  $("end").placeholder = $("unit").value === "tick" ? t("结束 Tick") : t("至结尾");
}

function quickView(filters) {
  if (filters.get("mode") === "single") {
    if (!filters.get("highlight")) return "kills";
    if (filters.get("highlight") === "any") return "highlights";
  }
  if (filters.get("mode") === "fast" && !filters.get("highlight") &&
      Number(filters.get("k")) === 3 && Number(filters.get("seconds")) === 8) return "fast";
  return "";
}

function renderQuickViews(summary, filters) {
  const selected = quickView(filters);
  $("quick-views").hidden = false;
  for (const button of $("quick-views").children) {
    const key = button.dataset.view;
    button.querySelector("span").textContent = summary[key];
    button.setAttribute("aria-pressed", key === selected);
  }
}

function clearQuery(text) {
  resetResultBatch();
  $("detail-panel").inert = false;
  $("results").inert = false;
  state.results = [];
  state.timelines = [];
  $("quick-views").hidden = true;
  $("timeline-demo").hidden = true;
  $("highlight-note").hidden = true;
  showDetail(null);
  renderResults(text);
  renderTimeline();
}

function searchNotice(text = "", error = false) {
  message("search-notice", text, error);
  $("search-notice").hidden = !text;
}

function expandFilters(open) {
  $("filter-toggle").setAttribute("aria-expanded", open);
  $("filter-action").textContent = open ? t("收起筛选") : t("修改筛选");
}

$("filter-toggle").addEventListener("click", () =>
  expandFilters($("filter-toggle").getAttribute("aria-expanded") !== "true"));
filter.addEventListener("invalid", () => expandFilters(true), true);

async function query(preferredClipId = null) {
  const generation = ++state.queryRequest;
  searchNotice();
  const count = ["weapon", "method", "class"].filter(id => $(id).value).length;
  $("fine-count").textContent = count ? t(" · 已选 ") + count : "";
  $("filter-scope").textContent = [$("player").selectedOptions[0]?.text, $("demo").selectedOptions[0]?.text].filter(Boolean).join(" · ");
  if (!$("player").value) {
    expandFilters(true);
    clearQuery(t("选择玩家后，可以查询击杀。"));
    renderWeapons([]);
    $("submit-search").textContent = t("查询素材");
    $("submit-search").disabled = $("player").disabled;
    return;
  }
  const searchButton = $("submit-search");
  const filters = params();
  searchButton.disabled = true;
  searchButton.textContent = t("正在查询…");
  $("detail-panel").inert = true;
  $("results").inert = true;
  try {
    const data = await api("/api/search?" + filters);
    if (generation !== state.queryRequest) return;
    const scope = new URLSearchParams(filters);
    scope.delete("sort");
    if (scope.toString() !== resultBatch.scope) resetResultBatch(scope.toString());
    const available = new Set(data.results.filter(clip => clip.interval).map(clip => clip.id));
    resultBatch.ids = new Set([...resultBatch.ids].filter(id => available.has(id)));
    state.results = data.results;
    state.timelines = data.timelines;
    state.page = 0;
    renderQuickViews(data.summary, filters);
    const note = $("highlight-note");
    const coverage = [];
    if (data.older_indexes) coverage.push(t("{0} 份录像需在「Demo 管理」重新解析以补充空中状态。", data.older_indexes));
    if (data.unknown_airborne) coverage.push(t("{0} 次候选击杀的目标空中状态未知。", data.unknown_airborne));
    note.textContent = coverage.join(" ");
    note.hidden = !coverage.length;
    renderWeapons(data.weapons);
    setOptions($("timeline-demo"), data.timelines.map(timeline => [timeline.id, timeline.name]));
    $("timeline-demo").hidden = data.timelines.length < 2;
    const detail = data.results.find(clip => clip.id === (preferredClipId || state.detail?.id)) || data.results[0] || null;
    if (detail) state.page = Math.floor(data.results.indexOf(detail) / pageSize);
    showDetail(detail);
    const empty = data.untimed ? t("有录像缺少 tick 间隔。可改用 Tick 时间段查询逐条击杀。") :
      data.summary.kills ? t("当前条件没有命中片段。可切换到逐条击杀，查看同一范围内的全部记录。") :
        t("这个范围内没有匹配的击杀。请检查玩家、时间段或武器条件。");
    renderResults(empty);
    if (!data.results.length && data.summary.kills) {
      $("results").firstChild.append(action(t("查看 {0} 次击杀", data.summary.kills), "text-button",
        () => selectQuickView("kills")));
    }
    renderTimeline();
    if (data.untimed && data.results.length) toast(t("部分录像缺少 tick 间隔，无法计算秒数。"));
  } catch (error) {
    if (generation === state.queryRequest) {
      clearQuery(t("请修改条件后重新查询。"));
      expandFilters(true);
      searchNotice(error.message, true);
    }
  } finally {
    if (generation === state.queryRequest) {
      searchButton.disabled = $("player").disabled;
      searchButton.textContent = t("查询素材");
      $("detail-panel").inert = false;
      $("results").inert = false;
    }
  }
}

function selectResult(clip) {
  showDetail(clip);
  const page = Math.floor(state.results.indexOf(clip) / pageSize);
  if (page !== state.page) {
    state.page = page;
    renderResults();
  } else {
    for (const button of $("results").querySelectorAll(".result")) {
      const selected = button.dataset.clip === clip.id;
      button.classList.toggle("selected", selected);
      button.setAttribute("aria-pressed", selected);
    }
  }
  renderTimeline();
  if (matchMedia("(max-width: 825px)").matches) $("detail-panel").scrollIntoView({ block: "nearest" });
}

function clipLabel(clip) {
  if (clip.kills.length > 1) return t("{0} 杀", clip.kills.length) + " · " + spanLabel(clip);
  const kill = clip.kills[0];
  const tags = kill.highlights || [];
  const selected = $("highlight").value;
  const tag = tags.includes(selected) ? selected : tags[0];
  return dictionary.highlights[tag] || kill.label;
}

function resetResultBatch(scope = null) {
  resultBatch.scope = scope;
  resultBatch.ids.clear();
  resultBatch.submitted.clear();
  resultBatch.edits.clear();
}

function resultWithCuts(clip) {
  const cuts = resultBatch.edits.get(clip.id) ||
    state.saved.find(item => item.id === clip.id && item.extent === clip.extent);
  return cuts ? {...clip, start: cuts.start, end: cuts.end} : {...clip};
}

function resultBatchBar(page) {
  const bar = node("div", "result-batch");
  bar.setAttribute("role", "group");
  bar.setAttribute("aria-label", t("批量选择查询结果"));
  const label = node("label");
  const pageBox = node("input");
  pageBox.type = "checkbox";
  pageBox.id = "result-page-all";
  const paged = state.results.length > pageSize;
  label.append(pageBox, paged ? t("全选本页") : t("全选"));
  const eligible = state.results.filter(clip => clip.interval);
  const visible = page.filter(clip => clip.interval);
  const pending = () => eligible.filter(clip => !resultBatch.submitted.has(clip.id));
  const all = action("", "text-button", () => pick(pending(), true));
  all.hidden = !paged;
  const clear = action(t("清空"), "text-button", () => {
    resultBatch.ids.clear();
    sync();
  });
  const render = action(t("批量渲染 MP4"), "button primary", () => {
    const clips = state.results.filter(clip => resultBatch.ids.has(clip.id)).map(resultWithCuts);
    openRender(clips, {onSubmitted: submitted => {
      for (const clip of submitted) {
        resultBatch.ids.delete(clip.id);
        resultBatch.submitted.add(clip.id);
      }
      sync();
    }});
  });
  render.id = "render-results";
  const count = node("span", "batch-count");
  count.setAttribute("aria-live", "polite");
  render.append(count);
  bar.append(label, all, clear, render);

  function sync() {
    const ids = resultBatch.ids;
    for (const box of $("results").querySelectorAll(".result-pick input")) {
      box.checked = ids.has(box.value);
      if (resultBatch.submitted.has(box.value)) {
        box.parentElement.title = t("本次查询已提交过此片段，可再次勾选");
      }
    }
    const n = visible.filter(clip => ids.has(clip.id)).length;
    pageBox.disabled = !visible.length;
    pageBox.checked = n > 0 && n === visible.length;
    pageBox.indeterminate = n > 0 && n < visible.length;
    const remaining = pending();
    all.textContent = !remaining.length ? (eligible.length ? t("已全部提交") : t("暂无可选片段")) :
      remaining.length > renderLimit ? t("选满 {0} 段", renderLimit) :
      remaining.length === eligible.length ? t("选全部 {0} 段", remaining.length) : t("选剩余 {0} 段", remaining.length);
    all.title = t("按当前排序跨页选择，跳过本次查询已提交的片段");
    all.disabled = ids.size >= renderLimit || remaining.every(clip => ids.has(clip.id));
    clear.hidden = !ids.size;
    render.disabled = !ids.size;
    count.textContent = ids.size ? t("已选 {0}", ids.size) : "";
    count.hidden = !ids.size;
  }

  function pick(clips, checked) {
    for (const clip of clips) {
      if (!checked) resultBatch.ids.delete(clip.id);
      else if (resultBatch.ids.size < renderLimit) resultBatch.ids.add(clip.id);
      else if (!resultBatch.ids.has(clip.id)) {
        toast(t("每批最多渲染 {0} 段，已选满。其余片段可分批提交。", renderLimit));
        break;
      }
    }
    sync();
  }
  pageBox.onchange = () => pick(visible, pageBox.checked);
  return {bar, pick, sync};
}

function renderResults(empty = t("没有符合条件的击杀。")) {
  const list = $("results");
  const count = state.results.length;
  list.replaceChildren();
  $("result-count").textContent = count;
  $("pagination").hidden = count <= pageSize;
  if (!count) {
    list.append(node("div", "empty", empty));
    return;
  }
  const pages = Math.ceil(count / pageSize);
  $("prev").disabled = state.page === 0;
  $("next").disabled = state.page >= pages - 1;
  $("page-info").textContent = (state.page + 1) + " / " + pages;
  const page = state.results.slice(state.page * pageSize, (state.page + 1) * pageSize);
  const batch = resultBatchBar(page);
  list.append(batch.bar);
  for (const clip of page) {
    const line = node("div", "result-row");
    const pick = node("label", "result-pick");
    const box = node("input");
    box.type = "checkbox";
    box.value = clip.id;
    box.disabled = !clip.interval;
    pick.title = box.disabled ? t("缺少时间基准，请先重新解析录像") : t("加入批量渲染");
    box.setAttribute("aria-label", pick.title + " · " + clip.demo + " · Tick " + clip.first +
      " · " + clip.kills[0].victim);
    box.onchange = () => batch.pick([clip], box.checked);
    pick.append(box);
    const row = action("", "result", () => selectResult(clip));
    row.dataset.clip = clip.id;
    const current = clip.id === state.detail?.id;
    row.classList.toggle("selected", current);
    row.setAttribute("aria-pressed", current);
    const description = node("span");
    const weapons = [...new Set(clip.kills.map(kill => kill.label))].join(" / ");
    const hasHighlight = clip.kills.some(kill => kill.highlights?.length);
    description.append(node("b", hasHighlight ? "highlight-tags" : "", clipLabel(clip)), node("small", "", $("demo").value ?
      (clip.kills.length > 1 ? weapons : [hasHighlight && weapons, clip.kills[0].victim].filter(Boolean).join(" · ")) : clip.demo));
    if (!$("demo").value) description.lastChild.title = clip.demo;
    const role = dictionary.classes[clip.kills[0].klass];
    const badge = clip.kills.length === 1 ? role || t("单杀") : t("{0} 杀", clip.kills.length);
    row.append(node("span", "kill-number", badge),
      description, node("span", "result-time", clock(clip.first, clip.interval)));
    line.append(pick, row);
    list.append(line);
  }
  batch.sync();
}

function renderTimeline() {
  const grid = $("tick-grid");
  const marks = $("timeline-marks");
  grid.replaceChildren();
  marks.replaceChildren();
  $("timeline-segment").hidden = true;
  const timeline = state.timelines.find(item => String(item.id) === $("timeline-demo").value) || state.timelines[0];
  if (!timeline) {
    $("timeline-meta").textContent = t("选择录像与玩家开始查询");
    $("timeline-info").textContent = t("选择击杀标记可定位到对应片段。");
    $("timeline-unit").textContent = "";
    return;
  }
  const detail = state.detail?.demo_id === timeline.id ? state.detail : null;
  const start = detail ? Math.min(timeline.start, detail.start) : timeline.start;
  const end = detail ? Math.max(timeline.end, detail.end) : timeline.end;
  const fraction = tick => (tick - start) / Math.max(1, end - start);
  const count = end === start ? 1 : 7;
  for (let i = 0; i < count; i++) {
    const portion = i / Math.max(1, count - 1);
    const ruler = node("div", "ruler-tick");
    ruler.style.left = (portion * 100) + "%";
    const tick = Math.round(start + portion * (end - start));
    ruler.append(node("span", "", timeline.interval ? clock(tick, timeline.interval, (end - start) * timeline.interval < 6) : String(tick)));
    grid.append(ruler);
  }
  $("timeline-meta").textContent = mapLabel(timeline.map) + " · " + timeline.name;
  $("timeline-unit").textContent = timeline.interval
    ? "DEMO TICK · " + Number((1 / timeline.interval).toFixed(2)) + " Hz" : "DEMO TICK";
  const scope = timeline.kills.length === timeline.total_kills ? t("{0} 杀", timeline.total_kills) :
    t("筛中 {0} / {1} 杀", timeline.kills.length, timeline.total_kills);
  $("timeline-info").textContent = scope + t(" · {0} 次阵亡 · 点标记查看", timeline.deaths.length);
  const byOrdinal = new Map();
  for (const clip of state.results) {
    if (clip.demo_id !== timeline.id) continue;
    for (const kill of clip.kills) {
      if (!byOrdinal.has(kill.ordinal)) byOrdinal.set(kill.ordinal, clip);
    }
  }
  for (const [events, kind, property] of [[timeline.kills, "kill", "victim"], [timeline.deaths, "death", "name"]]) {
    const grouped = new Map();
    for (const event of events) {
      if (!grouped.has(event.tick)) grouped.set(event.tick, []);
      grouped.get(event.tick).push(event);
    }
    for (const [tick, hits] of grouped) {
      const count = hits.length;
      const label = clock(tick, timeline.interval) + " · tick " + tick + " · " +
        (kind === "kill" ? t("击杀 ") : t("阵亡 · ")) + hits.map(hit => hit[property]).join(listSeparator);
      const clip = kind === "kill" && hits.map(hit => byOrdinal.get(hit.ordinal)).find(Boolean);
      const marker = action(count > 1 ? "×" + count : "", "mark " + kind + (count > 1 ? " multiple" : ""), () => {
        if (clip) {
          selectResult(clip);
          marks.querySelector('[data-tick="' + tick + '"].kill')?.focus({ preventScroll: true });
        }
        $("timeline-info").textContent = label;
      });
      marker.dataset.tick = tick;
      marker.title = label;
      marker.setAttribute("aria-label", label);
      marker.style.left = (Math.max(0, Math.min(1, fraction(tick))) * 100) + "%";
      marks.append(marker);
    }
  }
  if (detail) {
    const segment = $("timeline-segment");
    segment.hidden = false;
    segment.style.left = "calc(19px + (100% - 38px) * " + fraction(detail.start) + ")";
    segment.style.width = "calc((100% - 38px) * " + (fraction(detail.end) - fraction(detail.start)) + ")";
  }
}

function showDetail(clip) {
  state.detail = clip && resultWithCuts(clip);
  $("detail").hidden = !clip;
  $("copy-command").hidden = !clip;
  $("detail-tag").hidden = !clip;
  $("detail-placeholder").hidden = Boolean(clip);
  if (!clip) return;
  const saved = state.saved.find(item => item.id === clip.id);
  const demo = state.demos.find(demo => demo.id === clip.demo_id);
  if ([...$("timeline-demo").options].some(option => Number(option.value) === clip.demo_id)) {
    $("timeline-demo").value = clip.demo_id;
  }
  $("detail-tag").textContent = t("{0} 杀", clip.kills.length);
  $("detail-meta").replaceChildren(node("strong", "", clip.player + " · " + spanLabel(clip)),
    node("span", "", clip.demo + (demo?.format === 1 ? t(" · 旧记录，部分击杀属性待补解析") : "")));
  const list = $("kill-list");
  list.replaceChildren();
  for (const kill of clip.kills) {
    const row = node("li");
    const tick = node("div");
    tick.append(node("time", "", clock(kill.tick, clip.interval)));
    if (clip.interval) tick.append(node("small", "mono", "tick " + kill.tick));
    const info = node("div", "kill-victim");
    const details = [dictionary.classes[kill.klass],
      ...kill.methods.map(tag => dictionary.methods[tag]), kill.partial ? t("录像内至少 {0} 杀", kill.streak) : t("本条命第 {0} 杀", kill.streak)];
    if (kill.victim_airborne === true) details.push(t("空中目标"));
    if (kill.assister) details.push(t("助攻 ") + kill.assister);
    const weaponDetails = [...new Set([kill.weapon, kill.log_weapon].filter(Boolean))];
    if (kill.weapon_def && kill.weapon_def < 65535) weaponDetails.push(t("物品 #") + kill.weapon_def);
    if (kill.game_streak > 0 && (kill.partial || kill.streak !== kill.game_streak)) {
      details.push(t("游戏连杀 ") + kill.game_streak);
    }
    const weaponText = kill.weapon_en && kill.weapon_en !== kill.label ? kill.label + " · " + kill.weapon_en : kill.label;
    const weaponName = node(kill.weapon_wiki ? "a" : "span", "wiki-weapon", weaponText);
    if (kill.weapon_wiki) {
      weaponName.href = kill.weapon_wiki;
      weaponName.target = "_blank";
      weaponName.rel = "noopener noreferrer";
      weaponName.setAttribute("aria-label", weaponText + " · TF2 Wiki");
    }
    const weaponLine = node("div", "weapon-detail");
    weaponLine.append(weaponName);
    if (weaponDetails.length) {
      const raw = node("details", "weapon-source");
      raw.append(node("summary", "", t("原始标识")), node("span", "mono", weaponDetails.join(" / ")));
      weaponLine.append(raw);
    }
    info.append(node("b", "", kill.victim), weaponLine, node("small", "", details.filter(Boolean).join(" · ")));
    if (kill.highlights?.length) {
      const tags = node("div", "highlight-tags", highlightNames(kill).join(" · "));
      info.append(tags);
    }
    info.title = weaponDetails.join(" · ");
    row.append(tick, info);
    list.append(row);
  }
  $("in-tick").max = clip.first;
  $("out-tick").min = clip.last;
  $("out-tick").max = clip.extent;
  $("in-range").min = Math.max(0, clip.first - Math.round(120 / (clip.interval || 1)));
  $("in-range").max = clip.first;
  $("out-range").min = clip.last;
  $("out-range").max = Math.min(clip.extent, clip.last + Math.round(120 / (clip.interval || 1)));
  $("save-clip").textContent = saved ? t("更新收藏") : t("收藏片段");
  $("copy-demo").hidden = !demo?.source;
  $("link-open").textContent = demo?.source ? t("重新关联") : t("关联原始录像");
  refreshBounds();
}

function highlightNames(kill) {
  const tags = kill.highlights || [];
  return tags.filter(tag => tag !== "bow" || !tags.includes("bow_headshot")).map(tag => dictionary.highlights[tag]);
}

function clipSummary(clip) {
  const at = tick => clip.interval ? clock(tick, clip.interval) + " (tick " + tick + ")" : "tick " + tick;
  const lines = [
    [clip.player, clipLabel(clip), mapLabel(clip.map), clip.demo].join(" · "),
    t("入点 ") + at(clip.start) + t(" → 出点 ") + at(clip.end),
  ];
  for (const kill of clip.kills) {
    const notes = [...highlightNames(kill), ...kill.methods.map(tag => dictionary.methods[tag])];
    if (kill.victim_airborne) notes.push(t("空中目标"));
    lines.push([at(kill.tick), dictionary.classes[kill.klass], kill.label + " → " + kill.victim,
      ...notes, kill.partial ? t("录像内至少 {0} 杀", kill.streak) : t("本条命第 {0} 杀", kill.streak)].filter(Boolean).join(" · "));
  }
  return lines.join("\n");
}

function refreshBounds() {
  const clip = state.detail;
  $("in-tick").value = $("in-range").value = clip.start;
  $("out-tick").value = $("out-range").value = clip.end;
  $("clip-time").textContent = clock(clip.start, clip.interval) + " → " + clock(clip.end, clip.interval);
}

function adjust(side, value) {
  if (!state.detail) return;
  const clip = state.detail;
  const input = Number(value);
  if (value !== "" && Number.isFinite(input)) {
    const [min, max] = side === "start" ? [0, clip.first] : [clip.last, clip.extent];
    clip[side] = Math.max(min, Math.min(max, Math.round(input)));
    resultBatch.edits.set(clip.id, {start: clip.start, end: clip.end});
  }
  refreshBounds();
  renderTimeline();
}

async function copy(value, success) {
  try {
    await navigator.clipboard.writeText(value);
    if ($("playback-dialog").open) message("playback-feedback", success);
    else toast(success);
  } catch {
    window.prompt(t("复制以下内容"), value);
  }
}

async function updateClip(clip, note, status) {
  const payload = {
    id: clip.id, demo_id: clip.demo_id, user: clip.user,
    ordinals: clip.kills.map(kill => kill.ordinal),
    start: clip.start, end: clip.end, note, status,
  };
  const { clip: saved } = await api("/api/clips", "POST", payload);
  const position = state.saved.findIndex(item => item.id === saved.id);
  if (position === -1) state.saved.unshift(saved);
  else state.saved[position] = saved;
  $("clip-count").textContent = state.saved.length;
  return saved;
}

function renderSaved() {
  const destination = $("saved-list");
  const filter = $("status-filter").value;
  const clips = state.saved.filter(clip => !filter || clip.status === filter);
  $("render-batch").disabled = !clips.length;
  destination.replaceChildren();
  const exportURL = new URL("/api/clips.csv", location.href);
  exportURL.searchParams.set("lang", locale);
  if (filter) exportURL.searchParams.set("status", filter);
  $("export").href = clips.length ? exportURL.href : "#";
  $("export").setAttribute("aria-disabled", !clips.length);
  if (!clips.length) {
    destination.append(node("div", "empty", filter ? t("此状态下还没有片段。") : t("在查询结果中选择片段，并点击「收藏片段」。")));
  }
  for (const clip of clips) {
    const row = node("article", "saved-row");
    const text = node("div");
    const details = node("small", "", mapLabel(clip.map) + " · " + clip.demo);
    const timings = node("small", "mono", clock(clip.start, clip.interval) + " → " + clock(clip.end, clip.interval));
    const status = node("div", "status", clip.status === "recorded" ? t("已录制") : t("待录制"));
    text.append(node("strong", "", clip.player + " · " + clipLabel(clip)), details, timings, status);
    const label = node("label", "", t("备注"));
    const note = node("textarea");
    note.maxLength = 1000;
    note.dataset.clip = clip.id;
    note.value = clip.note || "";
    label.append(note);
    const actions = node("div", "actions");
    const save = async nextStatus => {
      try {
        await updateClip(clip, note.value, nextStatus);
        renderSaved();
        toast(t("已更新素材。"));
      } catch (error) { toast(error.message, true); }
    };
    actions.append(action(t("TF2 回放"), "button", () => openPlayback(clip)),
      action(t("渲染 MP4"), "button", () => openRender([clip], {saved: true})),
      action(t("保存备注"), "button", () => save(clip.status)),
      action(clip.status === "recorded" ? t("改为待录制") : t("标为已录制"), "button",
        () => save(clip.status === "recorded" ? "queued" : "recorded")),
      action(t("查看片段"), "text-button", async () => {
        showPage("search");
        try {
          $("demo").value = clip.demo_id;
          await loadPlayers("u:" + clip.user);
          $("map").value = "";
          for (const field of ["method", "class", "highlight", "start", "end"]) $(field).value = "";
          showWeapon("");
          $("mode").value = "single";
          updateMode();
          await query();
          const single = state.results.find(result => result.id === clip.id);
          if (single) selectResult(single);
          else {
            showDetail(clip);
            renderResults();
            renderTimeline();
          }
          $("detail-panel").scrollIntoView({ block: "nearest" });
        } catch (error) { toast(error.message, true); }
      }),
      action(t("移除"), "text-button", async () => {
        if (!window.confirm(t("移除这段收藏素材？"))) return;
        try {
          await api("/api/clips/" + clip.id, "DELETE");
          state.saved = state.saved.filter(item => item.id !== clip.id);
          $("clip-count").textContent = state.saved.length;
          if (state.detail?.id === clip.id) $("save-clip").textContent = t("收藏片段");
          renderSaved();
        } catch (error) { toast(error.message, true); }
      }));
    row.append(text, label, actions);
    destination.append(row);
  }
}

function showPage(view) {
  if (view === "renders" || location.hash === "#renders") {
    history.replaceState(null, "", location.pathname + location.search + (view === "renders" ? "#renders" : ""));
  }
  state.view = view;
  $("search-page").hidden = view !== "search";
  $("clips-page").hidden = view !== "clips";
  $("renders-page").hidden = view !== "renders";
  $("demos-page").hidden = view !== "demos";
  for (const [item, active] of [[$("search-tab"), view === "search"], [$("clips-tab"), view === "clips"], [$("renders-tab"), view === "renders"], [$("demos-tab"), view === "demos"]]) {
    item.classList.toggle("active", active);
    if (active) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  if (view === "clips") renderSaved();
  if (view === "renders") refreshRenders();
}

function demoSize(bytes) {
  if (bytes == null) return "—";
  if (bytes < 1024 ** 2) return (bytes / 1024).toFixed(1) + " KB";
  if (bytes < 1024 ** 3) return (bytes / 1024 ** 2).toFixed(1) + " MB";
  return (bytes / 1024 ** 3).toFixed(2) + " GB";
}

function demoDuration(demo) {
  return demo.interval ? clock(demo.ticks, demo.interval, false) : demo.ticks + " ticks";
}

function renderDemos() {
  const list = $("demo-list");
  const search = $("demo-search").value.trim().toLocaleLowerCase();
  const status = $("demo-status").value;
  const sort = $("demo-sort").value;
  const matches = state.demos.filter(demo => (!status || status === demo.source_status)
    && [demo.name, mapLabel(demo.map), demo.recorder].some(text => text.toLocaleLowerCase().includes(search)));
  const byName = (a, b) => a.name.localeCompare(b.name, document.documentElement.lang, { numeric: true });
  matches.sort((a, b) => {
    if (sort === "name-asc") return byName(a, b);
    if (sort === "duration") return (b.ticks * (b.interval || 0)) - (a.ticks * (a.interval || 0)) || byName(b, a);
    if (sort === "size") return (b.size ?? -1) - (a.size ?? -1) || byName(b, a);
    return byName(b, a);
  });
  const pages = Math.max(1, Math.ceil(matches.length / demoPageSize));
  state.demoPage = Math.min(pages - 1, state.demoPage);
  const visible = matches.slice(state.demoPage * demoPageSize, (state.demoPage + 1) * demoPageSize);
  $("demo-summary").textContent = t("{0} 份录像", matches.length + " / " + state.demos.length);
  $("demo-pagination").hidden = pages === 1;
  $("demo-page-info").textContent = (state.demoPage + 1) + " / " + pages;
  $("demo-prev").disabled = state.demoPage === 0;
  $("demo-next").disabled = state.demoPage + 1 === pages;
  list.setAttribute("aria-busy", "false");
  list.replaceChildren();
  if (!visible.length) {
    list.append(node("p", "empty", state.demos.length ? t("没有符合筛选条件的录像。") : t("导入 .dem 或迁移旧库后，录像会显示在这里。")));
    updateDemoSelection(visible);
    return;
  }
  const table = node("table", "demo-table");
  const head = table.createTHead().insertRow();
  for (const [index, title] of [t("选择"), t("录像 / 地图"), t("时长"), t("文件大小"), t("源文件"), t("操作")].entries()) {
    const cell = node("th", "", title);
    cell.scope = "col";
    if (index === 0) {
      cell.replaceChildren(node("span", "sr-only", title));
    }
    head.append(cell);
  }
  const body = table.createTBody();
  for (const demo of visible) {
    const row = body.insertRow();
    const box = node("input");
    box.type = "checkbox";
    box.checked = state.demoSelection.has(demo.id);
    box.setAttribute("aria-label", t("选择 ") + demo.name);
    box.addEventListener("change", () => {
      if (box.checked) state.demoSelection.add(demo.id);
      else state.demoSelection.delete(demo.id);
      updateDemoSelection(visible);
    });
    row.insertCell().append(box);
    const info = row.insertCell();
    info.append(node("strong", "demo-name", demo.name), node("small", "", [mapLabel(demo.map), demo.recorder].filter(Boolean).join(" · ")));
    row.insertCell().append(node("span", "mono", demoDuration(demo)));
    row.insertCell().append(node("span", "mono", demoSize(demo.size)));
    row.insertCell().append(node("span", "source-chip " + demo.source_status, sourceLabels[demo.source_status]));
    const actions = node("div", "demo-row-actions");
    const queryLink = node("a", "button", t("查找素材"));
    queryLink.href = "/?demo=" + demo.id;
    queryLink.setAttribute("aria-label", t("查找素材 ") + demo.name);
    const detailButton = action(t("详情"), "text-button", () => openDemo(demo));
    detailButton.setAttribute("aria-label", t("详情 ") + demo.name);
    const reparse = action(t("重新解析"), "text-button", () => reparseDemos([demo]));
    reparse.classList.add("demo-reparse-row");
    reparse.setAttribute("aria-label", t("重新解析 ") + demo.name);
    reparse.disabled = state.parsingDemos || !demo.source;
    if (!demo.source) reparse.title = t("先关联原始录像");
    actions.append(queryLink, action(t("渲染 MP4"), "text-button", () => openDemoRender(demo)), reparse, detailButton);
    row.insertCell().append(actions);
  }
  list.append(table);
  updateDemoSelection(visible);
}

$("lookup-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const fields = new URLSearchParams(new FormData(form));
  const list = $("lookup-results");
  list.replaceChildren();
  const button = form.querySelector("button");
  button.disabled = true;
  message("lookup-message", t("正在核对录像…"));
  try {
    const { matches } = await api("/api/locate-tick?" + fields);
    if (new URLSearchParams(new FormData(form)).toString() !== fields.toString()) return;
    message("lookup-message", matches.length
      ? t("找到 {0} 组候选。请核对文件名和玩家，再打开片段。", matches.length)
      : t("没有匹配。请检查录像是否已解析，或修改片头秒数。"));
    for (const hit of matches) {
      const row = node("li");
      const text = [hit.exact ? t("击杀时刻匹配") : t("推算入点匹配"), hit.demo, hit.player,
        hit.weapons.join(" / "), t("{0} 杀", hit.count), clock(hit.first, hit.interval)];
      if (hit.interval) text.push("Tick " + hit.first);
      const link = node("a", "button", t("查看片段"));
      link.href = "/?" + new URLSearchParams({demo: hit.demo_id, player: "u:" + hit.user,
        unit: "tick", start: hit.first, end: hit.first, mode: "single", before: fields.get("before")});
      row.append(node("span", "", text.join(" · ")), link);
      list.append(row);
    }
  } catch (error) {
    message("lookup-message", error.message, true);
  } finally { button.disabled = false; }
});
$("lookup-form").addEventListener("input", () => {
  $("lookup-results").replaceChildren();
  message("lookup-message", "");
});

function updateDemoSelection(visible) {
  const count = visible.filter(demo => state.demoSelection.has(demo.id)).length;
  const all = $("demo-select-all");
  all.disabled = !visible.length;
  all.checked = Boolean(visible.length && count === visible.length);
  all.indeterminate = count > 0 && count < visible.length;
  all.onchange = () => {
    for (const demo of visible) {
      if (all.checked) state.demoSelection.add(demo.id);
      else state.demoSelection.delete(demo.id);
    }
    renderDemos();
  };
  $("demo-selection").textContent = t("已选 {0} 份", state.demoSelection.size);
  $("demo-remove").disabled = state.parsingDemos || !state.demoSelection.size;
  $("demo-reparse-selected").disabled = state.parsingDemos || !state.demoSelection.size;
}

function openDemo(demo) {
  state.demoDetail = demo.id;
  $("demo-dialog-name").textContent = demo.name;
  const fields = [[t("地图"), mapLabel(demo.map)], [t("录制者"), demo.recorder || "—"], [t("时长"), demoDuration(demo)],
    [t("总 Tick"), demo.ticks], [t("玩家"), demo.players], [t("死亡事件"), demo.events],
    [t("已收藏片段"), demo.clips], [t("文件大小"), demoSize(demo.size)],
    [t("解析数据"), demo.format >= 3 ? t("支持空中状态") : demo.format === 2 ? t("含扩展击杀字段") : t("旧版索引")],
    [t("源文件"), sourceLabels[demo.source_status]], [t("路径"), demo.source_path || "—"]];
  $("demo-dialog-info").replaceChildren(...fields.flatMap(([label, value]) => [
    node("dt", "", label), node("dd", "", value),
  ]));
  $("demo-copy-path").disabled = !demo.source_path;
  $("demo-reparse").disabled = state.parsingDemos || !demo.source;
  $("demo-link").textContent = demo.source ? t("重新关联") : t("关联原始录像");
  message("demo-dialog-message", "");
  if (!$("demo-dialog").open) $("demo-dialog").showModal();
}

function startRemove(ids) {
  state.pendingRemoval = ids;
  $("demo-remove-description").textContent = t("移除 {0} 份录像的查询索引。磁盘上的 .dem 文件会保留。", ids.length);
  message("demo-remove-message", "");
  $("demo-remove-dialog").showModal();
}

function startLink(demoId) {
  state.linkDemo = demoId;
  message("link-message", "");
  $("link-form").elements.path.value = state.demos.find(demo => demo.id === demoId)?.source_path || "";
  $("link-dialog").showModal();
}

function showParseResult(result) {
  const entry = node("li");
  entry.append(node("strong", "", result.name));
  if (result.error) {
    entry.append(node("span", "error", result.error));
  } else {
    const link = node("a", "", t("查找素材"));
    link.href = "/?demo=" + result.id;
    link.setAttribute("aria-label", t("查找素材 ") + result.name);
    entry.append(node("span", "", t("解析完成")), link);
  }
  $("demo-parse-results").append(entry);
}

async function runDemoParse(work, initial, detailId = null) {
  if (state.parsingDemos) return;
  state.parsingDemos = true;
  const parseButtons = document.querySelectorAll(".demo-parse-inputs button");
  parseButtons.forEach(button => { button.disabled = true; });
  $("demo-reparse").disabled = true;
  $("demo-parse-feedback").hidden = false;
  $("demo-parse-results").replaceChildren();
  renderDemos();
  message("demo-parse-message", initial);
  if (detailId) message("demo-dialog-message", initial);
  let success = 0;
  let failed = 0;
  try {
    await work(result => {
      if (result.error) failed++;
      else success++;
      showParseResult(result);
    });
    const summary = t("处理完成，{0} 份成功，{1} 份失败。", success, failed);
    message("demo-parse-message", summary, failed > 0);
    if (success) await loadLibrary();
    if ($("demo-dialog").open && state.demoDetail === detailId) {
      const demo = state.demos.find(demo => demo.id === detailId);
      if (demo) openDemo(demo);
      const failure = $("demo-parse-results").querySelector(".error");
      message("demo-dialog-message", failure?.textContent || t("已更新录像索引。"), Boolean(failure));
    } else toast(summary, failed > 0);
  } catch (error) {
    message("demo-parse-message", error.message, true);
    if ($("demo-dialog").open && state.demoDetail === detailId) message("demo-dialog-message", error.message, true);
    else toast(error.message, true);
  } finally {
    state.parsingDemos = false;
    parseButtons.forEach(button => { button.disabled = false; });
    $("demo-reparse").disabled = !state.demos.find(demo => demo.id === state.demoDetail)?.source;
    renderDemos();
  }
}

function reparseDemos(demos, detailId = null) {
  return runDemoParse(async record => {
    for (const [index, demo] of demos.entries()) {
      message("demo-parse-message", t("正在重新解析 ") + (index + 1) + " / " + demos.length + " · " + demo.name);
      if (!demo.source) {
        record({ name: demo.name, error: t("先关联原始录像，再重新解析。") });
        continue;
      }
      try {
        await api("/api/demos/" + demo.id + "/reparse", "POST");
        record({ name: demo.name, id: demo.id });
      } catch (error) {
        record({ name: demo.name, error: error.message });
      }
    }
  }, t("正在重新解析录像。"), detailId);
}

async function loadPresets(selected = "") {
  const { presets } = await api("/api/presets");
  state.presets = presets;
  setOptions($("preset"), presets.map(item => [item.name, item.name]), selected, t("选择预设"));
  $("delete-preset").disabled = !$("preset").value;
}

function runFilters() {
  if (filter.reportValidity() && setWeaponFromInput()) return query();
}

function selectQuickView(view) {
  $("highlight").value = view === "highlights" ? "any" : "";
  $("mode").value = view === "fast" ? "fast" : "single";
  if (view === "fast") {
    $("k").value = 3;
    $("seconds").value = 8;
  }
  updateMode();
  runFilters();
}

for (const button of $("quick-views").children) {
  button.addEventListener("click", () => selectQuickView(button.dataset.view));
}

filter.addEventListener("submit", async event => {
  event.preventDefault();
  await runFilters();
  if (matchMedia("(max-width: 610px)").matches && state.results.length) {
    expandFilters(false);
    $("results-heading").scrollIntoView({block: "start"});
  }
});
filter.addEventListener("input", event => {
  if (event.target.tagName !== "INPUT" || event.target === playerInput) return;
  state.queryRequest++;
  searchNotice();
  clearQuery(t("筛选条件已修改，请点击「查询素材」。"));
  $("submit-search").disabled = $("player").disabled;
  $("submit-search").textContent = t("查询素材");
});
$("weapon-text").addEventListener("input", () => $("weapon-text").setCustomValidity(""));
$("mode").addEventListener("change", () => { updateMode(); runFilters(); });
$("highlight").addEventListener("change", () => {
  if ($("highlight").value) $("mode").value = "single";
  updateMode();
  runFilters();
});
for (const id of ["map", "method", "class"]) $(id).addEventListener("change", runFilters);
$("unit").addEventListener("change", () => {
  updateMode();
  if (!$("start").value && !$("end").value) return;
  const [timeline] = state.timelines;
  if ($("demo").value && timeline?.interval && timeline.start <= timeline.end) {
    const format = tick => $("unit").value === "tick" ? tick : clock(tick, timeline.interval);
    if ($("start").value) $("start").value = format(timeline.start);
    if ($("end").value) $("end").value = format(timeline.end);
    runFilters();
  } else {
    state.queryRequest++;
    clearQuery(t("时间单位已切换，请核对起止时间后重新查询。"));
    $("submit-search").disabled = $("player").disabled;
    $("submit-search").textContent = t("查询素材");
  }
});
$("demo").addEventListener("change", async () => {
  state.queryRequest++;
  clearQuery(t("正在读取玩家…"));
  renderWeapons([]);
  showWeapon("");
  $("map").value = "";
  try { await loadPlayers(); await query(); }
  catch (error) { toast(error.message, true); }
});
playerSelect.addEventListener("change", () => { closePlayers(); showWeapon(""); query(); });
$("sort").addEventListener("change", () => { $("sort-hidden").value = $("sort").value; runFilters(); });
function resetFilters() {
  const current = $("demo").value;
  const player = $("player").value;
  filter.reset();
  showWeapon("");
  $("demo").value = current;
  $("player").value = player;
  closePlayers();
  $("sort").value = $("sort-hidden").value = "time";
  $("delete-preset").disabled = true;
  updateMode();
}
$("reset-filters").addEventListener("click", () => {
  resetFilters();
  query();
});
$("prev").addEventListener("click", () => { state.page--; renderResults(); });
$("next").addEventListener("click", () => { state.page++; renderResults(); });
$("timeline-demo").addEventListener("change", renderTimeline);
for (const [id, side, event] of [
  ["in-tick", "start", "change"], ["out-tick", "end", "change"],
  ["in-range", "start", "input"], ["out-range", "end", "input"],
]) $(id).addEventListener(event, () => adjust(side, $(id).value));
$("search-tab").addEventListener("click", () => {
  if (location.pathname === "/demos") location.href = "/";
  else showPage("search");
});
$("clips-tab").addEventListener("click", () => showPage("clips"));
for (const id of ["demo-search", "demo-sort", "demo-status"]) {
  $(id).addEventListener(id === "demo-search" ? "input" : "change", () => {
    state.demoPage = 0;
    renderDemos();
  });
}
$("demo-prev").addEventListener("click", () => { state.demoPage--; renderDemos(); });
$("demo-next").addEventListener("click", () => { state.demoPage++; renderDemos(); });
$("demo-refresh").addEventListener("click", async event => {
  const button = event.currentTarget;
  button.disabled = true;
  try { await loadLibrary(); toast(t("已刷新录像状态。")); }
  catch (error) { toast(error.message, true); }
  finally { button.disabled = false; }
});
$("demo-remove").addEventListener("click", () => startRemove([...state.demoSelection]));
$("demo-reparse-selected").addEventListener("click", () =>
  reparseDemos(state.demos.filter(demo => state.demoSelection.has(demo.id))));
$("demo-remove-one").addEventListener("click", () => startRemove([state.demoDetail]));
$("demo-remove-form").addEventListener("submit", async event => {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  try {
    const { removed } = await api("/api/demos/remove", "POST", { ids: state.pendingRemoval });
    $("demo-remove-dialog").close();
    if (removed.includes(state.demoDetail)) $("demo-dialog").close();
    await loadLibrary();
    toast(t("已移除 {0} 份录像索引。", removed.length));
  } catch (error) {
    const blocked = new Set(error.data?.blocked || []);
    const names = state.demos.filter(demo => blocked.has(demo.id)).map(demo => demo.name);
    message("demo-remove-message", [error.message, ...names].join("\n"), true);
  } finally { button.disabled = false; }
});
$("demo-link").addEventListener("click", () => startLink(state.demoDetail));
$("demo-copy-path").addEventListener("click", () => {
  const demo = state.demos.find(item => item.id === state.demoDetail);
  if (demo?.source_path) copy(demo.source_path, t("已复制录像路径。"));
});
$("demo-reparse").addEventListener("click", () => {
  const demo = state.demos.find(item => item.id === state.demoDetail);
  if (demo) reparseDemos([demo], demo.id);
});
for (const [id, upload] of [["demo-parse-files", true], ["demo-parse-path", false]]) {
  $(id).addEventListener("submit", event => {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const body = upload ? fields : { kind: "demo", path: fields.get("path") };
    const status = upload ? t("正在处理所选文件。") : t("正在扫描并解析本地路径。");
    runDemoParse(async record => {
      const { results } = await api("/api/import", "POST", body);
      results.forEach(record);
      if (results.length && results.every(result => !result.error)) form.reset();
    }, status);
  });
}
$("status-filter").addEventListener("change", renderSaved);
$("export").addEventListener("click", event => {
  if ($("export").getAttribute("aria-disabled") === "true") event.preventDefault();
});
$("save-clip").addEventListener("click", async () => {
  const clip = state.detail;
  if (!clip) return;
  const current = state.saved.find(item => item.id === clip.id);
  $("save-clip").disabled = true;
  try {
    await updateClip(clip, current?.note || "", current?.status || "queued");
    if (state.detail?.id === clip.id) $("save-clip").textContent = t("更新收藏");
    toast(current ? t("已更新收藏中的入点和出点。") : t("已收藏到素材箱。"));
  } catch (error) { toast(error.message, true); }
  finally { $("save-clip").disabled = false; }
});
$("copy-tick").addEventListener("click", () => copy(String(state.detail.start), t("已复制入点 Tick。")));
$("copy-summary").addEventListener("click", () => copy(clipSummary(state.detail), t("已复制录像、入出点和逐杀信息。")));
function playbackPoint(label, tick, interval, primary = false) {
  const point = node("div", "playback-point");
  point.append(node("span", "", label), node("b", "mono", tick));
  if (interval) point.append(node("time", "mono", clock(tick, interval)));
  point.append(action(t("复制{0}", label), primary ? "button primary" : "button", () =>
    copy(String(tick), t("已复制{0} {1}，请粘贴到 Goto 输入框。", label, tick))));
  return point;
}

$("quick-play").addEventListener("submit", async event => {
  event.preventDefault();
  const tick = $("quick-tick").valueAsNumber;
  const request = state.playbackRequest;
  $("quick-start").disabled = true;
  $("quick-status").textContent = t("正在核对录像和 TF2 状态…");
  try {
    const user = $("quick-player").checked ? Number($("quick-play").dataset.user) : null;
    const {reused} = await api("/api/demos/" + $("quick-play").dataset.demo + "/play", "POST", {tick, user});
    if (request === state.playbackRequest) $("quick-status").textContent = reused ? t("已复用回放窗口，跳到 Tick {0}。", tick) : t("正在加载地图，快进到 Tick {0}。", tick);
  } catch (error) {
    if (request === state.playbackRequest) $("quick-status").textContent = error.message;
  } finally {
    if (request === state.playbackRequest) $("quick-start").disabled = false;
  }
});

async function openPlayback(clip) {
  $("quick-play").dataset.demo = clip.demo_id;
  $("quick-play").dataset.user = clip.user;
  $("quick-option").hidden = !otherView(clip);
  $("quick-player").checked = !!otherView(clip);
  $("quick-tick").value = clip.start;
  $("quick-start").disabled = false;
  $("quick-status").textContent = t("已打开 TF2 时将直接使用当前窗口，替换正在播放的 DEM。请先回到主菜单或本地回放。同一录像、同一视角向后跳转更快。");
  const dialog = $("playback-dialog");
  const request = ++state.playbackRequest;
  const load = $("playback-load");
  state.playbackSource = null;
  $("console-options").open = false;
  $("playback-file").hidden = true;
  $("playback-file").textContent = "";
  $("playback-feedback").textContent = "";
  $("playback-seek").textContent = "demo_gototick " + clip.start + " 0 1";
  const preRoll = clip.interval && (clip.first - clip.start) * clip.interval;
  $("playback-context").textContent = clip.start === clip.first ? t("入点和首杀在同一刻。") :
    (preRoll ? t("从入点开始，可看到首杀前约 {0} 秒的画面。", Number(preRoll.toFixed(2))) :
      t("从入点开始看，或直接定位到首杀。"));
  const points = $("playback-points");
  points.replaceChildren(playbackPoint(t("入点"), clip.start, clip.interval, true));
  if (clip.first !== clip.start) points.append(playbackPoint(t("首杀"), clip.first, clip.interval));
  if (clip.last !== clip.first) points.append(playbackPoint(t("末杀"), clip.last, clip.interval));
  load.hidden = true;
  $("copy-playback-load").hidden = true;
  $("copy-playback-source").hidden = true;
  $("playback-name").textContent = clip.demo + " · " + clip.player + " · " + clipLabel(clip);
  $("playback-message").textContent = t("正在核对录像文件。");
  dialog.showModal();
  try {
    const { source, command } = await api("/api/demos/" + clip.demo_id + "/playback");
    if (request !== state.playbackRequest || !dialog.open) return;
    state.playbackSource = source;
    if (source) {
      $("playback-file").textContent = source;
      $("playback-file").hidden = false;
      $("copy-playback-source").hidden = false;
      $("playback-message").textContent = t("选择下方录像。也可复制路径，粘贴到文件名输入框。");
    } else {
      $("playback-message").textContent = t("找不到匹配的录像。请从片段详情重新关联 .dem。");
    }
    if (command) {
      load.textContent = command;
      load.hidden = false;
      $("copy-playback-load").hidden = false;
    }
  } catch (error) {
    if (request === state.playbackRequest && dialog.open) {
      $("playback-message").textContent = t("无法核对原始录像。") + error.message;
    }
  }
}
$("copy-command").addEventListener("click", () => openPlayback(state.detail));
$("copy-playback-load").addEventListener("click", () =>
  copy($("playback-load").textContent, t("已复制载入命令。")));
$("copy-playback-seek").addEventListener("click", () =>
  copy($("playback-seek").textContent, t("已复制跳转命令。请在录像开始播放后执行。")));
$("copy-playback-source").addEventListener("click", () => {
  if (state.playbackSource) copy(state.playbackSource, t("已复制录像路径。"));
});
$("copy-demo").addEventListener("click", () => {
  const demo = state.demos.find(demo => demo.id === state.detail.demo_id);
  if (demo?.source) copy(demo.source, t("已复制录像路径。"));
});
document.querySelectorAll("[data-close]").forEach(button => button.addEventListener("click", () => button.closest("dialog").close()));
$("import-open").addEventListener("click", () => {
  message("import-message", "");
  $("import-dialog").showModal();
});
$("first-import").addEventListener("click", () => $("import-open").click());

for (const [id, kind] of [["upload-form", "upload"], ["path-form", "demo"], ["legacy-form", "legacy"]]) {
  $(id).addEventListener("submit", async event => {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const body = kind === "upload" ? fields : { kind, path: fields.get("path") };
    const buttons = $("import-dialog").querySelectorAll('button[type="submit"]');
    buttons.forEach(button => { button.disabled = true; });
    message("import-message", t("正在导入，请稍候。"));
    try {
      const result = await api("/api/import", "POST", body);
      if (result.count) {
        await loadLibrary(result.imported[0]);
        if (state.view === "search") {
          resetFilters();
          await query();
        }
        toast(t("已导入 {0} 份录像。", result.count));
      }
      const summary = [t("已处理 {0} 份录像。", result.count), ...result.errors].join("\n");
      message("import-message", summary, Boolean(result.errors.length));
      if (result.count && !result.errors.length) $("import-dialog").close();
    } catch (error) { message("import-message", error.message, true); }
    finally { buttons.forEach(button => { button.disabled = false; }); }
  });
}

$("link-open").addEventListener("click", () => startLink(state.detail.demo_id));
$("link-form").addEventListener("submit", async event => {
  event.preventDefault();
  const fields = new FormData(event.currentTarget);
  const demoId = state.linkDemo;
  event.submitter.disabled = true;
  message("link-message", t("正在核对并解析录像。"));
  try {
    await api("/api/demos/" + demoId + "/link", "POST", { path: fields.get("path") });
    await loadLibrary();
    $("link-dialog").close();
    if ($("demo-dialog").open && state.demoDetail === demoId) {
      openDemo(state.demos.find(demo => demo.id === demoId));
    }
    if (state.view === "search") await query();
    toast(t("已关联原始录像。"));
  } catch (error) { message("link-message", error.message, true); }
  finally { event.submitter.disabled = false; }
});
$("save-preset").addEventListener("click", () => {
  if (!setWeaponFromInput()) return;
  $("preset-form").reset();
  message("preset-message", "");
  $("preset-dialog").showModal();
});
$("preset-form").addEventListener("submit", async event => {
  event.preventDefault();
  const name = new FormData(event.currentTarget).get("name").trim();
  try {
    await api("/api/presets", "POST", { name, values: Object.fromEntries(params()) });
    await loadPresets(name);
    $("preset-dialog").close();
    toast(t("已保存预设。"));
  } catch (error) { message("preset-message", error.message, true); }
});
$("preset").addEventListener("change", () => {
  const preset = state.presets.find(item => item.name === $("preset").value);
  $("delete-preset").disabled = !preset;
  if (!preset) return;
  for (const [key, value] of Object.entries(preset.values)) {
    if (key === "weapon") showWeapon(value);
    else filter.elements.namedItem(key).value = value;
    if (key === "sort") $("sort").value = value;
  }
  updateMode();
  query();
});
$("delete-preset").addEventListener("click", async () => {
  try {
    await api("/api/presets?name=" + encodeURIComponent($("preset").value), "DELETE");
    await loadPresets();
    toast(t("已删除预设。"));
  } catch (error) { toast(error.message, true); }
});

// A one-use history entry keeps edits in this tab only, out of URLs and the library.
let restore = history.state?.switchLanguage;
if (restore) history.replaceState(null, "");
const extraFields = ["status-filter", "movie-query", "movie-state", "movie-order",
  "demo-search", "demo-status", "demo-sort", "sort", "sort-hidden"];

$("language").addEventListener("change", async event => {
  const picker = event.currentTarget;
  if (state.parsingDemos) {
    picker.value = locale;
    return toast(t("正在解析录像，请稍后再切换语言。"));
  }
  picker.disabled = true;
  try {
    const notes = new Map();
    for (const box of document.querySelectorAll("#saved-list textarea")) {
      const clip = state.saved.find(item => item.id === box.dataset.clip);
      if (clip && (clip.note || "") !== box.value) notes.set(clip.id, box.value);
    }
    const snapshot = {
      library: document.body.dataset.library, view: state.view, filters: params().toString(),
      clip: state.detail?.id, page: state.page, demoPage: state.demoPage,
      demoSelection: state.demoSelection, notes, preset: $("preset").value,
      fields: extraFields.map(id => [id, $(id).value]),
      expanded: $("filter-toggle").getAttribute("aria-expanded") === "true",
      details: [...filter.querySelectorAll("details")].map(el => el.open),
      batch: resultBatch, scroll: window.scrollY
    };
    await api("/api/language", "POST", {language: picker.value});
    history.replaceState({switchLanguage: snapshot}, "");
    location.reload();
  } catch (error) {
    picker.disabled = false;
    picker.value = locale;
    toast(error.message, true);
  }
});

async function initialize() {
  const savedView = restore?.library === document.body.dataset.library ? restore : null;
  restore = null;
  const initial = new URLSearchParams(savedView ? savedView.filters : location.search);
  if (savedView) {
    for (const [id, value] of savedView.fields) $(id).value = value;
    state.demoSelection = savedView.demoSelection;
    state.demoPage = savedView.demoPage;
    Object.assign(resultBatch, savedView.batch);
  }
  try {
    const saved = await api("/api/clips");
    state.saved = saved.clips;
    $("clip-count").textContent = state.saved.length;
    await Promise.all([loadLibrary(initial.get("demo")), loadPresets(savedView?.preset)]);
    if (state.view === "demos") return;
    if (initial.get("demo") && $("demo").value !== initial.get("demo")) {
      $("player").value = "";
      closePlayers();
      updateMode();
      await query();
      searchNotice(t("链接中的录像已不在库中。请重新选择录像或导入原文件。"), true);
      return;
    }
    if (initial.has("player")) await loadPlayers(initial.get("player"));
    if (!savedView && !initial.get("highlight") && (initial.has("k") || initial.has("seconds"))) $("mode").value = "fast";
    for (const key of ["mode", "highlight", "unit", "start", "end", "k", "seconds", "before", "after", "method", "class", "map"]) {
      if (initial.has(key)) $(key).value = initial.get(key);
    }
    if (initial.has("weapon")) showWeapon(initial.get("weapon"));
    $("fine-filters").open = Boolean($("method").value || $("class").value || $("weapon").value);
    updateMode();
    await query(savedView?.clip || initial.get("clip"));
    if (state.results.length) expandFilters(false);
    if (initial.get("player") && !$("player").value) searchNotice(t("链接中的玩家不在这份录像中，请重新选择玩家。"), true);
  } catch (error) { toast(error.message, true); }
  finally {
    if (savedView) {
      expandFilters(savedView.expanded);
      filter.querySelectorAll("details").forEach((el, i) => el.open = savedView.details[i]);
      if (state.results.length && savedView.page !== state.page) {
        state.page = Math.min(savedView.page, Math.floor((state.results.length - 1) / pageSize));
        renderResults();
      }
      showPage(savedView.view);
      for (const box of document.querySelectorAll("#saved-list textarea")) {
        if (savedView.notes.has(box.dataset.clip)) box.value = savedView.notes.get(box.dataset.clip);
      }
      window.scrollTo(0, savedView.scroll);
    }
  }
}

initialize();
