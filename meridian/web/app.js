const $ = (id) => document.getElementById(id);

const state = {
  workspace: null,
  checkedPaths: new Set(),
  chatHistory: [],
};

async function api(url, opts = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || data.error || res.statusText);
  return data;
}

function setStatus(text) {
  $("sbMsg").textContent = text;
}

function escapeHtml(s) {
  return String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function switchSidePane(name) {
  const map = {
    explorer: ["actExplorer", "sideExplorer"],
    mapOpts: ["actMapOpts", "sideMapOpts"],
    settings: ["actSettings", "sideSettings"],
  };
  Object.entries(map).forEach(([k, [btnId, paneId]]) => {
    const active = k === name;
    $(btnId).classList.toggle("active", active);
    $(paneId).hidden = !active;
  });
}

function switchStageTab(name) {
  const map = {
    map: ["tabMap", "viewMap"],
    table: ["tabTable", "viewTable"],
    script: ["tabScript", "viewScript"],
  };
  Object.entries(map).forEach(([k, [tabId, viewId]]) => {
    const active = k === name;
    $(tabId).classList.toggle("active", active);
    $(viewId).hidden = !active;
  });
}

function toggleTheme() {
  const meta = document.querySelector('meta[name="color-scheme"]');
  const cur = meta.content === "light" ? "light" : "dark";
  const next = cur === "dark" ? "light" : "dark";
  meta.content = next;
  try {
    localStorage.setItem("meridian-scheme", next);
  } catch (_) {}
}

async function loadToolchain() {
  try {
    const data = await api("/api/toolchain?fast=true");
    $("sbArcpy").classList.toggle("ok", Boolean(data.engines.arcgis_pro.available));
    $("sbQgis").classList.toggle("ok", Boolean(data.engines.qgis.available));
    $("sbGdal").classList.toggle("ok", Boolean(data.engines.gdal.available));
  } catch (_) {}
}

async function loadConfigAndCatalog() {
  try {
    const cfg = await api("/api/config");
    $("cfgBaseUrl").value = cfg.llm_base_url || "";
    $("cfgModel").value = cfg.llm_model || "";
    $("apiPill").textContent = cfg.has_api_key ? `${cfg.llm_model}` : "API 未配置";
    $("apiPill").classList.toggle("ready", Boolean(cfg.has_api_key));

    const cat = await api("/api/map/catalog");
    $("mapPreset").innerHTML = cat.presets
      .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`)
      .join("");
    $("mapPalette").innerHTML = cat.palettes
      .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`)
      .join("");

    if (cfg.last_workspace) {
      $("folderPathInput").value = cfg.last_workspace;
    }
  } catch (_) {}
}

async function openFolderDialog() {
  if (window.pywebview && window.pywebview.api && window.pywebview.api.pick_folder) {
    const picked = await window.pywebview.api.pick_folder();
    if (picked) {
      $("folderPathInput").value = picked;
      await loadWorkspace(picked);
    }
    return;
  }
  const typed = $("folderPathInput").value.trim();
  if (typed) {
    await loadWorkspace(typed);
  } else {
    $("folderPathInput").focus();
    setStatus("请在输入框粘贴目录路径后按回车（桌面端可直接弹窗选择）");
  }
}

async function loadWorkspace(folder) {
  setStatus("正在扫描工作区...");
  try {
    const data = await api("/api/workspace/scan", {
      method: "POST",
      body: JSON.stringify({ folder }),
    });
    state.workspace = data;
    state.checkedPaths.clear();

    $("workspaceBadge").textContent = data.root;
    $("sbCrs").textContent = data.crs_list.length ? `CRS: ${data.crs_list[0]}` : "CRS: —";

    // 自动勾选前 4 个矢量图层，打开即出真实地图
    const autoVecs = data.items.filter((i) => i.kind === "vector").slice(0, 4);
    autoVecs.forEach((v) => state.checkedPaths.add(v.path));

    renderLayerTree();
    setStatus(`已加载 ${data.count} 项空间资产`);
    if (state.checkedPaths.size > 0) {
      await renderLiveMap();
    }
  } catch (err) {
    setStatus(`扫描失败: ${err.message}`);
  }
}

