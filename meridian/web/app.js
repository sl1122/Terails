const $ = (id) => document.getElementById(id);

function makeTileStyle(styleKey, attribution) {
  return {
    version: 8,
    sources: {
      tiles: {
        type: "raster",
        tiles: [`${location.origin}/api/tiles/${styleKey}/{z}/{x}/{y}.png`],
        tileSize: 256,
        attribution,
      },
    },
    layers: [{ id: "base", type: "raster", source: "tiles" }],
  };
}

const BASEMAPS = {
  esri_dark_gray: makeTileStyle("esri_dark_gray", "© Esri Dark Gray"),
  amap_light: makeTileStyle("amap_light", "© AutoNavi"),
  esri_light_gray: makeTileStyle("esri_light_gray", "© Esri Light Gray"),
  amap_sat: makeTileStyle("amap_sat", "© AutoNavi Imagery"),
  esri_sat: makeTileStyle("esri_sat", "© Esri Imagery"),
  osm: makeTileStyle("osm", "© OpenStreetMap"),
  blank_dark: {
    version: 8,
    sources: {},
    layers: [{ id: "bg", type: "background", paint: { "background-color": "#111318" } }],
  },
  blank_light: {
    version: 8,
    sources: {},
    layers: [{ id: "bg", type: "background", paint: { "background-color": "#f4f6f8" } }],
  },
};

const LAYER_COLORS = ["#64b587", "#e07a5f", "#60a5fa", "#eab308", "#a78bfa", "#2dd4bf"];

