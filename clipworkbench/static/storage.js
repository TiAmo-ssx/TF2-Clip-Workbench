"use strict";

const storageDialog = $("storage-dialog");
const dataPath = $("data-path"), videoPath = $("video-path");
let paths, followLibrary, savingPaths = false;

function defaultOutput() {
  const sep = paths.browse ? "\\" : "/";
  return [dataPath.value.trim().replace(/[\\/]$/, ""), "renders", paths.stem].join(sep);
}

function showPathChanges() {
  if (followLibrary) videoPath.value = defaultOutput();
  $("copy-option").hidden = dataPath.value.trim() === paths.data;
  $("switch-note").textContent = $("copy-library").checked ?
    t("仅复制到新库。若目标已有素材库，请取消勾选以打开它。保存后页面会刷新。") :
    t("保存后页面会刷新并打开目标库。目录中没有素材库时，将创建空库。");
  message("storage-message", "");
}

async function openStorage() {
  try {
    paths = await api("/api/storage");
    const videoOnly = $("render-dialog").open;
    $("storage-library").hidden = videoOnly;
    $("storage-title").textContent = videoOnly ? t("视频保存位置") : t("存储设置");
    dataPath.value = paths.data;
    videoPath.value = paths.video;
    followLibrary = paths.video === paths.defaultVideo;
    $("copy-library").checked = true;
    for (const button of storageDialog.querySelectorAll("[data-folder]")) button.hidden = !paths.browse;
    showPathChanges();
    storageDialog.showModal();
  } catch (error) { toast(error.message, true); }
}

for (const button of document.querySelectorAll("[data-storage]")) button.onclick = openStorage;
for (const button of storageDialog.querySelectorAll("[data-folder]")) {
  button.onclick = async () => {
    const {folder, action} = button.dataset;
    button.disabled = true;
    try {
      const {path} = await api("/api/storage/" + folder + "/" + action, "POST");
      if (path && storageDialog.open && !savingPaths) {
        $(folder + "-path").value = path;
        if (folder === "video") followLibrary = false;
        showPathChanges();
      }
    } catch (error) { message("storage-message", error.message, true); }
    finally { button.disabled = false; }
  };
}
dataPath.oninput = $("copy-library").onchange = showPathChanges;
videoPath.oninput = () => {
  followLibrary = false;
  message("storage-message", "");
};
$("storage-default").onclick = () => {
  if (!$("storage-library").hidden) {
    dataPath.value = paths.defaultData;
    $("copy-library").checked = false;
  }
  followLibrary = true;
  showPathChanges();
};

storageDialog.oncancel = event => { if (savingPaths) event.preventDefault(); };
$("storage-form").onsubmit = async event => {
  event.preventDefault();
  if (savingPaths) return;
  savingPaths = true;
  const buttons = storageDialog.querySelectorAll("button, input");
  for (const el of buttons) el.disabled = true;
  message("storage-message", t("正在保存，请保留剪辑台窗口…"));
  try {
    const saved = await api("/api/storage", "POST", {
      data: dataPath.value, video: videoPath.value, copy: $("copy-library").checked,
    });
    storageDialog.close();
    if (saved.changed) {
      history.replaceState(null, "", state.view === "renders" ? "/#renders" : location.pathname);
      location.reload();
      return;
    }
    $("movie-output").textContent = t("保存到 · ") + saved.video;
    if (state.view === "renders") await refreshRenders();
    toast(t("存储设置已保存。"));
  } catch (error) { message("storage-message", error.message, true); }
  finally {
    savingPaths = false;
    for (const el of buttons) el.disabled = false;
  }
};
if (location.hash === "#storage") {
  history.replaceState(null, "", location.pathname + location.search);
  openStorage();
}