function renderLayerTree() {
  const box = $("layerTree");
  if (!state.workspace || !state.workspace.items.length) {
    box.innerHTML = `<div class="empty-hint">未识别到支持的 GIS 文件。</div>`;
    return;
  }
  box.innerHTML = state.workspace.items
    .map((item) => {
      const mappable = item.kind === "vector" || item.kind === "table";
      const checked = state.checkedPaths.has(item.path) ? "checked" : "";
      const tag = item.geom_type || item.kind;
      return `
        <div class="tree-row" data-path="${escapeHtml(item.path)}" data-kind="${escapeHtml(item.kind)}">
          ${mappable ? `<input type="checkbox" class="lyr-chk" data-path="${escapeHtml(item.path)}" ${checked} />` : `<span style="width:14px"></span>`}
          <span class="tree-name" title="${escapeHtml(item.path)}">${escapeHtml(item.name)}</span>
          <span class="tree-tag">${escapeHtml(tag)}</span>
        </div>`;
    })
    .join("");

  box.querySelectorAll(".lyr-chk").forEach((chk) => {
    chk.addEventListener("change", (ev) => {
      ev.stopPropagation();
      const p = chk.getAttribute("data-path");
      if (chk.checked) state.checkedPaths.add(p);
      else state.checkedPaths.delete(p);
      renderLiveMap();
    });
  });

  box.querySelectorAll(".tree-row").forEach((row) => {
    row.addEventListener("click", (ev) => {
      if (ev.target.classList.contains("lyr-chk")) return;
      const p = row.getAttribute("data-path");
      const k = row.getAttribute("data-kind");
      if (k === "vector" || k === "table") {
        openAttributeTable(p);
      }
    });
  });
}

async function openAttributeTable(path) {
  switchStageTab("table");
  setStatus("正在读取属性表...");
  try {
    const res = await api("/api/workspace/table", {
      method: "POST",
      body: JSON.stringify({ path, limit: 100 }),
    });
    $("tableTitle").textContent = `${res.name} · 显示前 ${res.row_count} 行 · ${res.columns.length} 列`;
    if (!res.columns.length) {
      $("tableContainer").innerHTML = `<div class="stage-empty">空表。</div>`;
      return;
    }
    const thead = `<tr>${res.columns.map((c) => `<th>${escapeHtml(c)}</th>`).join("")}</tr>`;
    const tbody = res.rows
      .map((r) => `<tr>${res.columns.map((c) => `<td>${escapeHtml(r[c])}</td>`).join("")}</tr>`)
      .join("");
    $("tableContainer").innerHTML = `<table class="attr-table"><thead>${thead}</thead><tbody>${tbody}</tbody></table>`;
    setStatus("属性表加载完成");
  } catch (err) {
    $("tableContainer").innerHTML = `<div class="stage-empty">${escapeHtml(err.message)}</div>`;
    setStatus("读取属性表失败");
  }
}

async function renderLiveMap() {
  const layers = [...state.checkedPaths].map((p) => ({ path: p, visible: true }));
  if (!layers.length) {
    $("liveMapImg").hidden = true;
    $("mapEmptyState").hidden = false;
    return;
  }
  setStatus("正在渲染真实多图层地图...");
  try {
    const res = await api("/api/map/render", {
      method: "POST",
      body: JSON.stringify({
        title: $("mapTitle").value.trim() || "研究区空间分布专题图",
        subtitle: $("mapSubtitle").value.trim(),
        preset_id: $("mapPreset").value || "nature_double",
        palette_id: $("mapPalette").value || "eco_atlas",
        layers,
        show_graticule: $("optGraticule").checked,
        show_north_arrow: $("optNorth").checked,
        show_scalebar: $("optScale").checked,
        show_legend: $("optLegend").checked,
        export_dpi: Number($("mapDpi").value) || 600,
      }),
    });
    const img = $("liveMapImg");
    img.src = `${res.preview_url}?t=${Date.now()}`;
    img.hidden = false;
    $("mapEmptyState").hidden = true;
    $("exportPathsBox").innerHTML =
      `PDF: ${escapeHtml(res.publication_pdf)}<br/>ArcPy: ${escapeHtml(res.native_aprx_script)}`;
    setStatus(`已渲染 ${res.rendered_layers.length} 个真实图层`);
  } catch (err) {
    setStatus(`渲染失败: ${err.message}`);
  }
}

async function saveApiConfig() {
  try {
    const res = await api("/api/config", {
      method: "POST",
      body: JSON.stringify({
        llm_base_url: $("cfgBaseUrl").value.trim(),
        llm_model: $("cfgModel").value.trim(),
        llm_api_key: $("cfgApiKey").value.trim(),
      }),
    });
    $("cfgApiKey").value = "";
    $("cfgStatus").textContent = "配置已保存至本地。";
    $("apiPill").textContent = res.has_api_key ? res.llm_model : "API 未配置";
    $("apiPill").classList.toggle("ready", Boolean(res.has_api_key));
  } catch (err) {
    $("cfgStatus").textContent = `保存失败: ${err.message}`;
  }
}