const state = {
  workspace: null,
  producedItems: [],
  checkedPaths: new Set(),
  activeOrder: [], // 有序的工作与出图图层路径（从底到顶渲染，列表顶部显示最上层）
  hiddenPaths: new Set(), // 仍在工作图层中但临时隐藏显示的图层
  layerStyles: new Map(), // path -> { label, color, alpha, label_field }
  geojsonCache: new Map(),
  rasterBoundsCache: new Map(), // path -> [[lng, lat], ...]
  map: null,
  config: null,
  chatHistory: [],
  activeTab: "interactive",
  activeMode: "assist",
  selectedTable: "",
  lastOutput: "",
  uiErrors: [],
  ws: null,
  wsRetryMs: 1000,
  basemapEnabled: true,
  lastOnlineBasemap: "esri_dark_gray",
  chatEngine: "__agent_bridge__",
  currentPlanMeta: {},
  tableData: { path: "", name: "", columns: [], rows: [], sortCol: "", sortAsc: true, filter: "" },
  currentQgisSchema: null,
  lastPubPdf: "",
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

function setStatus(msg) {
  $("sbMsg").textContent = msg;
}

function escapeHtml(s) {
  return String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function renderMarkdown(md) {
  const text = String(md || "");
  const codeBlocks = [];
  let safe = escapeHtml(text).replace(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = codeBlocks.length;
    codeBlocks.push(`<pre><code>${code}</code></pre>`);
    return `@@CODEBLOCK_${idx}@@`;
  });
  safe = safe
    .replace(/^### (.+)$/gm, "<h3>$1</h3>")
    .replace(/^## (.+)$/gm, "<h2>$1</h2>")
    .replace(/^# (.+)$/gm, "<h1>$1</h1>")
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/^[-*] (.+)$/gm, "<li>$1</li>")
    .replace(/(<li>[\s\S]*?<\/li>)/g, "<ul>$1</ul>")
    .replace(/<\/ul>\s*<ul>/g, "")
    .replace(/\n{2,}/g, "</p><p>")
    .replace(/\n/g, "<br/>");
  safe = `<p>${safe}</p>`;
  codeBlocks.forEach((html, i) => {
    safe = safe.replace(`@@CODEBLOCK_${i}@@`, html);
  });
  return safe;
}

function allAvailableLayers() {
  const base = state.workspace?.items || [];
  return [...state.producedItems, ...base];
}

function getLayerMeta(path) {
  return allAvailableLayers().find((i) => i.path === path) || null;
}

function isInternalTableName(name = "") {
  const low = String(name).toLowerCase();
  return low.includes("dirtyareas") || low.includes("dirtyobjects") || low.includes("nd_junctions") || low.includes("/n_1_") || low.startsWith("n_1_");
}

function getSmartLayerStyle(path, geomType = "", idx = 0) {
  const saved = state.layerStyles.get(path) || {};
  const low = String(path || "").toLowerCase();
  const isLight = getCurrentTheme() === "light";
  const isRaster = /\.(tif|tiff|img)$/i.test(low);
  let defColor = LAYER_COLORS[idx % LAYER_COLORS.length];
  let defAlpha = 0.45;
  let defCmap = "viridis";
  let isBoundary = false;

  if (isRaster) {
    defColor = "#f59e0b";
    defAlpha = 0.78;
    if (/(dem|高程|elev)/i.test(low)) defCmap = "terrain";
    else if (/(slope|坡度|resist|阻力)/i.test(low)) defCmap = "YlOrRd";
    else if (/(lulc|土地利用|landuse|glc)/i.test(low)) defCmap = "tab10";
    else if (/(hq|habitat|eco|green|生态|生境)/i.test(low)) defCmap = "RdYlGn";
  } else if (/(street|bound|district|admin|county|city|aoi|案例区|研究区|街道|边界|行政|区划)/i.test(low) && !/(格网|grid|fishnet)/i.test(low) && geomType.includes("Polygon")) {
    defColor = isLight ? "#475569" : "#94a3b8";
    defAlpha = 0.06;
    isBoundary = true;
  } else if (/(park|green|forest|eco|veg|公园|绿地|林地)/i.test(low)) {
    defColor = "#2e8b57";
    defAlpha = geomType.includes("Polygon") ? 0.46 : 0.88;
  } else if (/(qgis_runs|buffer|clip|cover|count|service|缓冲|覆盖|选址)/i.test(low)) {
    defColor = "#f59e0b";
    defAlpha = geomType.includes("Polygon") ? 0.34 : 0.92;
  } else if (/(road|highway|street_line|路网|道路)/i.test(low) || geomType.includes("Line")) {
    defColor = isLight ? "#64748b" : "#94a3b8";
    defAlpha = 0.65;
  } else if (/(water|river|lake|水系|河流)/i.test(low)) {
    defColor = "#38bdf8";
    defAlpha = 0.55;
  } else if (geomType.includes("Point")) {
    defColor = "#34d399";
    defAlpha = 0.8;
  } else if (geomType.includes("Polygon")) {
    defAlpha = 0.28;
  }

  return {
    color: saved.color || defColor,
    cmap: saved.cmap || defCmap,
    alpha: typeof saved.alpha === "number" ? saved.alpha : defAlpha,
    label: saved.label || "",
    label_field: saved.label_field || "",
    isBoundary,
  };
}

function getGisZRank(path) {
  const low = String(path || "").toLowerCase();
  if (/\.(tif|tiff|img)$/i.test(low)) return 0;
  const meta = getLayerMeta(path);
  const g = (meta?.geom_type || "").toLowerCase();
  if (g.includes("polygon")) {
    return /(street|bound|district|admin|aoi|案例区|研究区|街道|边界|行政)/i.test(low) && !/(格网|grid)/i.test(low) ? 1 : 2;
  }
  if (g.includes("line")) return 3;
  if (g.includes("point")) return 4;
  return 2;
}

function addActiveLayer(path, autoSort = true) {
  if (!path) return;
  state.checkedPaths.add(path);
  state.hiddenPaths.delete(path);
  if (!state.activeOrder.includes(path)) {
    state.activeOrder.push(path);
    if (autoSort) {
      state.activeOrder.sort((a, b) => getGisZRank(a) - getGisZRank(b));
    }
  }
}

function removeActiveLayer(path) {
  state.checkedPaths.delete(path);
  state.hiddenPaths.delete(path);
  state.activeOrder = state.activeOrder.filter((p) => p !== path);
}

function moveActiveLayer(path, delta) {
  const idx = state.activeOrder.indexOf(path);
  const next = idx + delta;
  if (idx < 0 || next < 0 || next >= state.activeOrder.length) return;
  const [item] = state.activeOrder.splice(idx, 1);
  state.activeOrder.splice(next, 0, item);
  renderActiveLayers();
  renderLayerStyleEditor();
  syncMapLayers();
}

function registerProducedLayer(filePath, labelHint = "") {
  if (!filePath) return;
  const exists = state.producedItems.some((i) => i.path === filePath);
  const name = labelHint || filePath.split(/[\\/]/).pop();
  const isRaster = /\.(tif|tiff|img)$/i.test(filePath);
  const isTable = /\.(csv|xlsx|xls|dbf)$/i.test(filePath);
  if (!exists) {
    state.producedItems.unshift({
      id: `out_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
      name,
      path: filePath,
      kind: isRaster ? "raster" : isTable ? "table" : "vector",
      geom_type: isRaster ? "Raster" : isTable ? "Table" : "Output",
      is_produced: true,
    });
  }
  if (!isTable) addActiveLayer(filePath, true);
  state.lastOutput = filePath;
  renderActiveLayers();
  renderLayerTree();
  renderLayerStyleEditor();
  if (state.currentQgisSchema) renderQgisParamForm(state.currentQgisSchema);
  reportUiState();
}

function getCheckedLayersSnapshot() {
  return state.activeOrder
    .filter((p) => !state.hiddenPaths.has(p))
    .map((p, idx) => {
      const meta = getLayerMeta(p);
      const st = getSmartLayerStyle(p, meta?.geom_type || "", idx);
      return {
        path: p,
        label: st.label,
        color: st.color,
        alpha: st.alpha,
        label_field: st.label_field,
      };
    });
}

function reportUiState() {
  if (!state.ws || state.ws.readyState !== WebSocket.OPEN) return;
  state.ws.send(
    JSON.stringify({
      type: "state",
      payload: {
        active_tab: state.activeTab,
        active_mode: state.activeMode,
        workspace: state.workspace?.root || "",
        checked_layer_count: state.checkedPaths.size,
        checked_layers: getCheckedLayersSnapshot(),
        selected_table: state.selectedTable,
        last_output: state.lastOutput,
        basemap: $("basemapSelect").value,
        ui_errors: state.uiErrors.slice(-10),
      },
    })
  );
}

function showLiveBanner(text, ttlMs = 4500) {
  const b = $("liveBanner");
  b.textContent = text;
  b.hidden = false;
  clearTimeout(showLiveBanner._timer);
  showLiveBanner._timer = setTimeout(() => {
    b.hidden = true;
  }, ttlMs);
}

function formatRichStepContext(step, planMeta = null) {
  const m = planMeta || state.currentPlanMeta || {};
  return [
    `[Meridian GIS Plan Intervention · #${step.id || "step"}]`,
    m.title ? `- 总任务目标: ${m.title}` : "",
    m.crs ? `- 锁定坐标系: ${m.crs}` : "",
    m.scope ? `- 方法口径: ${m.scope}` : "",
    `- 当前阶段: ${step.title || ""} (${step.status || "pending"} | ${step.engine || ""} ${step.alg_id ? `· ${step.alg_id}` : ""})`,
    step.goal ? `- 阶段目标: ${step.goal}` : "",
    step.inputs && Object.keys(step.inputs).length ? `- 输入数据: ${JSON.stringify(step.inputs)}` : "",
    step.params && Object.keys(step.params).length ? `- 执行参数: ${JSON.stringify(step.params)}` : "",
    step.verification ? `- 验收门禁: ${step.verification}` : "",
    step.output ? `- 产出路径: ${step.output} (${step.output_exists ? "已存在" : "未生成"})` : "",
    `- 人工干预要求: （请在此说明需要调整的参数、口径或重跑指令）`,
  ]
    .filter(Boolean)
    .join("\n");
}

async function handleUiAction(action, payload = {}) {
  const p = payload || {};
  if (action === "live_status" && p.text) {
    showLiveBanner(p.text, 5500);
    setStatus(p.text);
  } else if (action === "add_and_focus_layer" && p.path) {
    registerProducedLayer(p.path, p.label || "");
    if (/\.(csv|xlsx|xls|dbf)$/i.test(p.path)) {
      await openTable(p.path);
    } else {
      switchTopTab("interactive");
      await syncMapLayers();
    }
    showLiveBanner(`+ 新增图层：${p.label || p.path.split(/[\\/]/).pop()}`);
  } else if (action === "show_publication" && p.preview_url) {
    if (p.title) $("mapTitle").value = p.title;
    switchTopTab("publication");
    const img = $("pubMapImg");
    img.src = `${p.preview_url}?t=${Date.now()}`;
    img.hidden = false;
    $("pubEmpty").hidden = true;
    if (p.pdf) {
      state.lastPubPdf = p.pdf;
      $("btnOpenPubDir").hidden = false;
    }
    showLiveBanner("✓ 600 DPI 科研成图已生成");
  } else if (action === "refresh_pipeline") {
    refreshPipelineView();
  } else if (action === "open_folder" && p.folder) {
    $("folderInput").value = p.folder;
    await loadWorkspace(p.folder);
    showLiveBanner(`已同步工作区：${p.folder}`);
  } else if (action === "switch_tab" && p.tab) {
    switchTopTab(p.tab);
  } else if (action === "set_mode" && p.mode) {
    setCollabMode(p.mode);
  } else if (action === "set_basemap" && p.basemap) {
    $("basemapSelect").value = p.basemap;
    applyBasemap(p.basemap);
  } else if (action === "set_layer_style" && p.path) {
    const cur = state.layerStyles.get(p.path) || {};
    if (p.label !== undefined) cur.label = p.label;
    if (p.color !== undefined) cur.color = p.color;
    if (p.label_field !== undefined) cur.label_field = p.label_field;
    state.layerStyles.set(p.path, cur);
    renderLayerStyleEditor();
    await syncMapLayers();
  } else if (action === "update_map_style") {
    if (p.title) $("mapTitle").value = p.title;
    if (p.subtitle !== undefined) $("mapSubtitle").value = p.subtitle;
    if (p.preset_id) $("mapPreset").value = p.preset_id;
    if (p.palette_id) $("mapPalette").value = p.palette_id;
    await renderPublicationMap();
  } else if (action === "render_publication") {
    await renderPublicationMap();
  } else if (action === "open_table" && p.path) {
    await openTable(p.path);
  } else if (action === "update_script_terminal") {
    showLiveBanner("Python 沙箱脚本已执行完成");
  } else if (action === "agent_chat_reply" && p.content) {
    if ($("copilotPane").hidden) setCollabMode("assist");
    const aWrap = document.createElement("div");
    aWrap.className = "msg assistant";
    const toolsHtml = (p.tools || []).map((t) => `<span class="tool-badge">✓ ${escapeHtml(t)}</span>`).join("");
    const reasonHtml = p.reasoning
      ? `<details class="reasoning-box"><summary>Agent 思路 (${p.reasoning.length} 字)</summary><div class="reasoning-content">${escapeHtml(p.reasoning)}</div></details>`
      : "";
    aWrap.innerHTML = `<div class="tools-slot"><span class="tool-badge">⚡ ${escapeHtml(p.agent_name || "External Agent")}</span>${toolsHtml}</div>${reasonHtml}<div class="md-body">${renderMarkdown(p.content)}</div>`;
    $("chatMessages").appendChild(aWrap);
    $("chatMessages").scrollTop = $("chatMessages").scrollHeight;
    state.chatHistory.push({ role: "assistant", content: p.content });
    showLiveBanner(`⚡ ${p.agent_name || "External Agent"} 已回复`);
  } else if (action === "toggle_copilot") {
    toggleCopilot();
  }
  reportUiState();
}

function connectControlBus() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  try {
    const ws = new WebSocket(`${proto}://${location.host}/ws/control`);
    state.ws = ws;
    ws.onopen = () => {
      state.wsRetryMs = 1000;
      reportUiState();
    };
    ws.onmessage = async (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type !== "action") return;
        await handleUiAction(msg.action, msg.payload || {});
      } catch (err) {
        state.uiErrors.push(String(err));
        reportUiState();
      }
    };
    ws.onclose = () => {
      const wait = state.wsRetryMs;
      state.wsRetryMs = Math.min(state.wsRetryMs * 2, 8000);
      setTimeout(connectControlBus, wait);
    };
  } catch (_) {}
}

function getCurrentTheme() {
  return document.querySelector('meta[name="color-scheme"]')?.content === "light" ? "light" : "dark";
}

function getEffectiveBasemapKey() {
  if (!state.basemapEnabled) {
    return getCurrentTheme() === "light" ? "blank_light" : "blank_dark";
  }
  return $("basemapSelect")?.value || state.lastOnlineBasemap || "esri_dark_gray";
}

function updateBasemapToggleUI() {
  const btn = $("btnToggleBasemap");
  const sel = $("basemapSelect");
  if (btn) btn.textContent = state.basemapEnabled ? "底图: 开" : "底图: 关";
  if (sel) sel.style.opacity = state.basemapEnabled ? "1" : "0.45";
}

function toggleBasemap() {
  state.basemapEnabled = !state.basemapEnabled;
  try {
    localStorage.setItem("meridian-basemap-on", state.basemapEnabled ? "1" : "0");
  } catch (_) {}
  updateBasemapToggleUI();
  applyBasemap(getEffectiveBasemapKey());
  setStatus(state.basemapEnabled ? "已开启高速缓存底图" : "已关闭在线底图（纯色极速画布）");
}

function initMapLibre() {
  if (typeof maplibregl === "undefined") {
    $("maplibreCanvas").innerHTML = `<div class="empty-tip" style="margin:auto;padding-top:120px;">离线模式下可直接切至「出版布局」渲染真实本地图层。</div>`;
    return;
  }
  try {
    if (localStorage.getItem("meridian-basemap-on") === "0") {
      state.basemapEnabled = false;
    }
  } catch (_) {}
  if (getCurrentTheme() === "light") {
    $("basemapSelect").value = "amap_light";
    state.lastOnlineBasemap = "amap_light";
  }
  updateBasemapToggleUI();
  state.map = new maplibregl.Map({
    container: "maplibreCanvas",
    style: BASEMAPS[getEffectiveBasemapKey()] || BASEMAPS.esri_dark_gray,
    center: [114.25, 22.72],
    zoom: 9.5,
    fadeDuration: 0,
    maxTileCacheSize: 256,
  });
  state.map.addControl(new maplibregl.NavigationControl({ showCompass: true }), "top-right");
  state.map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
  state.map.on("load", () => {
    if (state.checkedPaths.size > 0) syncMapLayers();
  });
}

function applyBasemap(key) {
  if (!state.map) return;
  if (key !== "blank_dark" && key !== "blank_light") {
    state.lastOnlineBasemap = key;
    if (!state.basemapEnabled) {
      state.basemapEnabled = true;
      updateBasemapToggleUI();
    }
  }
  state.map.setStyle(BASEMAPS[key] || BASEMAPS.esri_dark_gray);
  // 双保险重绘图层：解决 MapLibre 切换深浅材质/底图时 style.load 瞬间 isStyleLoaded() 为 false 导致图层丢失
  state.map.once("style.load", () => _doSyncMapLayers(true));
  setTimeout(() => _doSyncMapLayers(true), 240);
}

function switchRail(name) {
  const map = {
    explorer: ["actExplorer", "paneExplorer"],
    toolbox: ["actToolbox", "paneToolbox"],
    carto: ["actCarto", "paneCarto"],
    settings: ["actSettings", "paneSettings"],
  };
  Object.entries(map).forEach(([k, [btn, pane]]) => {
    const on = k === name;
    $(btn).classList.toggle("active", on);
    $(pane).hidden = !on;
  });
  if (name === "toolbox" && !$("qgisAlgList").children.length) {
    loadQgisAlgorithms("");
  }
  if (name === "carto") renderLayerStyleEditor();
}

function switchTopTab(name) {
  const valid = name === "publication" || name === "pipeline" ? name : "interactive";
  state.activeTab = valid;
  const map = {
    interactive: ["tabInteractive", "viewInteractive"],
    publication: ["tabPublication", "viewPublication"],
    pipeline: ["tabPipeline", "viewPipeline"],
  };
  Object.entries(map).forEach(([k, [tab, view]]) => {
    const on = k === valid;
    $(tab).classList.toggle("active", on);
    $(view).hidden = !on;
  });
  if (valid === "interactive" && state.map) setTimeout(() => state.map.resize(), 40);
  if (valid === "pipeline") refreshPipelineView();
  reportUiState();
}

function setCollabMode(mode) {
  state.activeMode = mode;
  const open = mode !== "manual";
  $("copilotPane").hidden = !open;
  $("shellGrid").classList.toggle("copilot-collapsed", !open);
  $("btnToggleCopilot").classList.toggle("active", open);
  $("chkAutoApprove").checked = mode === "auto";
  setStatus(open ? "已展开 AI 助手（外部 Agent 桥接 / 内置 API）" : "已收起 AI 助手（纯手工模式）");
  if (state.map) setTimeout(() => state.map.resize(), 60);
  reportUiState();
}

function getStepActionSpec(s) {
  if (!s.output || !s.output_exists) return null;
  const kind = s.output_kind || "";
  if (kind === "layer") return { label: "叠加到地图", act: "layer" };
  if (kind === "table") return { label: "在属性表打开", act: "table" };
  if (kind === "image") return { label: "查看出版图", act: "image" };
  if (kind === "project") return { label: "用 ArcGIS Pro 打开", act: "project" };
  if (kind === "dir") return { label: "打开目录", act: "dir" };
  return { label: "定位文件", act: "dir" };
}

async function refreshPipelineView() {
  try {
    const res = await api("/api/pipeline/steps");
    const box = $("pipelineList");
    const meta = res.meta || {};
    state.currentPlanMeta = meta;
    const steps = res.steps || [];

    if (!steps.length && !meta.title) {
      box.innerHTML = `<div class="empty-tip">暂无执行规划。由外部 Agent 推送结构化规划或运行 QGIS 算法后自动生成。</div>`;
      return;
    }

    const doneCnt = steps.filter((s) => s.status === "completed" || s.status === "done").length;
    const findingsHtml = (meta.findings || []).length
      ? `<ul class="plan-findings">${meta.findings.map((f) => `<li>${escapeHtml(f)}</li>`).join("")}</ul>`
      : "";

    const briefHtml = meta.title
      ? `
      <div class="plan-brief">
        <div class="row-gap" style="justify-content:space-between;">
          <div class="plan-brief-title">${escapeHtml(meta.title)}</div>
          <span class="tree-tag">${doneCnt}/${steps.length} 已完成</span>
        </div>
        <div class="row-gap" style="flex-wrap:wrap;">
          ${meta.crs ? `<span class="tree-tag">CRS: ${escapeHtml(meta.crs)}</span>` : ""}
          ${meta.scope ? `<span class="tree-tag">${escapeHtml(meta.scope)}</span>` : ""}
        </div>
        ${meta.proxy_warning ? `<div class="plan-warn">⚠ ${escapeHtml(meta.proxy_warning)}</div>` : ""}
        ${findingsHtml}
      </div>`
      : "";

    const statusLabel = { completed: "已完成", done: "已完成", running: "执行中", pending: "待执行", failed: "失败" };
    const stepsHtml = steps
      .map((s, idx) => {
        const stKey = s.status === "done" ? "completed" : s.status || "pending";
        const actSpec = getStepActionSpec(s);
        const paramTxt = s.params && Object.keys(s.params).length ? JSON.stringify(s.params) : "";
        const qaBadge =
          s.qa_status === "PASS"
            ? `<span class="tree-tag qa-pass">QA 通过</span>`
            : s.qa_status === "FAIL"
            ? `<span class="tree-tag qa-fail">QA 未过</span>`
            : "";
        return `
        <div class="plan-step-card st-${escapeHtml(stKey)}" data-idx="${idx}">
          <div class="row-gap" style="justify-content:space-between;">
            <strong>${idx + 1}. ${escapeHtml(s.title)}</strong>
            <div class="row-gap">
              ${qaBadge}
              <span class="tree-tag">${escapeHtml(statusLabel[stKey] || stKey)} · ${escapeHtml(s.engine)}${s.elapsed_s ? ` · ${s.elapsed_s}s` : ""}</span>
            </div>
          </div>
          <div class="step-meta-grid">
            ${s.goal ? `<span class="step-meta-k">阶段目标</span><span>${escapeHtml(s.goal)}</span>` : ""}
            ${paramTxt ? `<span class="step-meta-k">关键参数</span><span class="mono-dim">${escapeHtml(paramTxt)}</span>` : ""}
            ${s.output ? `<span class="step-meta-k">真实产物</span><span class="mono-dim">${escapeHtml(s.output)}${s.output_exists ? "" : " (尚未生成)"}</span>` : ""}
          </div>
          ${s.verification ? `<div class="step-gate"><strong>验收门禁：</strong>${escapeHtml(s.verification)}</div>` : ""}
          <div class="row-gap" style="margin-top:2px;">
            ${actSpec ? `<button class="btn-primary-xs act-preview" data-idx="${idx}" data-act="${actSpec.act}">${actSpec.label}</button>` : ""}
            <button class="btn-outline-xs act-copy" data-idx="${idx}">复制结构化上下文</button>
            <button class="btn-outline-xs act-intervene" data-idx="${idx}">直发 Agent 干预</button>
          </div>
        </div>`;
      })
      .join("");

    box.innerHTML = briefHtml + stepsHtml;

    box.querySelectorAll(".act-preview").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const s = steps[Number(btn.getAttribute("data-idx"))];
        const act = btn.getAttribute("data-act");
        if (!s?.output) return;
        try {
          if (act === "layer") {
            registerProducedLayer(s.output, s.title);
            switchTopTab("interactive");
            await syncMapLayers();
            showLiveBanner(`已在地图聚焦：${s.title}`);
          } else if (act === "table") {
            await openTable(s.output);
          } else if (act === "image") {
            if (/\.png$/i.test(s.output)) {
              switchTopTab("publication");
              const img = $("pubMapImg");
              img.src = `/api/map/preview/${encodeURIComponent(s.output.split(/[\\/]/).pop())}?t=${Date.now()}`;
              img.hidden = false;
              $("pubEmpty").hidden = true;
            } else {
              await api("/api/system/open-folder", { method: "POST", body: JSON.stringify({ path: s.output }) });
            }
          } else if (act === "project") {
            await api("/api/system/launch-native", { method: "POST", body: JSON.stringify({ app_name: "arcgis_pro", target_path: s.output }) });
            setStatus("正在用 ArcGIS Pro 打开工程...");
          } else {
            await api("/api/system/open-folder", { method: "POST", body: JSON.stringify({ path: s.output }) });
          }
        } catch (err) {
          setStatus(`打开失败: ${err.message}`);
        }
      });
    });

    box.querySelectorAll(".act-copy").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const s = steps[Number(btn.getAttribute("data-idx"))];
        const ctx = formatRichStepContext(s, meta);
        try {
          await navigator.clipboard.writeText(ctx);
          btn.textContent = "已复制 ✓";
          setTimeout(() => (btn.textContent = "复制结构化上下文"), 1500);
        } catch (_) {
          setStatus("剪贴板不可用，请点击「直发 Agent 干预」");
        }
      });
    });

    box.querySelectorAll(".act-intervene").forEach((btn) => {
      btn.addEventListener("click", () => {
        const s = steps[Number(btn.getAttribute("data-idx"))];
        setCollabMode("assist");
        $("chatInput").value = formatRichStepContext(s, meta);
        $("chatInput").focus();
      });
    });
  } catch (_) {}
}

