"use strict";

let renderTimer, renderRequest = 0, selection = [];
let renderSubmitted = null, submittingRender = false;

function selectedMovies() {
  return selection.filter(item => item.box.checked);
}

function otherView(clip) {
  const demo = state.demos.find(d => d.id === clip.demo_id);
  return clip.user && clip.player !== demo?.recorder;
}

function estimateMovies() {
  if (!$("render-range").hidden) {
    const item = selection[0];
    item.clip.start = item.payload.start = $("movie-in").valueAsNumber;
    item.clip.end = item.payload.end = $("movie-out").valueAsNumber;
  }
  const picked = selectedMovies();
  const seconds = picked.map(item => (item.clip.end - item.clip.start) * item.clip.interval);
  const invalid = seconds.some(n => !Number.isFinite(n) || n < .25);
  const demos = new Map();
  const follow = $("movie-view").value === "player";
  $("render-warm").disabled = $("render-background").disabled || !$("render-background").checked;
  $("render-seek-note").hidden = !$("render-fast-seek").checked;
  const targets = new Set();
  for (const {clip} of picked) {
    const spectator = follow && otherView(clip);
    if (spectator) targets.add(clip.player);
    const key = clip.demo_id + "/" + (spectator ? clip.user : "original");
    if (!demos.has(key)) demos.set(key, []);
    demos.get(key).push(clip);
  }
  $("view-hint").textContent = targets.size ?
    t("观战跟随 {0}。个人 DEM 可能缺少手模或远处画面。会按可见范围缩短前后留白，缺失击杀时停止并提示。建议隐藏 HUD。", [...targets].join(listSeparator)) :
    t("将使用原始录像视角。");
  let duration = 0, count = 0;
  for (const clips of demos.values()) {
    let last = -1;
    for (const clip of clips.sort((a, b) => a.start - b.start)) {
      if (clip.start > last) count++;
      duration += Math.max(0, clip.end - Math.max(last, clip.start)) * clip.interval;
      last = Math.max(last, clip.end);
    }
  }
  $("merge-label").hidden = demos.size < 2;
  $("render-submit").disabled = submittingRender || invalid || !picked.length || picked.length > renderLimit;
  $("render-estimate").textContent = invalid ? t("单段至少需要 0.25 秒，请调整范围。") :
    picked.length > renderLimit ? t("每次最多 {0} 段，请减少选择。", renderLimit) :
    t("已选 {0} 段 · 去重后 {1} 段 · 约 {2} 秒 · 输出 {3} 个视频", picked.length, count, duration.toFixed(2), demos.size) +
    (demos.size > 1 && $("render-merge").checked ? t("和 1 个合集") : "");
}

function openDemoRender(demo) {
  if (!demo.interval) return toast(t("此录像缺少时间基准，请先重新解析。"), true);
  openRender([{demo_id: demo.id, demo: demo.name, interval: demo.interval, start: 0,
    end: Math.min(demo.ticks, Math.round(10 / demo.interval)), extent: demo.ticks}], {range: true});
}