function appendChatMessage(role, text, toolEvents = []) {
  const wrap = document.createElement("div");
  wrap.className = `msg ${role}`;
  const chips = toolEvents
    .map((e) => `<span class="tool-chip">${e.ok ? "✓" : "!"} ${escapeHtml(e.tool)}</span>`)
    .join("");
  wrap.innerHTML = `${chips ? `<div>${chips}</div>` : ""}<div class="msg-body">${escapeHtml(text)}</div>`;
  $("chatMessages").appendChild(wrap);
  $("chatMessages").scrollTop = $("chatMessages").scrollHeight;
}

async function sendChat() {
  const text = $("chatInput").value.trim();
  if (!text) return;
  $("chatInput").value = "";
  appendChatMessage("user", text);
  state.chatHistory.push({ role: "user", content: text });
  $("chatHint").textContent = "思考与调用工具中...";

  try {
    const res = await api("/api/copilot/chat", {
      method: "POST",
      body: JSON.stringify({
        messages: state.chatHistory,
        workspace_context: state.workspace,
      }),
    });
    appendChatMessage("assistant", res.reply, res.tool_events || []);
    if (res.ok) {
      state.chatHistory.push({ role: "assistant", content: res.reply });
    }
    const fx = res.side_effects || {};
    if (fx.map_patch) {
      if (fx.map_patch.title) $("mapTitle").value = fx.map_patch.title;
      if (fx.map_patch.subtitle !== undefined) $("mapSubtitle").value = fx.map_patch.subtitle;
      if (fx.map_patch.preset_id) $("mapPreset").value = fx.map_patch.preset_id;
      if (fx.map_patch.palette_id) $("mapPalette").value = fx.map_patch.palette_id;
      if (fx.map_patch.show_graticule !== undefined) $("optGraticule").checked = fx.map_patch.show_graticule;
      if (fx.map_patch.show_north_arrow !== undefined) $("optNorth").checked = fx.map_patch.show_north_arrow;
      if (fx.map_patch.show_scalebar !== undefined) $("optScale").checked = fx.map_patch.show_scalebar;
      if (fx.map_patch.show_legend !== undefined) $("optLegend").checked = fx.map_patch.show_legend;
      switchStageTab("map");
      await renderLiveMap();
    }
    if (fx.last_script) {
      $("scriptEditor").value = fx.last_script;
      $("terminalOut").textContent =
        (fx.last_terminal?.stdout || "") + (fx.last_terminal?.stderr ? `\n[STDERR]\n${fx.last_terminal.stderr}` : "");
    }
  } catch (err) {
    appendChatMessage("assistant", `请求失败: ${err.message}`);
  } finally {
    $("chatHint").textContent = "自动感知当前工作区";
  }
}

async function runScript() {
  const code = $("scriptEditor").value.trim();
  if (!code) return;
  $("terminalOut").textContent = "正在沙箱中执行...";
  try {
    const res = await api("/api/script/run", {
      method: "POST",
      body: JSON.stringify({ code }),
    });
    $("terminalOut").textContent =
      `[exit=${res.returncode}]\n${res.stdout || ""}${res.stderr ? `\n[STDERR]\n${res.stderr}` : ""}`;
  } catch (err) {
    $("terminalOut").textContent = `执行异常: ${err.message}`;
  }
}

document.addEventListener("DOMContentLoaded", () => {
  $("actExplorer").addEventListener("click", () => switchSidePane("explorer"));
  $("actMapOpts").addEventListener("click", () => switchSidePane("mapOpts"));
  $("actSettings").addEventListener("click", () => switchSidePane("settings"));

  $("tabMap").addEventListener("click", () => switchStageTab("map"));
  $("tabTable").addEventListener("click", () => switchStageTab("table"));
  $("tabScript").addEventListener("click", () => switchStageTab("script"));

  $("btnTheme").addEventListener("click", toggleTheme);
  $("btnOpenFolder").addEventListener("click", openFolderDialog);
  $("folderPathInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.value.trim()) loadWorkspace(e.target.value.trim());
  });
  $("btnQuickRender").addEventListener("click", renderLiveMap);
  $("btnRenderSide").addEventListener("click", renderLiveMap);
  $("btnSaveConfig").addEventListener("click", saveApiConfig);
  $("btnRunScript").addEventListener("click", runScript);
  $("btnSendChat").addEventListener("click", sendChat);
  $("btnClearChat").addEventListener("click", () => {
    state.chatHistory = [];
    $("chatMessages").innerHTML = "";
  });
  $("chatInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendChat();
    }
  });

  loadToolchain();
  loadConfigAndCatalog();
});