function toggleCopilot() {
  const hidden = $("copilotPane").hidden;
  setCollabMode(hidden ? "assist" : "manual");
}

function syncTitlebarTheme(theme) {
  try {
    if (window.pywebview?.api?.set_titlebar_theme) {
      window.pywebview.api.set_titlebar_theme(theme);
    }
  } catch (_) {}
}

function toggleTheme() {
  const meta = document.querySelector('meta[name="color-scheme"]');
  const next = meta.content === "light" ? "dark" : "light";
  meta.content = next;
  try {
    localStorage.setItem("meridian-scheme", next);
  } catch (_) {}
  syncTitlebarTheme(next);
  if (!state.basemapEnabled) {
    applyBasemap(next === "light" ? "blank_light" : "blank_dark");
  } else {
    const cur = $("basemapSelect").value;
    if (next === "light" && cur === "esri_dark_gray") {
      $("basemapSelect").value = "amap_light";
      applyBasemap("amap_light");
    } else if (next === "dark" && (cur === "amap_light" || cur === "esri_light_gray")) {
      $("basemapSelect").value = "esri_dark_gray";
      applyBasemap("esri_dark_gray");
    }
  }
}

let _syncMapRunning = false;
let _syncMapPending = false;
let _syncMapTimer = null;

function syncMapLayers() {
  return new Promise((resolve) => {
    clearTimeout(_syncMapTimer);
    _syncMapTimer = setTimeout(async () => {
      await _doSyncMapLayers();
      resolve();
    }, 90);
  });
}