function openRender(clips, {saved = false, range = false, onSubmitted = null} = {}) {
  if (submittingRender) return toast(t("正在提交上一批素材，请稍候。"));
  renderSubmitted = onSubmitted;
  $("render-title").textContent = clips.length > 1 ? t("批量渲染 MP4") : t("渲染 MP4");
  $("movie-camera").hidden = range;
  $("movie-view").value = range ? "original" : "player";
  if (!$("render-hud").dataset.manual) $("render-hud").checked = clips.some(otherView);
  $("render-range").hidden = !range;
  $("render-full").hidden = !range;
  $("movie-in").disabled = $("movie-out").disabled = !range;
  if (range) {
    $("movie-in").value = clips[0].start;
    $("movie-out").value = clips[0].end;
    $("movie-in").max = $("movie-out").max = clips[0].extent;
  }
  const list = $("render-selection");
  list.replaceChildren();
  $("render-error").textContent = "";
  $("render-merge").checked = false;
  selection = clips.map(clip => {
    const box = node("input");
    box.type = "checkbox";
    box.checked = !!clip.interval && clip.start < clip.end;
    box.disabled = !box.checked;
    const line = node("label");
    line.append(box, node("span", "", range ? clip.demo + t(" · 共 ") + clip.extent + " Tick" :
      clip.player + " · " + clipLabel(clip) + " · " + clip.demo +
      " · " + clock(clip.start, clip.interval) + " → " + clock(clip.end, clip.interval) +
      (box.disabled ? t("（请检查时间范围）") :
        (clip.end - clip.start) * clip.interval < .25 ? t("（不足 0.25 秒）") : "")));
    list.append(line);
    const payload = saved ? {id: clip.id} : {demo_id: clip.demo_id, start: clip.start, end: clip.end,
      user: clip.user, first: clip.first, last: clip.last};
    return {box, clip, payload};
  });
  $("render-background").disabled = false;
  $("session-note").textContent = t("优先使用已打开的 TF2。请保持在主菜单或本地回放中。");
  $("movie-output").textContent = "";
  estimateMovies();
  $("render-dialog").showModal();
  const current = selection;
  api("/api/game").then(({existing}) => {
    if (current !== selection || !$("render-dialog").open) return;
    $("render-background").disabled = existing;
    $("session-note").textContent = existing ?
      t("已检测到 TF2。将替换当前回放，保留游戏窗口和分辨率，按所选尺寸输出。请勿最小化游戏。") :
      t("未打开游戏时会自动启动 TF2。请先登录 Steam，录制期间保持剪辑台运行。");
    estimateMovies();
  }).catch(() => {});
  api("/api/storage").then(data => {
    if (current === selection) $("movie-output").textContent = t("保存到 · ") + data.video;
  }).catch(() => {});

}

function previewMovie(job) {
  $("video-title").textContent = job.title;
  const video = $("video-player");
  video.src = "/api/renders/" + job.id + "/video";
  $("video-dialog").showModal();
  video.play().catch(() => {});
}

let movieJobs = [];

function filterMovies() {
  const query = $("movie-query").value.trim().toLowerCase();
  const status = $("movie-state").value;
  const active = job => ["waiting", "running"].includes(job.state);
  const jobs = movieJobs.filter(job => {
    if (status && !(status === "active" ? active(job) : job.state === status)) return false;
    const fields = [job.title, job.originalTitle, job.note, job.filename, job.directory, job.id,
      ...(job.ranges || []).map(pair => pair.join("-"))];
    return fields.join(" ").toLowerCase().includes(query) ||
      (/^\d+$/.test(query) && job.ranges?.some(([a, b]) => a <= Number(query) && Number(query) <= b));
  });
  const order = $("movie-order").value;
  jobs.sort((a, b) => {
    if (active(a) !== active(b)) return active(a) ? -1 : 1;
    if (active(a)) return 0;
    if (order === "name") return a.title.localeCompare(b.title, document.documentElement.lang, {numeric: true});
    if (order === "size") return (b.size || 0) - (a.size || 0);
    if (order === "duration") return b.seconds - a.seconds;
    return (b.created || 0) - (a.created || 0);
  });
  const completed = jobs.filter(job => job.state === "done");
  const bytes = completed.reduce((sum, job) => sum + job.size, 0);
  $("movie-total").textContent = t("显示 {0} / {1} 条 · 成片 {2} 个 · 占用 {3}", jobs.length, movieJobs.length, completed.length, demoSize(bytes));
  drawJobs(jobs);
}

function resetMovies() {
  $("movie-state").value = $("movie-query").value = "";
  $("movie-order").value = "recent";
  filterMovies();
}

$("movie-filters").addEventListener("input", filterMovies);
$("movie-reset").onclick = resetMovies;

function manageMovie(job, remove) {
  const form = $("movie-form");
  form.dataset.key = job.id;
  form.dataset.mode = remove ? "delete" : "edit";
  $("movie-heading").textContent = remove ? t("删除视频") : t("编辑视频");
  $("movie-fields").hidden = remove;
  $("movie-title").disabled = remove;
  $("movie-title").value = job.title;
  $("movie-note").value = job.note || "";
  $("movie-warning").hidden = !remove;
  $("movie-warning").textContent = t("永久删除「{0}」及其渲染记录？将删除本机 MP4（{1}），无法撤销。原始 DEM、收藏和其他成片不受影响。", job.title, demoSize(job.size));
  $("movie-file").textContent = t("当前文件 · ") + [job.directory, job.filename].filter(Boolean).join("\\");
  $("movie-error").textContent = "";
  $("movie-confirm").textContent = remove ? t("永久删除") : t("保存修改");
  $("movie-confirm").className = remove ? "button danger" : "button primary";
  $("movie-manage").showModal();
  if (!remove) $("movie-title").select();
}