async function _doSyncMapLayers(force = false) {
  if (!state.map) return;
  const styleReady = Boolean(state.map.getStyle && state.map.getStyle());
  if (!force && !state.map.isStyleLoaded()) return;
  if (force && !styleReady) return;
  if (_syncMapRunning) {
    _syncMapPending = true;
    return;
  }
  _syncMapRunning = true;
  try {
    await _renderMapLayersInner();
  } finally {
    _syncMapRunning = false;
    if (_syncMapPending) {
      _syncMapPending = false;
      _doSyncMapLayers(true);
    }
  }
}

async function _renderMapLayersInner() {
  if (!state.map || !state.map.getStyle()) return;

  for (const id of state.map.getStyle().layers.map((l) => l.id)) {
    if (id.startsWith("meridian_lyr_")) state.map.removeLayer(id);
  }
  for (const sid of Object.keys(state.map.getStyle().sources)) {
    if (sid.startsWith("meridian_src_")) state.map.removeSource(sid);
  }

  const visiblePaths = state.activeOrder.filter((p) => !state.hiddenPaths.has(p));
  let idx = 0;
  for (const path of visiblePaths) {
    try {
      const srcId = `meridian_src_${idx}`;
      const meta = getLayerMeta(path);
      if (/\.(tif|tiff|img)$/i.test(path)) {
        const st = getSmartLayerStyle(path, "Raster", idx);
        const ov = await api("/api/map/raster", { method: "POST", body: JSON.stringify({ path, cmap: st.cmap || "viridis" }) });
        state.rasterBoundsCache.set(path, ov.coordinates);
        state.map.addSource(srcId, { type: "image", url: `${ov.image_url}?t=${Date.now()}`, coordinates: ov.coordinates });
        state.map.addLayer({ id: `meridian_lyr_ras_${idx}`, type: "raster", source: srcId, paint: { "raster-opacity": st.alpha } });
        idx += 1;
        continue;
      }

      let gj = state.geojsonCache.get(path);
      if (!gj) {
        gj = await api("/api/map/geojson", { method: "POST", body: JSON.stringify({ path }) });
        state.geojsonCache.set(path, gj);
      }
      const firstType = gj.features?.[0]?.geometry?.type || meta?.geom_type || "";
      const st = getSmartLayerStyle(path, firstType, idx);
      state.map.addSource(srcId, { type: "geojson", data: gj });

      if (firstType.includes("Polygon")) {
        state.map.addLayer({
          id: `meridian_lyr_fill_${idx}`,
          type: "fill",
          source: srcId,
          paint: { "fill-color": st.color, "fill-opacity": st.alpha },
        });
        state.map.addLayer({
          id: `meridian_lyr_line_${idx}`,
          type: "line",
          source: srcId,
          paint: {
            "line-color": st.color,
            "line-width": st.isBoundary ? 1.6 : 1.1,
            "line-opacity": st.isBoundary ? 0.92 : 0.85,
          },
        });
      } else if (firstType.includes("Line")) {
        state.map.addLayer({
          id: `meridian_lyr_line_${idx}`,
          type: "line",
          source: srcId,
          paint: { "line-color": st.color, "line-width": 0.95, "line-opacity": st.alpha },
        });
      } else {
        const featCount = gj.features?.length || 0;
        const isDense = featCount > 300;
        state.map.addLayer({
          id: `meridian_lyr_pt_${idx}`,
          type: "circle",
          source: srcId,
          paint: {
            "circle-radius": isDense ? 2.6 : 4.8,
            "circle-color": st.color,
            "circle-opacity": st.alpha,
            "circle-stroke-color": isDense ? "rgba(15,23,42,0.55)" : "#ffffff",
            "circle-stroke-width": isDense ? 0.5 : 1.1,
          },
        });
      }
      idx += 1;
    } catch (_) {}
  }
  fitMapToLoadedLayers();
  reportUiState();
}

function fitMapToLoadedLayers() {
  if (!state.map || typeof maplibregl === "undefined") return;
  const bounds = new maplibregl.LngLatBounds();
  let hasAny = false;
  for (const path of state.checkedPaths) {
    const rCoords = state.rasterBoundsCache.get(path);
    if (Array.isArray(rCoords)) {
      for (const pt of rCoords) {
        if (Array.isArray(pt) && Math.abs(pt[0]) <= 180 && Math.abs(pt[1]) <= 90) {
          bounds.extend([pt[0], pt[1]]);
          hasAny = true;
        }
      }
    }
    const gj = state.geojsonCache.get(path);
    if (!gj?.features) continue;
    for (const f of gj.features.slice(0, 400)) {
      const g = f.geometry;
      if (!g) continue;
      const walk = (c) => {
        if (typeof c[0] === "number" && typeof c[1] === "number") {
          if (Math.abs(c[0]) <= 180 && Math.abs(c[1]) <= 90) {
            bounds.extend([c[0], c[1]]);
            hasAny = true;
          }
        } else if (Array.isArray(c)) c.forEach(walk);
      };
      walk(g.coordinates);
    }
  }
  if (hasAny) state.map.fitBounds(bounds, { padding: 48, duration: 500 });
}

async function openFolder() {
  if (window.pywebview?.api?.pick_folder) {
    const picked = await window.pywebview.api.pick_folder();
    if (picked) {
      $("folderInput").value = picked;
      await loadWorkspace(picked);
    }
    return;
  }
  const typed = $("folderInput").value.trim();
  if (typed) await loadWorkspace(typed);
  else $("folderInput").focus();
}

async function loadWorkspace(folder) {
  setStatus("正在静默扫描工作区（含 .gdb 展开）...");
  try {
    const data = await api("/api/workspace/scan", { method: "POST", body: JSON.stringify({ folder }) });
    state.workspace = data;
    state.checkedPaths.clear();
    state.activeOrder = [];
    state.hiddenPaths.clear();
    $("folderInput").value = data.root;
    $("workspaceBadge").textContent = data.root;
    $("sbCrs").textContent = data.crs_list.length ? `CRS: ${data.crs_list[0]}` : "CRS: —";

    data.items
      .filter((i) => i.kind === "vector" && !isInternalTableName(i.name) && !/(格网|grid|fishnet)/i.test(i.name))
      .slice(0, 3)
      .forEach((v) => addActiveLayer(v.path, true));
    renderActiveLayers();
    renderLayerTree();
    renderLayerStyleEditor();
    if (state.currentQgisSchema) renderQgisParamForm(state.currentQgisSchema);
    await syncMapLayers();
    setStatus(`已加载 ${data.count} 项空间数据`);
  } catch (err) {
    setStatus(`扫描失败: ${err.message}`);
  }
}

function renderActiveLayers() {
  const box = $("activeLayersList");
  const countEl = $("activeLayerCount");
  if (!box) return;
  if (countEl) countEl.textContent = String(state.activeOrder.length);
  if (!state.activeOrder.length) {
    box.innerHTML = `<div class="empty-tip" style="padding:10px 6px;">从下方目录点击「+」加入实际分析与出图图层。</div>`;
    return;
  }

  // 列表顶部展示最上层绘制的图层（即 activeOrder 逆序）
  const displayList = [...state.activeOrder].reverse();
  box.innerHTML = displayList
    .map((p, dispIdx) => {
      const orderIdx = state.activeOrder.length - 1 - dispIdx;
      const meta = getLayerMeta(p);
      const isRaster = /\.(tif|tiff|img)$/i.test(p) || meta?.kind === "raster";
      const isProduced = Boolean(meta?.is_produced) || /[\\/]qgis_runs[\\/]/i.test(p);
      const st = getSmartLayerStyle(p, meta?.geom_type || "", orderIdx);
      const visible = !state.hiddenPaths.has(p);
      const shortName = st.label || meta?.name || p.split(/[\\/]/).pop();
      const kindBadge = isRaster ? `<span class="tree-tag kind-badge-ras">栅格</span>` : `<span class="tree-tag kind-badge-vec">矢量</span>`;
      const outBadge = isProduced ? `<span class="tree-tag">产出</span>` : "";
      return `
        <div class="active-card ${visible ? "" : "is-hidden"}" data-path="${escapeHtml(p)}">
          <div class="active-row-top">
            <input type="checkbox" class="act-vis" data-path="${escapeHtml(p)}" ${visible ? "checked" : ""} title="显示/隐藏" />
            ${isRaster ? "" : `<input type="color" class="active-swatch act-color" data-path="${escapeHtml(p)}" value="${escapeHtml(st.color)}" title="调整图层颜色" />`}
            <span class="tree-name act-name" data-path="${escapeHtml(p)}" data-raster="${isRaster ? "1" : "0"}" title="${escapeHtml(p)}">${escapeHtml(shortName)}</span>
            ${outBadge}${kindBadge}
            <button class="mini-icon-btn act-up" data-path="${escapeHtml(p)}" title="上移一层">↑</button>
            <button class="mini-icon-btn act-down" data-path="${escapeHtml(p)}" title="下移一层">↓</button>
            <button class="mini-icon-btn act-rm" data-path="${escapeHtml(p)}" title="移出工作图层">×</button>
          </div>
          <div class="active-row-ctrl">
            <span>透明</span>
            <input type="range" class="active-alpha act-alpha" data-path="${escapeHtml(p)}" min="0.04" max="1" step="0.02" value="${st.alpha}" />
            <span class="mono-dim">${Math.round(st.alpha * 100)}%</span>
            ${
              isRaster
                ? `<select class="act-cmap" data-path="${escapeHtml(p)}" style="width:74px;padding:1px 4px;font-size:10px;">
                    <option value="terrain" ${st.cmap === "terrain" ? "selected" : ""}>地形</option>
                    <option value="YlOrRd" ${st.cmap === "YlOrRd" ? "selected" : ""}>暖红</option>
                    <option value="RdYlGn" ${st.cmap === "RdYlGn" ? "selected" : ""}>生态绿</option>
                    <option value="viridis" ${st.cmap === "viridis" ? "selected" : ""}>翠紫</option>
                    <option value="tab10" ${st.cmap === "tab10" ? "selected" : ""}>分类</option>
                  </select>`
                : ""
            }
          </div>
        </div>`;
    })
    .join("");

  box.querySelectorAll(".act-vis").forEach((el) => {
    el.addEventListener("change", () => {
      const p = el.getAttribute("data-path");
      if (el.checked) state.hiddenPaths.delete(p);
      else state.hiddenPaths.add(p);
      renderActiveLayers();
      syncMapLayers();
    });
  });
  box.querySelectorAll(".act-color").forEach((el) => {
    el.addEventListener("change", () => {
      const p = el.getAttribute("data-path");
      const cur = state.layerStyles.get(p) || {};
      cur.color = el.value;
      state.layerStyles.set(p, cur);
      renderLayerStyleEditor();
      syncMapLayers();
    });
  });
  box.querySelectorAll(".act-alpha").forEach((el) => {
    el.addEventListener("change", () => {
      const p = el.getAttribute("data-path");
      const cur = state.layerStyles.get(p) || {};
      cur.alpha = Number(el.value);
      state.layerStyles.set(p, cur);
      renderActiveLayers();
      syncMapLayers();
    });
  });
  box.querySelectorAll(".act-cmap").forEach((el) => {
    el.addEventListener("change", () => {
      const p = el.getAttribute("data-path");
      const cur = state.layerStyles.get(p) || {};
      cur.cmap = el.value;
      state.layerStyles.set(p, cur);
      syncMapLayers();
    });
  });
  box.querySelectorAll(".act-up").forEach((el) => {
    el.addEventListener("click", () => moveActiveLayer(el.getAttribute("data-path"), 1));
  });
  box.querySelectorAll(".act-down").forEach((el) => {
    el.addEventListener("click", () => moveActiveLayer(el.getAttribute("data-path"), -1));
  });
  box.querySelectorAll(".act-rm").forEach((el) => {
    el.addEventListener("click", () => {
      removeActiveLayer(el.getAttribute("data-path"));
      renderActiveLayers();
      renderLayerTree();
      renderLayerStyleEditor();
      syncMapLayers();
    });
  });
  box.querySelectorAll(".act-name").forEach((el) => {
    el.addEventListener("click", () => {
      if (el.getAttribute("data-raster") !== "1") openTable(el.getAttribute("data-path"));
    });
  });
}

function renderLayerTree() {
  const box = $("layerTree");
  const filter = ($("layerFilterInput").value || "").trim().toLowerCase();
  const baseItems = (state.workspace?.items || []).filter((i) => !filter || i.name.toLowerCase().includes(filter));
  const outItems = state.producedItems.filter((i) => !filter || i.name.toLowerCase().includes(filter));

  const mainVectors = baseItems.filter((i) => i.kind === "vector" && !isInternalTableName(i.name));
  const mainRasters = baseItems.filter((i) => i.kind === "raster");
  const mainTables = baseItems.filter((i) => i.kind === "table" && !isInternalTableName(i.name));
  const internalItems = baseItems.filter((i) => isInternalTableName(i.name));
  const otherItems = baseItems.filter((i) => !["vector", "table", "raster"].includes(i.kind) && !isInternalTableName(i.name));

  const groups = [
    { key: "produced", label: "分析产出文件", open: true, list: outItems },
    { key: "vector", label: "矢量数据", open: true, list: mainVectors },
    { key: "raster", label: "栅格与 DEM", open: true, list: mainRasters },
    { key: "table", label: "表格与点位", open: Boolean(filter), list: mainTables },
    { key: "internal", label: "系统内部表 (GDB)", open: Boolean(filter), list: internalItems },
    { key: "other", label: "工程与文档", open: false, list: otherItems },
  ].filter((g) => g.list.length > 0);

  if (!groups.length) {
    box.innerHTML = `<div class="empty-tip">未匹配到项目文件。</div>`;
    return;
  }

  box.innerHTML = groups
    .map(
      (g) => `
      <details class="tree-group" ${g.open ? "open" : ""}>
        <summary><span>${g.label}</span><span class="group-count">${g.list.length}</span></summary>
        <div class="group-items">
          ${g.list
            .map((item) => {
              const mappable = item.kind === "vector" || item.kind === "table" || item.kind === "raster";
              const added = state.activeOrder.includes(item.path);
              const kindCls = item.kind === "raster" ? "kind-badge-ras" : item.kind === "vector" ? "kind-badge-vec" : "";
              const kindTxt = item.kind === "raster" ? "栅格" : item.kind === "vector" ? (item.geom_type || "矢量") : item.kind;
              return `
                <div class="tree-row" data-path="${escapeHtml(item.path)}" data-kind="${escapeHtml(item.kind)}">
                  ${mappable ? `<button class="cat-add-btn ${added ? "added" : ""}" data-path="${escapeHtml(item.path)}" title="${added ? "已在工作图层中（点击移出）" : "加入工作与出图图层"}">${added ? "✓" : "+"}</button>` : `<span style="width:20px"></span>`}
                  <span class="tree-name" title="${escapeHtml(item.path)}">${escapeHtml(item.name)}</span>
                  <span class="tree-tag ${kindCls}">${escapeHtml(kindTxt)}</span>
                </div>`;
            })
            .join("")}
        </div>
      </details>`
    )
    .join("");

  box.querySelectorAll(".cat-add-btn").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const p = btn.getAttribute("data-path");
      if (state.activeOrder.includes(p)) removeActiveLayer(p);
      else addActiveLayer(p, true);
      renderActiveLayers();
      renderLayerTree();
      renderLayerStyleEditor();
      syncMapLayers();
    });
  });
  box.querySelectorAll(".tree-row").forEach((row) => {
    row.addEventListener("click", (ev) => {
      if (ev.target.classList.contains("cat-add-btn")) return;
      const p = row.getAttribute("data-path");
      const k = row.getAttribute("data-kind");
      if (k === "vector" || k === "table") openTable(p);
    });
  });
}

function renderLayerStyleEditor() {
  // 样式统一在左侧「当前工作与出图图层」卡片中管理，避免重复入口
  refreshTableLayerOptions();
}