$("movie-form").onsubmit = async event => {
  event.preventDefault();
  const {key, mode} = event.currentTarget.dataset;
  const remove = mode === "delete";
  $("movie-confirm").disabled = true;
  try {
    await api("/api/renders/" + key, remove ? "DELETE" : "POST", remove ? null : {
      title: $("movie-title").value, note: $("movie-note").value,
    });
    $("movie-manage").close();
    toast(remove ? t("已删除视频和渲染记录。") : t("视频信息已保存。"));
    await refreshRenders();
  } catch (error) {
    $("movie-error").textContent = error.message;
  } finally { $("movie-confirm").disabled = false; }
};

function updateMovieProgress(row, job) {
  row.querySelector("p").textContent = job.state === "done" && job.frames ? t("已完成 · 100%") : job.message;
  const bar = row.querySelector("progress");
  if (!bar) return;
  const label = row.querySelector(".movie-progress-label");
  if (job.state === "waiting") {
    bar.value = 0;
    label.textContent = "0%";
  } else if (job.expected) {
    bar.value = Math.min(99, Math.floor(100 * job.frames / job.expected));
    label.textContent = t("{0}% · 累计 {1} / 约 {2} 帧", bar.value, job.frames, job.expected);
  } else {
    bar.removeAttribute("value");
    label.textContent = "";
  }
}

function drawJobs(jobs) {
  const list = $("render-list");
  const ids = new Set(jobs.map(job => "job-" + job.id));
  for (const row of list.querySelectorAll(".movie-row")) {
    if (!ids.has(row.id)) row.remove();
  }
  if (!jobs.length) {
    list.replaceChildren(node("p", "empty", movieJobs.length ? t("没有匹配的视频，请调整关键词或清空筛选。") :
      t("还没有视频。选中一条击杀，点击片段详情中的「渲染 MP4」。")));
    return;
  }
  list.querySelector(".empty")?.remove();
  for (const [index, job] of jobs.entries()) {
    const id = "job-" + job.id;
    let row = $(id);
    if (!row) {
      row = node("article", "movie-row");
      row.id = id;
    }
    if (list.children[index] !== row) list.insertBefore(row, list.children[index] || null);
    const revision = JSON.stringify([job.state, job.title, job.note, job.size, job.directory]);
    if (row.dataset.revision === revision) {
      updateMovieProgress(row, job);
      continue;
    }
    row.dataset.state = job.state;
    row.dataset.revision = revision;
    const info = node("div");
    const o = job.settings;
    info.append(node("strong", "", job.title), node("small", "", o.height + "p · " + o.fps + " FPS · " +
      job.seconds.toFixed(2) + t(" 秒 · ") + (o.audio ? t("有声") : t("静音")) +
      (o.hideHud ? t(" · 无 HUD") : "") +
      (job.size ? " · " + demoSize(job.size) : "")));
    if (job.directory) info.append(node("small", "movie-path", job.directory));
    if (job.created) info.append(node("small", "", new Date(job.created * 1000).toLocaleString(document.documentElement.lang)));
    if (job.originalTitle) info.append(node("small", "", t("来源 · ") + job.originalTitle));
    if (job.note) info.append(node("small", "movie-note", job.note));
    if (job.ranges) {
      const detail = node("details");
      const timing = job.timing;
      const elapsed = timing ? t(" · 耗时 {0} 秒", timing.total.toFixed(2)) : "";
      detail.append(node("summary", "", t("{0} 段素材 → {1} 个区间 · {2}录制", job.selected, job.ranges.length, timing?.existing ? t("已有窗口") : o.background ? t("后台") : t("窗口")) + elapsed));
      if (timing) {
        detail.append(node("small", "", t("{0} · 准备和定位 {1} 秒 · 录制编码 {2} 秒 · 封装收尾 {3} 秒", timing.reused ? t("复用 TF2") : t("新启动 TF2"), timing.setup.toFixed(2), timing.recording.toFixed(2), timing.finishing.toFixed(2))));
      }
      if (o.fastSeek) detail.append(node("small", "", t("已启用长距离 Tick 定位加速")));
      if (job.filteredNotifications) {
        detail.append(node("small", "", t("录制副本已跳过 {0} 条游戏通知操作", job.filteredNotifications)));
      }
      for (const [start, end] of job.ranges) detail.append(node("small", "", `Tick ${start}–${end}`));
      info.append(detail);
    }
    const actions = node("div", "actions");
    if (job.state === "done") {
      const download = node("a", "button", t("下载 MP4"));
      download.href = "/api/renders/" + job.id + "/video?download=1";
      actions.append(action(t("预览"), "button primary", () => previewMovie(job)), download,
        action(t("编辑"), "button", () => manageMovie(job, false)),
        action(t("删除"), "text-button danger", () => manageMovie(job, true)));
    } else if (["waiting", "running"].includes(job.state)) {
      actions.append(action(t("取消"), "text-button", async () => {
        try {
          await api("/api/renders/" + job.id + "/cancel", "POST");
          refreshRenders();
        } catch (error) { toast(error.message, true); }
      }));
    }
    const status = node("div", "movie-status");
    status.append(node("p", job.state === "failed" ? "error" : ""));
    if (["waiting", "running"].includes(job.state)) {
      const bar = node("progress");
      bar.max = 100;
      bar.setAttribute("aria-label", job.title + t(" 渲染进度"));
      status.append(bar, node("small", "movie-progress-label"));
    }
    row.replaceChildren(info, status, actions);
    updateMovieProgress(row, job);
  }
}