// QGIS 733 动态算法目录与自动参数表单
async function loadQgisAlgorithms(query) {
  try {
    const res = await api(`/api/qgis/algorithms?q=${encodeURIComponent(query)}&limit=30`);
    $("qgisTotalBadge").textContent = `${res.total} 个算法`;
    $("qgisAlgList").innerHTML = res.items
      .map(
        (a) => `
        <div class="prov-card qgis-alg-row" data-id="${escapeHtml(a.id)}" title="${escapeHtml(a.short_description)}">
          <span>${escapeHtml(a.name)}</span>
          <span class="mono-dim">${escapeHtml(a.provider)}</span>
        </div>`
      )
      .join("");
    $("qgisAlgList").querySelectorAll(".qgis-alg-row").forEach((row) => {
      row.addEventListener("click", async () => {
        const aid = row.getAttribute("data-id");
        $("toolboxLog").textContent = `正在读取 ${aid} 参数定义...`;
        try {
          const schema = await api(`/api/qgis/describe/${encodeURIComponent(aid)}`);
          state.currentQgisSchema = schema;
          renderQgisParamForm(schema);
          $("toolboxLog").textContent = `${schema.id}: ${schema.description || "参数表单已就绪"}`;
        } catch (err) {
          $("toolboxLog").textContent = `读取失败: ${err.message}`;
        }
      });
    });
  } catch (err) {
    $("qgisTotalBadge").textContent = "QGIS 不可用";
    $("toolboxLog").textContent = err.message;
  }
}

function renderQgisParamForm(schema) {
  $("qgisParamPanel").hidden = false;
  $("qgisSelectedTitle").textContent = `${schema.name} (${schema.id})`;
  const layers = allAvailableLayers().filter((i) => ["vector", "raster", "table"].includes(i.kind));

  const fieldsHtml = schema.parameters
    .filter((p) => !p.is_destination)
    .slice(0, 8)
    .map((p) => {
      const isLayerType = ["source", "vector", "raster", "layer", "multilayer"].includes(p.type);
      if (isLayerType) {
        const opts = layers.length
          ? layers.map((l) => `<option value="${escapeHtml(l.path)}">${escapeHtml(l.name)}</option>`).join("")
          : `<option value="">请先打开项目文件夹</option>`;
        return `<label class="fld">${escapeHtml(p.description)} (${escapeHtml(p.name)})<select class="qgis-param-input" data-name="${escapeHtml(p.name)}" data-type="${escapeHtml(p.type)}">${p.optional ? '<option value="">(留空可选)</option>' : ""}${opts}</select></label>`;
      }
      if (p.type === "boolean") {
        return `<label class="chk-row"><input type="checkbox" class="qgis-param-input" data-name="${escapeHtml(p.name)}" data-type="boolean" ${p.default ? "checked" : ""} /> ${escapeHtml(p.description)} (${escapeHtml(p.name)})</label>`;
      }
      const defVal = p.default !== null && p.default !== undefined ? String(p.default) : "";
      return `<label class="fld">${escapeHtml(p.description)} (${escapeHtml(p.name)})<input type="text" class="qgis-param-input" data-name="${escapeHtml(p.name)}" data-type="${escapeHtml(p.type)}" value="${escapeHtml(defVal)}" placeholder="${p.optional ? "可选" : "必填"}" /></label>`;
    })
    .join("");
  $("qgisParamFields").innerHTML = fieldsHtml;
}

async function runCurrentQgisAlgorithm() {
  if (!state.currentQgisSchema) return;
  const params = {};
  $("qgisParamFields").querySelectorAll(".qgis-param-input").forEach((el) => {
    const name = el.getAttribute("data-name");
    const type = el.getAttribute("data-type");
    if (type === "boolean") params[name] = el.checked;
    else if (el.value.trim() !== "") params[name] = el.value.trim();
  });

  $("toolboxLog").textContent = `正在静默执行 QGIS 算法 ${state.currentQgisSchema.id}...`;
  setStatus(`运行 ${state.currentQgisSchema.name}...`);
  try {
    const res = await api("/api/qgis/run", {
      method: "POST",
      body: JSON.stringify({ alg_id: state.currentQgisSchema.id, params }),
    });
    (res.outputs || []).forEach((outPath) => registerProducedLayer(outPath));
    await syncMapLayers();
    $("toolboxLog").textContent = `✓ ${res.alg_name} 完成，已自动加入左侧「分析产出图层」:\n${(res.outputs || []).join("\n")}`;
    setStatus(`${res.alg_name} 完成`);
  } catch (err) {
    $("toolboxLog").textContent = `✕ 执行失败: ${err.message}`;
    setStatus("算法执行失败");
  }
}

function refreshTableLayerOptions() {
  const sel = $("tableLayerSelect");
  if (!sel) return;
  const list = allAvailableLayers().filter((i) => i.kind === "vector" || i.kind === "table");
  if (!list.length) {
    sel.innerHTML = `<option value="">暂无可用属性表</option>`;
    return;
  }
  sel.innerHTML = list
    .map((i) => `<option value="${escapeHtml(i.path)}" ${i.path === state.selectedTable ? "selected" : ""}>${escapeHtml(i.name)}</option>`)
    .join("");
}

function toggleTableDrawer(forceOpen = null) {
  const drawer = $("tableDrawer");
  if (!drawer) return;
  const nextOpen = forceOpen === null ? drawer.hidden : Boolean(forceOpen);
  drawer.hidden = !nextOpen;
  $("btnToggleTableDrawer").textContent = nextOpen ? "属性表 ▼" : "属性表 ▲";
  if (state.map) setTimeout(() => state.map.resize(), 50);
  if (nextOpen && !state.tableData.path) {
    refreshTableLayerOptions();
    const first = $("tableLayerSelect").value;
    if (first) openTable(first);
  }
}

function getFilteredSortedTableRows() {
  const td = state.tableData;
  const q = (td.filter || "").trim().toLowerCase();
  let rows = td.rows || [];
  if (q) {
    rows = rows.filter((r) => td.columns.some((c) => String(r[c] ?? "").toLowerCase().includes(q)));
  }
  if (td.sortCol) {
    const col = td.sortCol;
    const asc = td.sortAsc ? 1 : -1;
    rows = [...rows].sort((a, b) => {
      const va = a[col] ?? "";
      const vb = b[col] ?? "";
      const na = Number(va);
      const nb = Number(vb);
      if (!Number.isNaN(na) && !Number.isNaN(nb) && va !== "" && vb !== "") return (na - nb) * asc;
      return String(va).localeCompare(String(vb), "zh-CN") * asc;
    });
  }
  return rows;
}

function updateColumnNumericStats(col, rows) {
  const badge = $("tableStatsBadge");
  if (!badge) return;
  const nums = rows.map((r) => Number(r[col])).filter((v) => Number.isFinite(v));
  if (nums.length < 2) {
    badge.hidden = true;
    return;
  }
  const mn = Math.min(...nums);
  const mx = Math.max(...nums);
  const avg = nums.reduce((a, b) => a + b, 0) / nums.length;
  badge.textContent = `${col}: 最小 ${mn.toFixed(2)} · 均值 ${avg.toFixed(2)} · 最大 ${mx.toFixed(2)}`;
  badge.hidden = false;
}

function renderAttributeTable() {
  const td = state.tableData;
  const rows = getFilteredSortedTableRows();
  $("tableMeta").textContent = `${td.name} · ${rows.length}/${td.rows.length} 行 · ${td.columns.length} 列`;
  if (!td.columns.length) {
    $("tableScroll").innerHTML = `<div class="empty-tip">该图层无属性字段。</div>`;
    return;
  }
  const th = `<tr>${td.columns
    .map((c) => {
      const arrow = td.sortCol === c ? (td.sortAsc ? " ↑" : " ↓") : "";
      return `<th data-col="${escapeHtml(c)}" title="点击排序并查看数值统计">${escapeHtml(c)}${arrow}</th>`;
    })
    .join("")}</tr>`;
  const tb = rows.map((r) => `<tr>${td.columns.map((c) => `<td>${escapeHtml(r[c])}</td>`).join("")}</tr>`).join("");
  $("tableScroll").innerHTML = `<table class="attr-table"><thead>${th}</thead><tbody>${tb}</tbody></table>`;

  $("tableScroll").querySelectorAll("th").forEach((el) => {
    el.addEventListener("click", () => {
      const col = el.getAttribute("data-col");
      if (td.sortCol === col) td.sortAsc = !td.sortAsc;
      else {
        td.sortCol = col;
        td.sortAsc = true;
      }
      renderAttributeTable();
      updateColumnNumericStats(col, getFilteredSortedTableRows());
    });
  });
}

function exportCurrentTableCsv() {
  const td = state.tableData;
  if (!td.columns.length) return;
  const rows = getFilteredSortedTableRows();
  const esc = (v) => `"${String(v ?? "").replaceAll('"', '""')}"`;
  const lines = [td.columns.map(esc).join(","), ...rows.map((r) => td.columns.map((c) => esc(r[c])).join(","))];
  const blob = new Blob(["\uFEFF" + lines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${(td.name || "meridian_table").replace(/[^\w\u4e00-\u9fa5-]/g, "_")}.csv`;
  a.click();
  URL.revokeObjectURL(a.href);
  setStatus(`已导出 ${rows.length} 行至 CSV`);
}

async function openTable(path) {
  state.selectedTable = path;
  toggleTableDrawer(true);
  refreshTableLayerOptions();
  setStatus("正在读取属性表...");
  try {
    const res = await api("/api/workspace/table", { method: "POST", body: JSON.stringify({ path, limit: 200 }) });
    state.tableData = {
      path,
      name: res.name,
      columns: res.columns || [],
      rows: res.rows || [],
      sortCol: "",
      sortAsc: true,
      filter: $("tableFilterInput").value || "",
    };
    $("tableStatsBadge").hidden = true;
    renderAttributeTable();
    setStatus("属性表就绪");
    reportUiState();
  } catch (err) {
    $("tableScroll").innerHTML = `<div class="empty-tip">${escapeHtml(err.message)}</div>`;
  }
}

async function renderPublicationMap() {
  const layers = state.activeOrder
    .filter((p) => !state.hiddenPaths.has(p))
    .map((p, idx) => {
      const meta = getLayerMeta(p);
      const st = getSmartLayerStyle(p, meta?.geom_type || "", idx);
      return { path: p, label: st.label || "", color: st.color || "", cmap: st.cmap || "", alpha: st.alpha, label_field: st.label_field || "", visible: true };
    });
  if (!layers.length) {
    setStatus("请先在左侧「工作与出图图层」中加入至少一个图层");
    return;
  }
  switchTopTab("publication");
  setStatus("正在生成 600 DPI 科研出版图...");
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
    const img = $("pubMapImg");
    img.src = `${res.preview_url}?t=${Date.now()}`;
    img.hidden = false;
    $("pubEmpty").hidden = true;
    state.lastPubPdf = res.publication_pdf;
    $("btnOpenPubDir").hidden = false;
    $("pubOutputPaths").innerHTML = `PDF: ${escapeHtml(res.publication_pdf)}<br/>ArcPy: ${escapeHtml(res.native_aprx_script)}`;
    setStatus("出版级地图与原生 .aprx 脚本已生成");
  } catch (err) {
    setStatus(`生成失败: ${err.message}`);
  }
}

async function loadConfigUI() {
  try {
    const cfg = await api("/api/config");
    state.config = cfg;

    try {
      const savedEngine = localStorage.getItem("meridian-chat-engine");
      if (savedEngine) {
        state.chatEngine = savedEngine;
      } else {
        // 若本机已就绪实时模型（如已配置 DEEPSEEK_API_KEY），优先默认选中实现窗口内秒回
        const readyProv = cfg.providers.find((p) => p.has_key && p.id !== "ollama");
        state.chatEngine = readyProv ? readyProv.id : "__agent_bridge__";
      }
    } catch (_) {}

    const bridgeOpt = `<option value="__agent_bridge__" ${state.chatEngine === "__agent_bridge__" ? "selected" : ""}>⚡ 外部 IDE Agent 队列 (MCP)</option>`;
    const provOpts = cfg.providers
      .map(
        (p) =>
          `<option value="${escapeHtml(p.id)}" ${state.chatEngine === p.id ? "selected" : ""}>${p.has_key ? "● " : ""}${escapeHtml(p.name)} · ${escapeHtml(p.model || "未设")}</option>`
      )
      .join("");
    $("quickModelSelect").innerHTML = provOpts + bridgeOpt;

    $("presetProviderSelect").innerHTML = cfg.presets
      .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`)
      .join("");

    $("providerList").innerHTML = cfg.providers
      .map(
        (p) => `
        <div class="prov-card ${p.id === cfg.active_provider_id ? "active" : ""}" data-id="${escapeHtml(p.id)}">
          <span><span class="prov-dot ${p.has_key ? "ready" : ""}"></span>${escapeHtml(p.name)}</span>
          <span class="mono-dim">${escapeHtml(p.model || "-")}</span>
        </div>`
      )
      .join("");

    $("providerList").querySelectorAll(".prov-card").forEach((card) => {
      card.addEventListener("click", async () => {
        const pid = card.getAttribute("data-id");
        const found = cfg.providers.find((x) => x.id === pid);
        if (found) await activateProvider(found);
      });
    });

    $("cfgBaseUrl").value = cfg.active_base_url || "";
    $("cfgModel").value = cfg.active_model || "";

    const cat = await api("/api/map/catalog");
    $("mapPreset").innerHTML = cat.presets.map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`).join("");
    $("mapPalette").innerHTML = cat.palettes.map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`).join("");

    if (!state.workspace && cfg.last_workspace) {
      $("folderInput").value = cfg.last_workspace;
      loadWorkspace(cfg.last_workspace);
    }
  } catch (_) {}
}

async function activateProvider(found) {
  $("presetProviderSelect").value = found.id;
  $("cfgBaseUrl").value = found.base_url;
  $("cfgModel").value = found.model;
  await api("/api/providers/upsert", {
    method: "POST",
    body: JSON.stringify({ id: found.id, name: found.name, base_url: found.base_url, model: found.model, activate: true }),
  });
  await loadConfigUI();
}

async function sendChatStream() {
  const text = $("chatInput").value.trim();
  if (!text) return;
  $("chatInput").value = "";

  const uDiv = document.createElement("div");
  uDiv.className = "msg user";
  uDiv.textContent = text;
  $("chatMessages").appendChild(uDiv);
  state.chatHistory.push({ role: "user", content: text });

  const ctxPayload = {
    ...(state.workspace || {}),
    produced_items: state.producedItems,
    checked_layers: getCheckedLayersSnapshot(),
    active_mode: state.activeMode,
    active_tab: state.activeTab,
    selected_table: state.selectedTable,
  };

  // 双引擎分流：外部 Agent 双向桥接模式（免 API Key）
  if ($("quickModelSelect").value === "__agent_bridge__") {
    try {
      const res = await api("/api/agent-bridge/send", {
        method: "POST",
        body: JSON.stringify({ text, context: ctxPayload }),
      });
      const tip = document.createElement("div");
      tip.className = "msg assistant";
      tip.innerHTML = `<div class="mono-dim">⚡ 已投递至外部 IDE Agent 队列 (${escapeHtml(res.message?.id || "")}，含 ${ctxPayload.checked_layers.length} 个图层上下文)。切回 Antigravity 说一句「处理 Meridian 指令」即可执行；如需在窗口内直接秒回，请在下方切至带绿点 ● 的实时模型。</div>`;
      $("chatMessages").appendChild(tip);
      $("chatMessages").scrollTop = $("chatMessages").scrollHeight;
      setStatus("指令已投递至外部 Agent 桥接队列");
    } catch (err) {
      setStatus(`投递失败: ${err.message}`);
    }
    return;
  }

  const aWrap = document.createElement("div");
  aWrap.className = "msg assistant";
  aWrap.innerHTML = `<div class="tools-slot"></div><div class="reason-slot"></div><div class="md-body"></div><div class="perm-slot"></div><div class="metrics-bar" hidden></div>`;
  $("chatMessages").appendChild(aWrap);
  $("chatMessages").scrollTop = $("chatMessages").scrollHeight;

  const toolsSlot = aWrap.querySelector(".tools-slot");
  const reasonSlot = aWrap.querySelector(".reason-slot");
  const mdBody = aWrap.querySelector(".md-body");
  const permSlot = aWrap.querySelector(".perm-slot");
  const metricsBar = aWrap.querySelector(".metrics-bar");

  let accText = "";
  let accReason = "";

  try {
    const resp = await fetch("/api/copilot/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        messages: state.chatHistory,
        workspace_context: {
          ...(state.workspace || {}),
          produced_items: state.producedItems,
          checked_layers: getCheckedLayersSnapshot(),
          active_mode: state.activeMode,
          active_tab: state.activeTab,
          selected_table: state.selectedTable,
        },
        auto_approve: $("chkAutoApprove").checked,
      }),
    });

    const reader = resp.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";

      for (const block of parts) {
        let evName = "message";
        let dataStr = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) evName = line.slice(6).trim();
          else if (line.startsWith("data:")) dataStr += line.slice(5).trim();
        }
        if (!dataStr) continue;
        const data = JSON.parse(dataStr);

        if (evName === "reasoning") {
          accReason += data.content || "";
          reasonSlot.innerHTML = `<details class="reasoning-box"><summary>思考过程 (${accReason.length} 字)</summary><div class="reasoning-content">${escapeHtml(accReason)}</div></details>`;
        } else if (evName === "delta") {
          accText += data.content || "";
          mdBody.innerHTML = renderMarkdown(accText);
        } else if (evName === "permission_request") {
          const card = document.createElement("div");
          card.className = "perm-card";
          card.innerHTML = `
            <div class="perm-title">请求执行许可 · ${escapeHtml(data.tool)}</div>
            <div>${escapeHtml(data.description)}</div>
            <div class="perm-actions">
              <button class="btn-primary-xs" data-dec="allow_once">允许本次</button>
              <button class="btn-outline-xs" data-dec="allow_session">本会话自动允许</button>
              <button class="btn-outline-xs" data-dec="deny">拒绝</button>
            </div>`;
          card.querySelectorAll("button").forEach((btn) => {
            btn.addEventListener("click", async () => {
              const dec = btn.getAttribute("data-dec");
              if (dec === "allow_session") $("chkAutoApprove").checked = true;
              await api("/api/copilot/permission", {
                method: "POST",
                body: JSON.stringify({ request_id: data.request_id, decision: dec }),
              });
              card.innerHTML = `<div class="mono-dim">已处理许可：${dec === "deny" ? "已拒绝" : "已授权执行"}</div>`;
            });
          });
          permSlot.appendChild(card);
        } else if (evName === "ui_action") {
          await handleUiAction(data.action, data.payload || {});
        } else if (evName === "tool_result") {
          const b = document.createElement("span");
          b.className = "tool-badge";
          b.textContent = `${data.denied ? "✕ 拒绝" : data.ok ? "✓" : "!"} ${data.tool}`;
          toolsSlot.appendChild(b);
        } else if (evName === "done") {
          if (accText) state.chatHistory.push({ role: "assistant", content: accText });
          const m = data.metrics || {};
          if (m.model) {
            metricsBar.hidden = false;
            metricsBar.textContent = `${m.model} · 首字 ${m.ttft_ms ?? "-"}ms · ${m.tokens_per_sec ?? "-"} tok/s · ${m.elapsed_s ?? "-"}s`;
          }
        }
        $("chatMessages").scrollTop = $("chatMessages").scrollHeight;
      }
    }
  } catch (err) {
    mdBody.innerHTML = renderMarkdown(`请求失败: \`${err.message}\``);
  }
}