async function refreshRenders() {
  const request = ++renderRequest;
  clearTimeout(renderTimer);
  try {
    const data = await api("/api/renders");
    if (request !== renderRequest) return;
    $("render-problem").textContent = data.problem;
    $("warm-banner").hidden = !data.warm;
    $("render-location").textContent = t("本机输出目录 · ") + data.directory;
    movieJobs = data.jobs;
    filterMovies();
    const active = data.jobs.some(job => ["waiting", "running"].includes(job.state));
    if (state.view === "renders" && (active || data.warm)) {
      renderTimer = setTimeout(refreshRenders, active ? 850 : 4000);
    }
  } catch (error) {
    if (request !== renderRequest) return;
    $("render-problem").textContent = error.message;
    if (state.view === "renders") renderTimer = setTimeout(refreshRenders, 5000);
  }
}

$("render-form").addEventListener("input", estimateMovies);
$("render-hud").onchange = () => { $("render-hud").dataset.manual = "1"; };
$("render-full").onclick = () => {
  $("movie-in").value = 0;
  $("movie-out").value = selection[0].clip.extent;
  estimateMovies();
};
$("render-form").addEventListener("submit", async event => {
  event.preventDefault();
  if ($("render-submit").disabled) return;
  submittingRender = true;
  $("render-submit").disabled = true;
  $("render-error").textContent = "";
  const picked = selectedMovies();
  try {
    await api("/api/renders", "POST", {
      clips: picked.map(item => item.payload),
      height: Number($("render-height").value), fps: Number($("render-fps").value),
      hideHud: $("render-hud").checked, hideChat: $("render-chat").checked,
      background: !$("render-background").disabled && $("render-background").checked,
      keepWarm: !$("render-warm").disabled && $("render-warm").checked,
      fastSeek: $("render-fast-seek").checked,
      original: $("movie-view").value === "original",
      audio: $("render-audio").checked, merge: !$("merge-label").hidden && $("render-merge").checked,
    });
    renderSubmitted?.(picked.map(item => item.clip));
    $("render-dialog").close();
    resetMovies();
    showPage("renders");
    window.scrollTo(0, 0);
  } catch (error) { $("render-error").textContent = error.message; }
  finally {
    submittingRender = false;
    estimateMovies();
  }
});
$("video-dialog").addEventListener("close", () => {
  $("video-player").removeAttribute("src");
  $("video-player").load();
});
$("renders-tab").onclick = () => showPage("renders");
$("render-refresh").onclick = refreshRenders;
$("warm-stop").onclick = async () => {
  try {
    await api("/api/renders/release", "POST");
    refreshRenders();
  } catch (error) { toast(error.message, true); }
};
$("render-pick").onclick = () => showPage("clips");
$("render-one").onclick = () => openRender([state.detail]);
$("render-batch").onclick = () => {
  const status = $("status-filter").value;
  openRender(state.saved.filter(c => !status || c.status === status), {saved: true});
};
if (location.hash === "#renders") showPage("renders");