window.addEventListener("error", (e) => {
  state.uiErrors.push(e.message || "UI runtime error");
  reportUiState();
});

document.addEventListener("DOMContentLoaded", () => {
  initMapLibre();
  connectControlBus();

  $("actExplorer").addEventListener("click", () => switchRail("explorer"));
  $("actToolbox").addEventListener("click", () => switchRail("toolbox"));
  $("actCarto").addEventListener("click", () => switchRail("carto"));
  $("actSettings").addEventListener("click", () => switchRail("settings"));

  $("tabInteractive").addEventListener("click", () => switchTopTab("interactive"));
  $("tabPublication").addEventListener("click", () => switchTopTab("publication"));
  $("tabPipeline").addEventListener("click", () => switchTopTab("pipeline"));

  $("btnToggleCopilot").addEventListener("click", toggleCopilot);
  $("externalGisSelect").addEventListener("change", async (e) => {
    const appName = e.target.value;
    e.target.value = "";
    if (!appName) return;
    setStatus(`正在拉起本机 ${appName === "arcgis_pro" ? "ArcGIS Pro" : "QGIS"}...`);
    const first = state.activeOrder[0] || "";
    try {
      await api("/api/system/launch-native", { method: "POST", body: JSON.stringify({ app_name: appName, target_path: appName === "qgis" ? first : "" }) });
      setStatus(`已启动 ${appName === "arcgis_pro" ? "ArcGIS Pro" : "QGIS"}`);
    } catch (err) {
      setStatus(`启动失败: ${err.message}`);
    }
  });

  $("btnToggleTableDrawer").addEventListener("click", () => toggleTableDrawer());
  $("btnCloseTableDrawer").addEventListener("click", () => toggleTableDrawer(false));
  $("tableLayerSelect").addEventListener("change", (e) => {
    if (e.target.value) openTable(e.target.value);
  });
  $("tableFilterInput").addEventListener("input", (e) => {
    state.tableData.filter = e.target.value;
    renderAttributeTable();
  });
  $("btnExportTableCsv").addEventListener("click", exportCurrentTableCsv);

  $("btnBuildAprx").addEventListener("click", async () => {
    const layers = state.activeOrder.filter((p) => !state.hiddenPaths.has(p));
    if (!layers.length) {
      setStatus("请先在左侧「工作与出图图层」中加入至少一个图层");
      return;
    }
    setStatus("正在调用本机 ArcPy 生成原生 .aprx 工程...");
    $("pubOutputPaths").textContent = "正在调用本机 ArcGIS Pro 生成 .aprx，请稍候...";
    try {
      const res = await api("/api/aprx/build", {
        method: "POST",
        body: JSON.stringify({ layer_paths: layers, project_name: "Meridian_Scientific" }),
      });
      if (res.ok) {
        state.lastPubPdf = res.aprx_path;
        $("btnOpenPubDir").hidden = false;
        $("pubOutputPaths").textContent = `✓ 原生 ArcGIS Pro 工程已生成:\n${res.aprx_path}`;
        setStatus("原生 .aprx 工程已生成");
      } else {
        $("pubOutputPaths").textContent = `ℹ ${res.message}`;
        setStatus("未能直接生成 .aprx，已保留脚本方案");
      }
    } catch (err) {
      $("pubOutputPaths").textContent = `✕ 生成失败: ${err.message}`;
    }
  });

  $("btnRefreshPipeline").addEventListener("click", refreshPipelineView);
  $("btnClearPipeline").addEventListener("click", async () => {
    await api("/api/pipeline/clear", { method: "POST" });
    refreshPipelineView();
  });

  $("btnTheme").addEventListener("click", toggleTheme);
  $("btnOpenFolder").addEventListener("click", openFolder);
  $("btnClearActiveLayers").addEventListener("click", () => {
    state.activeOrder = [];
    state.checkedPaths.clear();
    state.hiddenPaths.clear();
    renderActiveLayers();
    renderLayerTree();
    renderLayerStyleEditor();
    syncMapLayers();
    setStatus("已清空当前工作图层");
  });
  $("folderInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.value.trim()) loadWorkspace(e.target.value.trim());
  });
  $("layerFilterInput").addEventListener("input", renderLayerTree);

  $("qgisSearchInput").addEventListener("input", (e) => loadQgisAlgorithms(e.target.value));
  $("btnRunQgisAlg").addEventListener("click", runCurrentQgisAlgorithm);

  $("btnToggleBasemap").addEventListener("click", toggleBasemap);
  $("basemapSelect").addEventListener("change", (e) => applyBasemap(e.target.value));
  window.addEventListener("pywebviewready", () => syncTitlebarTheme(getCurrentTheme()));
  $("btnFitBounds").addEventListener("click", fitMapToLoadedLayers);
  $("btnGoPub").addEventListener("click", renderPublicationMap);
  $("btnRenderPub").addEventListener("click", renderPublicationMap);
  $("btnOpenPubDir").addEventListener("click", () => {
    if (state.lastPubPdf) api("/api/system/open-folder", { method: "POST", body: JSON.stringify({ path: state.lastPubPdf }) });
  });

  $("quickModelSelect").addEventListener("change", async (e) => {
    const val = e.target.value;
    state.chatEngine = val;
    try {
      localStorage.setItem("meridian-chat-engine", val);
    } catch (_) {}
    if (val === "__agent_bridge__") {
      setStatus("已切换至外部 Agent 双向桥接模式（免 API Key）");
      return;
    }
    const found = state.config?.providers?.find((x) => x.id === val);
    if (found) await activateProvider(found);
  });
  $("btnOpenApiCenter").addEventListener("click", () => switchRail("settings"));

  $("presetProviderSelect").addEventListener("change", (e) => {
    const p = state.config?.presets?.find((x) => x.id === e.target.value);
    if (!p) return;
    $("cfgBaseUrl").value = p.base_url || "";
    $("cfgModel").value = p.models?.[0] || "";
  });
  $("btnSaveProvider").addEventListener("click", async () => {
    const pid = $("presetProviderSelect").value || "custom";
    const preset = state.config?.presets?.find((x) => x.id === pid);
    await api("/api/providers/upsert", {
      method: "POST",
      body: JSON.stringify({
        id: pid,
        name: preset?.name || pid,
        base_url: $("cfgBaseUrl").value.trim(),
        model: $("cfgModel").value.trim(),
        api_key: $("cfgApiKey").value.trim(),
        activate: true,
      }),
    });
    $("cfgApiKey").value = "";
    $("cfgStatus").textContent = "✓ 服务商配置已保存并激活。";
    loadConfigUI();
  });
  $("btnTestProvider").addEventListener("click", async () => {
    $("cfgStatus").textContent = "正在测试连通性...";
    const res = await api("/api/providers/test", {
      method: "POST",
      body: JSON.stringify({
        base_url: $("cfgBaseUrl").value.trim(),
        api_key: $("cfgApiKey").value.trim(),
        provider_id: $("presetProviderSelect").value,
      }),
    });
    $("cfgStatus").textContent = (res.ok ? "✓ " : "✕ ") + res.message;
  });
  $("btnImportEnv").addEventListener("click", async () => {
    const res = await api("/api/providers/import-env", { method: "POST" });
    $("cfgStatus").textContent = res.imported.length ? `✓ 已从环境变量导入: ${res.imported.join("、")}` : "未在系统环境变量中发现常见 API Key。";
    loadConfigUI();
  });
  $("btnImportText").addEventListener("click", async () => {
    try {
      const res = await api("/api/providers/import-text", { method: "POST", body: JSON.stringify({ raw_text: $("importApiText").value }) });
      $("importApiText").value = "";
      $("cfgStatus").textContent = `✓ 已批量导入: ${res.imported.join("、")}`;
      loadConfigUI();
    } catch (err) {
      $("cfgStatus").textContent = `✕ 导入失败: ${err.message}`;
    }
  });

  $("btnSendChat").addEventListener("click", sendChatStream);
  $("btnClearChat").addEventListener("click", () => {
    state.chatHistory = [];
    $("chatMessages").innerHTML = "";
  });
  $("chatInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendChatStream();
    }
  });

  api("/api/toolchain?fast=true").then((d) => {
    $("sbArcpy").classList.toggle("ok", Boolean(d.engines.arcgis_pro.available));
    $("sbQgis").classList.toggle("ok", Boolean(d.engines.qgis.available));
    $("sbGdal").classList.toggle("ok", Boolean(d.engines.gdal.available));
  });
  loadConfigUI();
});
