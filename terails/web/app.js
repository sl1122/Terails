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
  rasterOverlayCache: new Map(), // `${path}::${cmap}` -> { image_url, coordinates }
  mapLayerMeta: new Map(), // path -> { srcId, layerIds, kind, cmap }
  mapCatalogLoaded: false,
  explorerSubTab: "active",
  expandedLayerPath: "",
  openTreeGroups: new Set(["produced", "vector", "raster"]),
  map: null,
  config: null,
  chatHistory: [],
  activeTab: "interactive",
  activeMode: "assist",
  selectedTable: "",
  lastOutput: "",
  uiErrors: [],
  collab: { agents: [], leases: [], write_intents: [], artifacts: [], tasks: [], messages: [], decisions: [], stats: {}, loaded: false },
  collabShowOffline: false,
  collabExpanded: new Set(),
  collabAuthorize: null,
  /* null=跟随内容自动折叠；true/false=用户在标题栏手动展开/收起，之后不再自动改 */
  dispatchAuthOpen: null,
  dispatchFindingOpen: null,
  copilotTab: "chat",
  ws: null,
  wsRetryMs: 1000,
  basemapEnabled: true,
  lastOnlineBasemap: "esri_dark_gray",
  chatEngine: "__agent_bridge__",
  currentPlanMeta: {},
  planSteps: [],
  opsTrace: [],
  opsDrawerOpen: false,
  bottomDockOpen: false,
  bottomDockTab: "ops",
  selectedPlanStepIdx: -1,
  tableData: { path: "", name: "", columns: [], rows: [], sortCol: "", sortAsc: true, filter: "" },
  currentQgisSchema: null,
  lastPubPdf: "",
  pubGallery: [],
  activePubIdx: -1,
  pendingDecisionId: "",
  lastCompiledPrompt: "",
  selectedDecisionRecord: null,
  decisionsDir: "",
  decisionHistory: [],
  panelPaths: [],
  savedPlans: [],
  plansDir: "",
  activePlanId: "",
  lightboxZoom: 1,
  cartoCoords: {
    legend: null,
    north: null,
    scale: null,
  },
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

/* 滚动粘底（stick-to-bottom）
   旧实现是「渲染完无条件 scrollTop = scrollHeight」，于是用户读历史时会被 6s 轮询
   或流式输出反复拽回底部。这里改成状态机：只有停在底部附近才自动跟随。
   判定参考 Element ScrollPanel / Mattermost AtBottomGate：阈 48px，程序滚到底会
   被判为 pinned，不构成死锁。 */
const SCROLL_PIN_PX = 48;
const _scrollPinned = new WeakMap();

function _nearBottom(el) {
  if (el.scrollHeight <= el.clientHeight + 1) return true; // 内容未溢出，视为贴底
  return el.scrollHeight - el.scrollTop - el.clientHeight <= SCROLL_PIN_PX;
}

function bindScrollPin(el) {
  if (!el) return true;
  if (_scrollPinned.has(el)) return _scrollPinned.get(el);
  _scrollPinned.set(el, _nearBottom(el));
  el.addEventListener("scroll", () => _scrollPinned.set(el, _nearBottom(el)), { passive: true });
  return _scrollPinned.get(el);
}

function isScrollPinned(el) {
  return bindScrollPin(el);
}

function autoScrollBottom(el) {
  if (!el) return;
  if (!bindScrollPin(el)) return; // 用户正在阅读历史，不打扰
  el.scrollTop = el.scrollHeight;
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
    defAlpha = 0.84;
    if (/(水环境|水容量|water_cap)/i.test(low)) defCmap = "water_cap_lv";
    else if (/(大气|环境容量|_lv_|双评价|分级)/i.test(low)) defCmap = "dual_eval_lv";
    else if (/(dem|高程|elev)/i.test(low)) defCmap = "terrain";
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
  if (!reorderMapLayersFast()) syncMapLayers({ fitBounds: false });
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
  renderPanelAssignSelectors();
  if (state.currentQgisSchema) renderQgisParamForm(state.currentQgisSchema);
  scheduleSaveSession();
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

function showAgentTelemetry(text, ttlMs = 6500) {
  const line = $("agentHairline");
  const readout = $("agentReadout");
  const txt = $("agentReadoutText");
  if (!text) return;
  if (line) line.classList.add("is-active");
  if (readout && txt) {
    txt.textContent = `AGENT · ${text}`;
    readout.hidden = false;
  }
  clearTimeout(showAgentTelemetry._timer);
  showAgentTelemetry._timer = setTimeout(() => {
    if (line) line.classList.remove("is-active");
    if (readout) readout.hidden = true;
  }, ttlMs);
}

function spotlightElement(elOrId, durationMs = 2400) {
  const el = typeof elOrId === "string" ? $(elOrId) : elOrId;
  if (!el) return;
  el.classList.remove("agent-spotlight");
  void el.offsetWidth;
  el.classList.add("agent-spotlight");
  try {
    el.scrollIntoView({ behavior: "smooth", block: "nearest" });
  } catch (_) {}
  setTimeout(() => el.classList.remove("agent-spotlight"), durationMs);
}

function setPubRendering(on) {
  const stage = document.querySelector("#viewPublication .pub-stage");
  if (stage) stage.classList.toggle("is-rendering", Boolean(on));
}

function showLiveBanner(text, ttlMs = 5500) {
  showAgentTelemetry(text, ttlMs);
  const b = $("liveBanner");
  if (b) b.hidden = true;
}

function setBottomDockState(open, tab = null) {
  const dock = $("bottomDock");
  if (!dock) return;
  const validTabs = ["ops", "table"];
  if (validTabs.includes(tab)) state.bottomDockTab = tab;
  state.bottomDockOpen = Boolean(open);
  const active = state.bottomDockTab;
  state.opsDrawerOpen = state.bottomDockOpen && active === "ops";
  dock.hidden = !state.bottomDockOpen;

  const panes = { ops: "opsDrawer", table: "tableDrawer" };
  const buttons = { ops: "dockTabOps", table: "dockTabTable" };
  Object.entries(panes).forEach(([key, id]) => {
    if ($(id)) $(id).hidden = key !== active;
  });
  Object.entries(buttons).forEach(([key, id]) => {
    if ($(id)) $(id).classList.toggle("active", key === active);
  });

  if ($("dockOpsActions")) $("dockOpsActions").hidden = active !== "ops";
  if ($("dockTableActions")) $("dockTableActions").hidden = active !== "table";

  if ($("btnToggleOpsDrawer")) {
    $("btnToggleOpsDrawer").textContent = state.bottomDockOpen && active === "ops" ? "实况 ▼" : "实况 ▲";
  }
  if ($("btnToggleTableDrawer")) {
    $("btnToggleTableDrawer").textContent = state.bottomDockOpen && active === "table" ? "属性表 ▼" : "属性表 ▲";
  }

  if (state.bottomDockOpen) {
    if (active === "ops") {
      renderOpsDrawer();
    } else if (active === "table" && !state.tableData.path) {
      refreshTableLayerOptions();
      const first = $("tableLayerSelect")?.value;
      if (first) openTable(first);
    }
  }
  if (state.map) setTimeout(() => state.map.resize(), 60);
}

function toggleOpsDrawer(force = null) {
  if (typeof force === "boolean") {
    setBottomDockState(force, "ops");
    return;
  }
  if (state.bottomDockOpen && state.bottomDockTab === "ops") {
    setBottomDockState(false);
  } else {
    setBottomDockState(true, "ops");
  }
}

function initBottomDockResizer() {
  const dock = $("bottomDock");
  const handle = $("bottomDockResizer");
  if (!dock || !handle) return;
  try {
    const savedH = Number(localStorage.getItem("terails-dock-h") || 0);
    if (savedH >= 150 && savedH <= 560) dock.style.height = `${savedH}px`;
  } catch (_) {}

  let startY = 0;
  let startH = 248;
  const onMove = (e) => {
    const dy = startY - e.clientY;
    const nextH = Math.max(150, Math.min(Math.round(window.innerHeight * 0.58), startH + dy));
    dock.style.height = `${nextH}px`;
  };
  const onUp = () => {
    handle.classList.remove("dragging");
    window.removeEventListener("mousemove", onMove);
    window.removeEventListener("mouseup", onUp);
    try {
      localStorage.setItem("terails-dock-h", String(parseInt(dock.style.height, 10) || 248));
    } catch (_) {}
    if (state.map) state.map.resize();
  };
  handle.addEventListener("mousedown", (e) => {
    e.preventDefault();
    startY = e.clientY;
    startH = dock.getBoundingClientRect().height;
    handle.classList.add("dragging");
    window.addEventListener("mousemove", onMove);
    window.addEventListener("mouseup", onUp);
  });
  handle.addEventListener("dblclick", () => {
    dock.style.height = "248px";
    try {
      localStorage.removeItem("terails-dock-h");
    } catch (_) {}
    if (state.map) state.map.resize();
  });
}

function updateGlobalPlanAnchor() {
  const steps = state.planSteps || [];
  const readout = $("agentReadout");
  const txt = $("agentReadoutText");
  const line = $("agentHairline");
  const progBadge = $("opsDrawerProgress");

  const doneCnt = steps.filter((s) => s.status === "completed" || s.status === "done").length;
  const runIdx = steps.findIndex((s) => s.status === "running");
  const runningStep = runIdx >= 0 ? steps[runIdx] : null;
  const latestOp = state.opsTrace.length ? state.opsTrace[state.opsTrace.length - 1] : null;

  if (progBadge) {
    if (steps.length) {
      progBadge.textContent = `${doneCnt}/${steps.length} · ${Math.round((doneCnt / steps.length) * 100)}%`;
    } else if (latestOp) {
      progBadge.textContent = `${state.opsTrace.length} 条记录`;
    } else {
      progBadge.textContent = "空闲";
    }
  }

  const tabBadge = $("tabPipelineBadge");
  if (tabBadge) {
    if (steps.length) {
      tabBadge.textContent = `${doneCnt}/${steps.length}`;
      tabBadge.hidden = false;
      tabBadge.classList.toggle("is-running", Boolean(runningStep));
    } else {
      tabBadge.hidden = true;
      tabBadge.classList.remove("is-running");
    }
  }

  if (runningStep) {
    const activeTool = (runningStep.tools || []).slice().reverse().find((t) => t.status === "running") || (runningStep.tools || []).slice(-1)[0];
    const toolTxt = activeTool ? `${activeTool.engine || runningStep.engine} · ${activeTool.name}` : (runningStep.title || "执行中");
    const elapsed = runningStep.started_at
      ? Math.max(0, Math.floor((Date.now() - new Date(runningStep.started_at).getTime()) / 1000))
      : Number(runningStep.elapsed_s || 0);
    const mm = String(Math.floor(elapsed / 60)).padStart(2, "0");
    const ss = String(elapsed % 60).padStart(2, "0");
    if (line) line.classList.add("is-active");
    if (readout && txt) {
      txt.textContent = `步骤 ${runIdx + 1}/${steps.length} · ${toolTxt} · ${mm}:${ss} ▴`;
      readout.hidden = false;
    }
    return;
  }

  if (latestOp && latestOp.status === "running") {
    if (line) line.classList.add("is-active");
    if (readout && txt) {
      txt.textContent = `${latestOp.engine || "Agent"} · ${latestOp.title || latestOp.tool_name} ⟳ ▴`;
      readout.hidden = false;
    }
  } else if (steps.length > 0 && doneCnt === steps.length) {
    if (line) line.classList.remove("is-active");
    if (readout && txt) {
      txt.textContent = `规划已完成 (${doneCnt}/${steps.length}) · 点击查看实况 ▴`;
      readout.hidden = false;
    }
  }
}

function renderOpsDrawer() {
  const miniBox = $("opsMiniPlan");
  const traceBox = $("opsTraceList");
  if (!miniBox || !traceBox) return;

  const steps = state.planSteps || [];
  if (!steps.length) {
    miniBox.innerHTML = `<div class="empty-tip" style="padding:12px;">暂无大局规划。</div>`;
  } else {
    miniBox.innerHTML = steps
      .map((s, idx) => {
        const stKey = s.status === "done" ? "completed" : s.status || "pending";
        return `
        <div class="ops-mini-step st-${escapeHtml(stKey)}" data-idx="${idx}" title="${escapeHtml(s.title)}">
          <span class="ops-mini-dot"></span>
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${idx + 1}. ${escapeHtml(s.title)}</span>
        </div>`;
      })
      .join("");
    miniBox.querySelectorAll(".ops-mini-step").forEach((el) => {
      el.addEventListener("click", () => {
        switchTopTab("pipeline");
      });
    });
  }

  const ops = (state.opsTrace || []).slice().reverse();
  if (!ops.length) {
    traceBox.innerHTML = `<div class="empty-tip" style="padding:12px;">等待 Agent 调用工具或运行代码...</div>`;
    return;
  }
  const stTag = { running: "运行中 ⟳", done: "完成 ✓", failed: "失败 ✕" };
  traceBox.innerHTML = ops
    .map((op) => {
      const st = op.status || "running";
      const dur = op.elapsed_ms != null ? `${(Number(op.elapsed_ms) / 1000).toFixed(2)}s` : "";
      const hasBody = Boolean(op.code || (op.logs && op.logs.length) || op.output);
      const bodyHtml = hasBody
        ? `
        <details class="step-live-code" ${st === "running" ? "open" : ""}>
          <summary>${op.code ? `实时代码 (${escapeHtml(op.code_lang || "python")})` : "执行输出 / 产物"}${op.args_summary ? ` · ${escapeHtml(op.args_summary)}` : ""}</summary>
          ${op.code ? `<pre>${escapeHtml(op.code)}${st === "running" ? `<span class="code-cursor"></span>` : ""}</pre>` : ""}
          ${(op.logs && op.logs.length) ? `<div class="step-live-logs">${op.logs.map((l) => escapeHtml(l)).join("<br/>")}</div>` : ""}
          ${op.output ? `<div class="step-live-logs" style="color:#6ee7b7;">→ ${escapeHtml(op.output)}</div>` : ""}
        </details>`
        : op.args_summary
        ? `<div class="mono-dim" style="font-size:10.5px;margin-top:3px;">${escapeHtml(op.args_summary)}</div>`
        : "";
      return `
      <div class="ops-card st-${escapeHtml(st)}">
        <div class="ops-card-head">
          <div class="row-gap" style="min-width:0;">
            <span class="tool-chip ${escapeHtml(st)}">${escapeHtml(op.engine || "Agent")}${op.tool_name ? ` · ${escapeHtml(op.tool_name)}` : ""}</span>
            <strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${escapeHtml(op.title || op.tool_name || op.kind)}</strong>
          </div>
          <span class="mono-dim" style="flex-shrink:0;">${escapeHtml(stTag[st] || st)}${dur ? ` · ${dur}` : ""}</span>
        </div>
        ${bodyHtml}
      </div>`;
    })
    .join("");
}

async function syncOpsTraceFromServer() {
  try {
    const res = await api("/api/control/ops?limit=40");
    if (res && Array.isArray(res.ops)) {
      state.opsTrace = res.ops;
      updateGlobalPlanAnchor();
      if (state.opsDrawerOpen) renderOpsDrawer();
    }
  } catch (_) {}
}

function handleOpsEvent(op) {
  if (!op || !op.id) return;
  const idx = state.opsTrace.findIndex((x) => x.id === op.id);
  if (idx >= 0) state.opsTrace[idx] = op;
  else state.opsTrace.push(op);
  if (state.opsTrace.length > 60) state.opsTrace.shift();
  updateGlobalPlanAnchor();
  if (state.opsDrawerOpen) renderOpsDrawer();
  if (op.status === "running") {
    showAgentTelemetry(`${op.engine || "Agent"} · ${op.title || op.tool_name}`, 8000);
  }
}

let _planTickTimer = null;
function ensurePlanTicker() {
  const hasRunning = (state.planSteps || []).some((s) => s.status === "running");
  if (hasRunning && !_planTickTimer) {
    _planTickTimer = setInterval(() => {
      updateGlobalPlanAnchor();
    }, 1000);
  } else if (!hasRunning && _planTickTimer) {
    clearInterval(_planTickTimer);
    _planTickTimer = null;
  }
}

function formatRichStepContext(step, planMeta = null) {
  const m = planMeta || state.currentPlanMeta || {};
  return [
    `[Terails GIS Plan Intervention · #${step.id || "step"}]`,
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
  } else if (action === "show_publication" && (p.preview_url || p.png_path || p.preview_png || p.png)) {
    if (p.title) $("mapTitle").value = p.title;
    switchTopTab("publication");
    const pngPath = p.png_path || p.preview_png || p.png || "";
    let rawUrl = String(p.preview_url || "").trim();
    if ((!rawUrl || rawUrl.startsWith("/api/files/raw")) && pngPath) {
      rawUrl = `/api/map/preview-file?path=${encodeURIComponent(pngPath)}`;
    }
    const sep = rawUrl.includes("?") ? "&" : "?";
    pushPubGalleryItem({
      title: p.title || $("mapTitle").value || "科研专题图",
      layoutMode: p.layout_mode || "1x1",
      previewUrl: `${rawUrl}${sep}t=${Date.now()}`,
      pngPath,
      pdf: p.pdf || "",
    });
    showLiveBanner("✓ 600 DPI 科研成图已加入图幅队列");
  } else if (action === "request_decision") {
    state.pendingDecisionId = p.decision_id || "";
    switchTopTab("publication");
    togglePubDrawer(true);
    updateGateBadge(true);
    if ($("decisionSub")) {
      $("decisionSub").textContent = p.summary || "⚡ Agent 正在等待你确认排布、.aprx 选项与备注...";
    }
    const defs = p.defaults || {};
    if (defs.layout_mode && $("pubLayoutMode")) $("pubLayoutMode").value = defs.layout_mode;
    if (typeof defs.generate_aprx === "boolean" && $("chkGenAprx")) $("chkGenAprx").checked = defs.generate_aprx;
    if (defs.notes && $("pubAgentNotes")) $("pubAgentNotes").value = defs.notes;
    renderPanelAssignSelectors();
    if ($("decisionCardHead")) $("decisionCardHead").textContent = "⚡ Agent 正在闸门等待确认";
    if ($("decisionStatus")) {
      $("decisionStatus").textContent = "请核对上方标题、排布、.aprx 选项与备注，点击「✓ 确认并下发给 Agent 执行」即可直接唤醒继续执行。";
    }
    showLiveBanner("⚡ Agent 正在出版布局页等待你的交付确认", 8000);
  } else if (action === "decision_consumed") {
    refreshDecisionState();
    showLiveBanner("✓ Agent 已接收你的决策指令并开始执行");
  } else if (action === "refresh_pipeline") {
    refreshPipelineView();
  } else if (action === "pipeline_step_delta") {
    if (Array.isArray(p.steps)) state.planSteps = p.steps;
    if (p.meta) state.currentPlanMeta = p.meta;
    ensurePlanTicker();
    updateGlobalPlanAnchor();
    if (state.opsDrawerOpen) renderOpsDrawer();
    if (state.activeTab === "pipeline") refreshPipelineView();
  } else if (action === "ops_event") {
    handleOpsEvent(p);
  } else if (action === "ops_cleared") {
    state.opsTrace = [];
    updateGlobalPlanAnchor();
    if (state.opsDrawerOpen) renderOpsDrawer();
  } else if (action === "collab_message") {
    refreshCollabState({ force: true });
  } else if (action === "open_folder" && p.folder) {
    $("folderInput").value = p.folder;
    await loadWorkspace(p.folder);
    showLiveBanner(`已同步工作区：${p.folder}`);
  } else if (action === "switch_tab" && p.tab) {
    switchTopTab(p.tab);
    showAgentTelemetry(`切换视图 → ${p.tab === "publication" ? "出版布局" : p.tab === "pipeline" ? "执行规划" : "交互地图"}`);
  } else if (action === "switch_rail" && p.rail) {
    switchRail(p.rail);
    showAgentTelemetry(`展开面板 → ${p.rail}`);
  } else if (action === "agent_spotlight") {
    if (p.rail) switchRail(p.rail);
    if (p.tab) switchTopTab(p.tab);
    if (p.text) showAgentTelemetry(p.text, p.ttl_ms || 4800);
    if (p.element_id) spotlightElement(p.element_id, p.duration_ms || 1800);
  } else if (action === "update_carto_style" || action === "update_map_style") {
    switchRail("carto");
    switchTopTab("publication");
    await ensureMapCatalogLoaded();
    const fieldMap = [
      ["title", "mapTitle"],
      ["subtitle", "mapSubtitle"],
      ["journal_style", "mapJournalStyle"],
      ["preset_id", "mapPreset"],
      ["palette_id", "mapPalette"],
      ["graticule_mode", "mapGraticuleMode"],
      ["graticule_density", "mapGraticuleDensity"],
      ["north_style", "mapNorthStyle"],
      ["scale_style", "mapScaleStyle"],
    ];
    const touchedIds = [];
    for (const [key, domId] of fieldMap) {
      if (p[key] !== undefined && p[key] !== null && $(domId)) {
        $(domId).value = String(p[key]);
        touchedIds.push(domId);
      }
    }
    const chkMap = [
      ["show_graticule", "optGraticule"],
      ["show_north_arrow", "optNorth"],
      ["show_scalebar", "optScale"],
      ["show_legend", "optLegend"],
    ];
    for (const [key, domId] of chkMap) {
      if (typeof p[key] === "boolean" && $(domId)) {
        $(domId).checked = p[key];
        touchedIds.push(domId);
      }
    }
    if (Array.isArray(p.legend_xy) && p.legend_xy.length >= 2) state.cartoCoords.legend = [Number(p.legend_xy[0]), Number(p.legend_xy[1])];
    if (Array.isArray(p.north_xy) && p.north_xy.length >= 2) state.cartoCoords.north = [Number(p.north_xy[0]), Number(p.north_xy[1])];
    if (Array.isArray(p.scale_xy) && p.scale_xy.length >= 2) state.cartoCoords.scale = [Number(p.scale_xy[0]), Number(p.scale_xy[1])];

    showAgentTelemetry(p.note || `Agent 正在从容调校科研制图参数（${touchedIds.length} 项）`, 7200);
    for (let i = 0; i < touchedIds.length; i++) {
      spotlightElement(touchedIds[i], 2400);
      await new Promise((r) => setTimeout(r, 420));
    }
    if (p.render !== false) {
      await new Promise((r) => setTimeout(r, 600));
      await renderPublicationMap(false, Boolean(p.fast_preview));
    }
  } else if (action === "set_mode" && p.mode) {
    setCollabMode(p.mode);
  } else if (action === "set_basemap" && p.basemap) {
    $("basemapSelect").value = p.basemap;
    applyBasemap(p.basemap);
  } else if (action === "set_active_layers" && Array.isArray(p.layers)) {
    state.activeOrder = [];
    state.checkedPaths.clear();
    state.hiddenPaths.clear();
    for (const item of p.layers) {
      const fp = typeof item === "string" ? item : item?.path;
      if (!fp) continue;
      const lbl = typeof item === "object" ? (item.label || "") : "";
      registerProducedLayer(fp, lbl);
      if (typeof item === "object") {
        const cur = state.layerStyles.get(fp) || {};
        if (item.label) cur.label = item.label;
        if (item.color) cur.color = item.color;
        if (item.cmap) cur.cmap = item.cmap;
        if (typeof item.alpha === "number") cur.alpha = item.alpha;
        state.layerStyles.set(fp, cur);
      }
    }
    renderActiveLayers();
    renderLayerTree();
    renderLayerStyleEditor();
    renderPanelAssignSelectors();
    if (p.switch_to_map) switchTopTab("interactive");
    await syncMapLayers({ fitBounds: true, forceRebuild: true });
    scheduleSaveSession();
    showAgentTelemetry(p.note || `已精准切换工作图层（${state.activeOrder.length} 层）`);
  } else if (action === "set_layer_style" && p.path) {
    const cur = state.layerStyles.get(p.path) || {};
    if (p.label !== undefined) cur.label = p.label;
    if (p.color !== undefined) cur.color = p.color;
    if (p.label_field !== undefined) cur.label_field = p.label_field;
    state.layerStyles.set(p.path, cur);
    renderLayerStyleEditor();
    await syncMapLayers();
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
    // 结构化渲染优先；reply_format.js 未加载时退回通用 markdown，避免功能遮盖
    const replyHtml = window.TerailsReply && typeof window.TerailsReply.renderReplyHtml === "function"
      ? window.TerailsReply.renderReplyHtml(p.content)
      : renderMarkdown(p.content);
    aWrap.innerHTML = `<div class="tools-slot reply-meta"><span class="tool-badge tool-agent">⚡ ${escapeHtml(p.agent_name || "External Agent")}</span>${toolsHtml}</div>${reasonHtml}<div class="md-body reply-body">${replyHtml}</div>`;
    $("chatMessages").appendChild(aWrap);
    autoScrollBottom($("chatMessages"));
    state.chatHistory.push({ role: "assistant", content: p.content });
    showLiveBanner(`⚡ ${p.agent_name || "External Agent"} 已回复`);
  } else if (action === "toggle_copilot") {
    toggleCopilot();
  }
  reportUiState();
}

let _wsActionChain = Promise.resolve();

function connectControlBus() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  try {
    const ws = new WebSocket(`${proto}://${location.host}/ws/control`);
    state.ws = ws;
    ws.onopen = () => {
      state.wsRetryMs = 1000;
      reportUiState();
      syncOpsTraceFromServer();
      refreshPipelineView();
    };
    ws.onmessage = (ev) => {
      _wsActionChain = _wsActionChain.then(async () => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type !== "action") return;
          await handleUiAction(msg.action, msg.payload || {});
        } catch (err) {
          state.uiErrors.push(String(err));
          reportUiState();
        }
      });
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
    localStorage.setItem("terails-basemap-on", state.basemapEnabled ? "1" : "0");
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
    if (localStorage.getItem("terails-basemap-on") === "0") {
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

/* 材质切换的 240ms 过渡：Maplibre setStyle 是硬切（fadeDuration=0），
   直接换会出现一帧白底。先用 240ms 把同色遮罩推上去，换完再用 240ms 放下来，
   观感上像一层玻璃把旧底图化开，而不是闪一下。 */
const MAT_SWAP_MS = 240;

function applyBasemap(key) {
  if (!state.map) return;
  if (key !== "blank_dark" && key !== "blank_light") {
    state.lastOnlineBasemap = key;
    if (!state.basemapEnabled) {
      state.basemapEnabled = true;
      updateBasemapToggleUI();
    }
  }
  const scrim = $("mapMatScrim");
  const swap = () => {
    state.mapLayerMeta.clear();
    state.map.setStyle(BASEMAPS[key] || BASEMAPS.esri_dark_gray);
    // 双保险重绘图层：解决 MapLibre 切换深浅材质/底图时 style.load 瞬间 isStyleLoaded() 为 false 导致图层丢失
    state.map.once("style.load", () => _doSyncMapLayers({ force: true, forceRebuild: true, fitBounds: false }));
    setTimeout(() => {
      if (state.activeOrder.length > 0 && state.mapLayerMeta.size === 0) {
        _doSyncMapLayers({ force: true, forceRebuild: true, fitBounds: false });
      }
    }, 240);
  };
  if (!scrim) {
    swap();
    return;
  }
  /* 连点时只认最后一次：先清掉上一轮没跑完的定时器，避免遮罩卡在 1 上不落 */
  clearTimeout(applyBasemap._timer);
  scrim.style.opacity = "1";
  document.documentElement.classList.add("theme-blend");
  applyBasemap._timer = setTimeout(() => {
    swap();
    scrim.style.opacity = "0";
    setTimeout(() => document.documentElement.classList.remove("theme-blend"), MAT_SWAP_MS);
  }, MAT_SWAP_MS);
}

function toggleInspector(forceCollapsed = null) {
  const grid = $("shellGrid");
  if (!grid) return;
  const next = forceCollapsed === null ? !grid.classList.contains("inspector-collapsed") : Boolean(forceCollapsed);
  grid.classList.toggle("inspector-collapsed", next);
  // 窄屏（<1280px）展开左侧栏时自动互斥收起右侧 AI 助手，保护中央画布视野
  if (!next && window.innerWidth < 1280 && !$("copilotPane")?.hidden) {
    setCollabMode("manual");
  }
  const inspector = document.querySelector(".inspector");
  if (inspector) {
    inspector.toggleAttribute("inert", next);
    inspector.setAttribute("aria-hidden", next ? "true" : "false");
  }
  if (state.map) setTimeout(() => state.map.resize(), 60);
}

function initColumnResizers() {
  const grid = $("shellGrid");
  const leftHandle = $("inspectorResizer");
  const rightHandle = $("copilotResizer");
  if (!grid) return;

  try {
    const sw = Number(localStorage.getItem("terails-inspector-w") || 0);
    if (sw >= 220 && sw <= 480) grid.style.setProperty("--inspector-w", `${sw}px`);
    const cw = Number(localStorage.getItem("terails-copilot-w") || 0);
    if (cw >= 280 && cw <= 560) grid.style.setProperty("--copilot-w", `${cw}px`);
  } catch (_) {}

  const bindDrag = (handle, cssVar, storageKey, minW, maxW, defaultW, dir) => {
    if (!handle) return;
    let startX = 0;
    let startW = defaultW;
    const onMove = (e) => {
      const dx = (e.clientX - startX) * dir;
      const nextW = Math.max(minW, Math.min(maxW, Math.round(startW + dx)));
      grid.style.setProperty(cssVar, `${nextW}px`);
    };
    const onUp = () => {
      handle.classList.remove("dragging");
      window.removeEventListener("mousemove", onMove);
      window.removeEventListener("mouseup", onUp);
      const cur = parseInt(getComputedStyle(grid).getPropertyValue(cssVar), 10) || defaultW;
      try {
        localStorage.setItem(storageKey, String(cur));
      } catch (_) {}
      if (state.map) state.map.resize();
    };
    handle.addEventListener("mousedown", (e) => {
      e.preventDefault();
      startX = e.clientX;
      startW = parseInt(getComputedStyle(grid).getPropertyValue(cssVar), 10) || defaultW;
      handle.classList.add("dragging");
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    });
    handle.addEventListener("dblclick", () => {
      grid.style.setProperty(cssVar, `${defaultW}px`);
      try {
        localStorage.removeItem(storageKey);
      } catch (_) {}
      if (state.map) state.map.resize();
    });
  };

  bindDrag(leftHandle, "--inspector-w", "terails-inspector-w", 220, 480, 296, 1);
  bindDrag(rightHandle, "--copilot-w", "terails-copilot-w", 280, 560, 370, -1);
}

function togglePubDrawer(forceOpen = null) {
  const ws = $("pubWorkspace");
  const btn = $("btnTogglePubDrawer");
  if (!ws) return;
  const isCollapsed = ws.classList.contains("drawer-collapsed");
  const open = forceOpen === null ? isCollapsed : Boolean(forceOpen);
  ws.classList.toggle("drawer-collapsed", !open);
  if (btn) {
    btn.textContent = open ? "收起 ▸" : "交付 ◂";
    btn.classList.toggle("active", open);
  }
}

function fmtCollabSeconds(sec) {
  const s = Math.max(0, Number(sec) || 0);
  const m = Math.floor(s / 60);
  return `${String(m).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

function collabBaseName(p) {
  return String(p || "").split(/[\\/]/).filter(Boolean).pop() || String(p || "");
}

function collabPresenceText(a) {
  if (a.presence === "online") return "在线";
  if (a.presence === "stale") return "挂起";
  return "离线";
}

function collabPresenceClass(a) {
  if (a.presence === "online") return "online";
  if (a.presence === "stale") return "stale";
  return "offline";
}

function collabPresenceTitle(a) {
  if (a.presence === "stale") return `任务进行中，最后心跳 ${collabAgoText(a.seconds_since_seen)}`;
  if (a.presence === "offline" && a.offline_reason) return a.offline_reason;
  return collabPresenceText(a);
}

function collabAgoText(sec) {
  const s = Number(sec);
  if (!Number.isFinite(s) || s < 0) return "";
  if (s < 60) return `${s} 秒前`;
  if (s < 3600) return `${Math.floor(s / 60)} 分钟前`;
  return `${Math.floor(s / 3600)} 小时前`;
}

function collabMsgTime(iso) {
  try {
    const d = new Date(iso);
    return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
  } catch (_) {
    return "";
  }
}

/* ===== P1：多 Agent 在线与执行状态常驻条 ===== */

/** 该 Agent 正在跑的任务（优先显示 task_id）。 */
function collabRunningTaskOf(agent) {
  const keys = new Set([agent.agent_id, agent.name].filter(Boolean).map(String));
  return (
    (state.collab?.tasks || []).find(
      (t) => t.status === "running" && keys.has(String(t.claimed_by || ""))
    ) || null
  );
}

/**
 * 成员正在执行的任务清单（可能在办多张卡）。
 * 首选服务端聚合的 `active_tasks`（T-01 契约），旧构建没有该字段时回落到按
 * tasks 反查，避免前端在混版本部署下直接空掉。
 */
function collabActiveTasksOf(agent) {
  if (!agent) return [];
  const direct = Array.isArray(agent.active_tasks) ? agent.active_tasks : [];
  const list = direct
    .filter((t) => t && (t.task_id || t.goal))
    .map((t) => ({
      task_id: String(t.task_id || ""),
      goal: String(t.goal || ""),
      scope: Array.isArray(t.scope) ? t.scope : [],
    }));
  if (list.length) return list;
  const legacy = collabRunningTaskOf(agent);
  return legacy
    ? [{ task_id: String(legacy.task_id || ""), goal: String(legacy.goal || ""), scope: legacy.scope || [] }]
    : [];
}

/** 该 Agent 生效的写意图（方案 A：由 running 任务派生；老数据回落到遗留租约）。 */function collabWriteIntentOf(agent) {
  const keys = new Set([agent.agent_id, agent.name].filter(Boolean).map(String));
  const intent = (state.collab?.write_intents || []).find(
    (it) => keys.has(String(it.owner || "")) || keys.has(String(it.owner_id || ""))
  );
  if (intent) return intent;
  return (state.collab?.leases || []).find((l) => keys.has(String(l.owner || ""))) || null;
}

/** 执行态文案：task_id → 正在写的文件 → 空闲 / 离线。 */
function agentChipState(agent) {
  const task = collabRunningTaskOf(agent);
  if (task) return { text: task.task_id || "执行中", task, intent: null };
  const intent = collabWriteIntentOf(agent);
  if (intent) {
    const file = (intent.scope || [])[0] || intent.resource || "写入中";
    return { text: collabBaseName(file), task: null, intent };
  }
  const presence = collabPresenceClass(agent);
  return { text: presence === "offline" ? "离线" : presence === "stale" ? "挂起" : "空闲", task: null, intent: null };
}

function agentChipTitle(agent, info) {
  const lines = [`${agent.name || agent.agent_id}｜${agent.role || "执行 Agent"}`];
  if (info.task) lines.push(`任务 ${info.task.task_id}：${info.task.goal || info.task.title || "进行中"}`);
  else if (info.intent) {
    const files = (info.intent.scope || []).join("、") || info.intent.resource || "";
    lines.push(`正在写 ${files}（剩余 ${fmtCollabSeconds(info.intent.remaining_s)}）`);
  } else if (collabPresenceClass(agent) === "offline") lines.push(`离线：${agent.offline_reason || "心跳超时"}`);
  else lines.push("当前无任务与写入");
  if (agent.seconds_since_seen != null) lines.push(`最近心跳 ${collabAgoText(agent.seconds_since_seen)}`);
  lines.push("点击设为群聊发送目标");
  return lines.join("\n");
}

function renderAgentStatusBar(force = false) {
  const bar = $("agentStatusBar");
  if (!bar) return;
  const agents = state.collab?.agents || [];
  const target = $("collabChatTarget")?.value || "all";
  /* 6s 轮询会反复进来，签名没变就不重建 DOM。
     签名必须带上 offline_reason 与 ws_online：同一个 Agent 从「挂起」变「心跳超时」、
     或长连接断开但 TTL 未到，presence 可能都是 offline，只看 presence 会漏掉原因变化 */
  const sig = [
    target,
    agents
      .map((a) =>
        [
          a.agent_id,
          collabPresenceClass(a),
          a.offline_reason || "",
          a.ws_online ? "ws" : "",
          collabRunningTaskOf(a)?.task_id || "",
          collabWriteIntentOf(a)?.task_id || "",
        ].join(":")
      )
      .join(","),
  ].join("|");
  if (!force && renderAgentStatusBar._sig === sig) return;
  renderAgentStatusBar._sig = sig;

  if (!agents.length) {
    bar.innerHTML = `<span class="agent-status-empty">暂无 Agent 在册</span>`;
    bar.classList.remove("is-scrollable");
    return;
  }

  bar.innerHTML = agents
    .map((a) => {
      const presence = collabPresenceClass(a);
      const info = agentChipState(a);
      const pulse = presence === "online" && Boolean(info.task || info.intent);
      const cls = [
        "agent-chip",
        presence === "offline" ? "is-offline" : "",
        a.agent_id === target ? "active" : "",
      ]
        .filter(Boolean)
        .join(" ");
      return `<button class="${cls}" type="button" data-agent="${escapeHtml(a.agent_id || "")}" data-name="${escapeHtml(a.name || a.agent_id || "")}" title="${escapeHtml(agentChipTitle(a, info))}">
        <span class="presence-dot ${presence}${pulse ? " pulse" : ""}"></span>
        <span class="agent-chip-name">${escapeHtml(a.name || a.agent_id || "Agent")}</span>
        <span class="agent-chip-state">· ${escapeHtml(info.text)}</span>
      </button>`;
    })
    .join("");
  bar.classList.toggle("is-scrollable", bar.scrollWidth > bar.clientWidth + 1);
}

/** 角色语义色：协调=翠绿、审阅=湖蓝、执行=琥珀（对应 CSS role-coord / role-review / role-exec）。 */
function collabRoleKey(role) {
  const text = String(role || "");
  if (/协调|领航|统筹|指挥/.test(text)) return "coord";
  if (/审阅|复核|校核|审查|质检/.test(text)) return "review";
  return "exec";
}

function renderCollabPane() {
  const c = state.collab || {};
  const stats = c.stats || {};
  const tasks = c.tasks || [];
  const inProgress = Number(
    stats.in_progress_agents ??
      new Set(tasks.filter((t) => t.status === "running" && t.claimed_by).map((t) => t.claimed_by)).size
  );
  const pending = Number(stats.tasks_pending ?? tasks.filter((t) => t.status === "pending").length);
  if ($("drawerInProgress")) $("drawerInProgress").textContent = String(inProgress);
  if ($("drawerPending")) $("drawerPending").textContent = String(pending);

  const agentBox = $("collabAgentList");
  if (agentBox) {
    const all = c.agents || [];
    const onlineish = all.filter((a) => a.presence !== "offline");
    /* 在线 + 挂起都为 0 时强制展示离线列表：全员掉线时显示“暂无 Agent”等于把原因藏起来 */
    const forceOffline = all.length > 0 && onlineish.length === 0;
    const agents = state.collabShowOffline || forceOffline ? all : onlineish;
    if ($("btnShowOffline")) {
      $("btnShowOffline").textContent = state.collabShowOffline ? "只看在线" : "全部";
      $("btnShowOffline").hidden = all.length === 0 || forceOffline;
    }
    agentBox.innerHTML = agents.length
      ? agents
          .map((a) => {
            const cls = collabPresenceClass(a);
            const roleKey = collabRoleKey(a.role);
            const activeTasks = collabActiveTasksOf(a);
            const sub = [a.role || "执行 Agent"];
            if (a.task) sub.push(a.task);
            if (a.presence === "offline" && a.offline_reason) sub.push(a.offline_reason);
            else if (a.presence !== "online" && a.seconds_since_seen != null) sub.push(collabAgoText(a.seconds_since_seen));
            const name = a.name || a.agent_id || "Agent";
            const aid = a.agent_id || "";
            const shown = activeTasks.slice(0, 3);
            const badges = shown
              .map(
                (t) =>
                  `<span class="member-task mono" title="${escapeHtml(t.goal || t.task_id)}">${escapeHtml(t.task_id || "T-?")}</span>`
              )
              .join("");
            const more =
              activeTasks.length > shown.length
                ? `<span class="member-task is-more" title="${escapeHtml(
                    activeTasks.map((t) => `${t.task_id} ${t.goal}`).join(" / ")
                  )}">+${activeTasks.length - shown.length}</span>`
                : "";
            /* 任务简述：一眼看清这人在干什么，比只看任务号有用；超长由 CSS 截断 */
            const brief = activeTasks.length
              ? `<div class="member-task-brief" title="${escapeHtml(
                  activeTasks.map((t) => `${t.task_id} ${t.goal}`).join(" / ")
                )}">${escapeHtml(activeTasks[0].goal || "在办中")}</div>`
              : "";
            return `<div class="collab-row member-card role-${roleKey} is-${cls}">
        <span class="member-avatar" title="${escapeHtml(a.role || "执行 Agent")}">${escapeHtml(name.slice(0, 1))}</span>
        <div class="collab-row-main">
          <div class="collab-row-title">
            <span class="member-name">${escapeHtml(name)}</span>
            ${badges}${more}
          </div>
          ${brief}
          <div class="collab-row-sub" title="${escapeHtml(collabPresenceTitle(a))}">${escapeHtml(sub.join(" · "))}</div>
        </div>
        <div class="member-side">
          <span class="collab-status ${cls}">${escapeHtml(collabPresenceText(a))}</span>
          <button class="member-wake act-wake-agent" type="button" data-agent-id="${escapeHtml(aid)}" data-agent-name="${escapeHtml(
            name
          )}" data-task-id="${escapeHtml(activeTasks[0]?.task_id || "")}" title="三级唤醒：WS 下推 → webhook → 收件箱兜底">⚡ 唤醒</button>
        </div>
      </div>`;
          })
          .join("")
      : `<div class="empty-tip">暂无 Agent</div>`;
  }

  const artifactBox = $("collabArtifactList");
  if (artifactBox) {
    const artifacts = c.artifacts || [];
    artifactBox.innerHTML = artifacts.length
      ? artifacts
          .map((a) => {
            const qa = String(a.qa_status || "PENDING").toUpperCase();
            const qaKey = qa === "PASS" ? "pass" : qa === "FAIL" ? "fail" : "pending";
            const hash = a.sha256 ? escapeHtml(String(a.sha256).slice(0, 8)) : "无哈希";
            return `<div class="collab-row artifact-card qa-${qaKey}">
        <div class="collab-row-main">
          <div class="collab-row-title">${escapeHtml(collabBaseName(a.path))} <span class="collab-tag">v${Number(a.version || 0)}</span></div>
          <div class="collab-row-sub mono">${escapeHtml(qa)} · ${hash}</div>
        </div>
      </div>`;
          })
          .join("")
      : `<div class="empty-tip">暂无产物</div>`;
  }
}

/* 群聊卡片阈值：超过这个字数才折叠（3 行 ≈ 88 字），短消息不出现「展开全文」 */
const COLLAB_FOLD_CHARS = 88;
/* 同一发送者 2 分钟内的连续消息归并为一条视觉块，只保留正文卡片 */
const COLLAB_MERGE_MS = 2 * 60 * 1000;

function collabWithinMergeWindow(prevIso, curIso) {
  const prev = Date.parse(prevIso || "");
  const cur = Date.parse(curIso || "");
  return Number.isFinite(prev) && Number.isFinite(cur) && cur >= prev && cur - prev <= COLLAB_MERGE_MS;
}

/** 色条语义：绿=协调与用户、蓝=审阅、黄=系统通知。 */
function collabAccent(m, role) {
  const kind = String(m.kind || "").toLowerCase();
  const roleText = String(role || "");
  if (kind === "notice" || kind === "task") return "system";
  if (["evidence", "proposal", "question", "vote"].includes(kind)) return "review";
  if (/审阅|复核|审查/.test(roleText)) return "review";
  if (m.role === "user" || /协调/.test(roleText)) return "coord";
  return "coord";
}

function collabMessageParts(m) {
  const raw = String(m.content || "");
  const tagMatch = raw.match(/^\[(notice|claim|done|release|task|proposal|question|evidence|vote)\]\s*/i);
  const tag = tagMatch ? tagMatch[1].toLowerCase() : "";
  const text = tagMatch ? raw.slice(tagMatch[0].length) : raw;
  const start = text.indexOf("{");
  const end = text.lastIndexOf("}");
  let before = text;
  let json = "";
  let after = "";
  if (start >= 0 && end > start) {
    const candidate = text.slice(start, end + 1);
    try {
      JSON.parse(candidate);
      before = text.slice(0, start).trim();
      json = candidate;
      after = text.slice(end + 1).trim();
    } catch (_) {}
  }
  return { tag, before, json, after };
}

function renderCollabChat() {
  const messages = state.collab?.messages || [];
  const agents = state.collab?.agents || [];
  const visibleAgents = agents.filter((a) => a.presence !== "offline");

  /* 6s 轮询会反复进入。消息、presence 都没变时不重建 DOM，避免打断滚动与展开状态。 */
  const sig = [
    messages.length,
    messages.length
      ? `${
          messages[messages.length - 1].id || messages[messages.length - 1].created_at || ""
        }:${String(messages[messages.length - 1].user_summary || "").length}:${String(
          messages[messages.length - 1].audit_evidence || ""
        ).length}`
      : "",
    agents.map((a) => `${a.agent_id}:${a.presence || (a.online ? "online" : "offline")}`).join(","),
    [...state.collabExpanded].join(","),
  ].join("|");
  if (renderCollabChat._sig === sig) return;
  renderCollabChat._sig = sig;

  const sel = $("collabChatTarget");
  if (sel) {
    const prev = sel.value || "all";
    sel.innerHTML =
      `<option value="all">全体 Agent</option>` +
      visibleAgents
        .map((a) => `<option value="${escapeHtml(a.agent_id)}">${escapeHtml(a.name || a.agent_id)}</option>`)
        .join("");
    sel.value = [...sel.options].some((o) => o.value === prev) ? prev : "all";
  }

  const box = $("collabChatLog");
  if (box) {
    let prev = null;
    box.innerHTML = messages.length
      ? messages
          .map((m) => {
            const name = m.agent_name || (m.role === "user" ? "我" : "Agent");
            const isMe = m.role === "user" && ["我", "用户", "user"].includes(name);
            const agent = agents.find((a) => a.name === name || a.agent_id === m.sender_id);
            /* T-09：卡片按 agent_id 上材质色（琥珀/冰青/翡翠/薰衣草），用户发言不带色相 */
            const agentId = isMe ? "" : agent?.agent_id || m.sender_id || "";
            const role = agent?.role || (isMe ? "用户" : "");
            const accent = collabAccent(m, role);
            /* 归并判定要在更新 prev 之前完成 */
            const merged = Boolean(prev) && prev.name === name && collabWithinMergeWindow(prev.at, m.created_at);
            prev = { name, at: m.created_at };
            const targetName =
              m.target && m.target !== "all"
                ? agents.find((a) => a.agent_id === m.target)?.name || m.target
                : "";
            const parts = collabMessageParts(m);
            /* 双层人话卡片（T-05）：消息带 user_summary 时，顶部就是三行白话简报（CSS 截断），
               机器可核的东西（commit / pytest / 文件清单）折进 details，默认收起。
               老消息没这两字段，退回原来的正文折叠逻辑。 */
            const brief = String(m.user_summary || "").trim();
            const evidence = String(m.audit_evidence || "").trim();
            const primary = brief || parts.before || parts.after;
            const secondary = brief ? "" : parts.before && parts.after ? parts.after : "";
            const expanded = state.collabExpanded.has(m.id);
            const foldable =
              !brief &&
              Boolean(primary) &&
              (parts.json.length > 0 || primary.length + secondary.length > COLLAB_FOLD_CHARS);
            const clamped = foldable && !expanded;
            /* 折叠态把篇幅写在入口上（spec：展开全文（N 字）），展开态只留「收起」 */
            const foldChars = (primary || "").length + (secondary || "").length;
            const foldLabel = clamped
              ? foldChars > 0
                ? `展开全文（${foldChars} 字）`
                : "展开全文"
              : "收起";
            const jsonBlock = parts.json
              ? `<pre class="collab-json"><code>${escapeHtml(parts.json)}</code><button class="json-copy" type="button">复制</button></pre>`
              : "";
            const evidenceInner = brief
              ? [evidence ? `<pre class="msg-evidence-pre">${escapeHtml(evidence)}</pre>` : "", jsonBlock]
                  .filter(Boolean)
                  .join("")
              : "";
            const extra = clamped
              ? ""
              : [
                  brief
                    ? evidenceInner
                      ? `<details class="msg-evidence"><summary>▸ 审核证据（点击展开）</summary>${evidenceInner}</details>`
                      : ""
                    : jsonBlock,
                  secondary ? `<div class="collab-msg-text">${escapeHtml(secondary)}</div>` : "",
                ].join("");
            return `<div class="collab-msg accent-${accent}${isMe ? " me" : ""}${merged ? " merged" : ""}${clamped ? " clamped" : ""}" data-msg-id="${escapeHtml(m.id || "")}"${agentId ? ` data-agent="${escapeHtml(agentId)}"` : ""}>
        ${merged
          ? ""
          : `<div class="collab-msg-head">
          <span class="collab-avatar small">${escapeHtml(name.slice(0, 1))}</span>
          <span class="collab-msg-name">${escapeHtml(name)}</span>
          ${role ? `<span class="collab-tag">${escapeHtml(role)}</span>` : ""}
          <span class="collab-time">${collabMsgTime(m.created_at)}</span>
        </div>`}
        ${targetName ? `<div class="collab-msg-target">@${escapeHtml(targetName)}</div>` : ""}
        <div class="collab-msg-body">
          <span class="collab-kind-bar"></span>
          ${primary ? `<div class="collab-msg-text${brief ? " msg-brief" : ""}">${escapeHtml(primary)}</div>` : ""}
          ${extra}
        </div>
        ${foldable ? `<button class="msg-expand" type="button">${foldLabel}</button>` : ""}
      </div>`;
          })
          .join("")
      : `<div class="empty-tip">暂无消息</div>`;
    autoScrollBottom(box);
  }
  const badge = $("collabChatBadge");
  if (badge) {
    badge.textContent = String(messages.length);
    badge.hidden = !messages.length;
  }
}

function collabTaskStatusText(status) {
  if (status === "running") return "进行中";
  if (status === "done") return "已完成";
  if (status === "blocked") return "阻塞";
  return "待认领";
}

/** 认领窗口内的剩余时间占比；拿不到窗口（老数据缺 claimed_at）时返回 null，不画进度条。 */
function collabTaskProgress(task) {
  const remaining = Number(task.remaining_s || 0);
  const end = Date.parse(task.claim_expires_at || "");
  const start = Date.parse(task.claimed_at || "");
  if (!Number.isFinite(end) || !Number.isFinite(start) || end <= start) return null;
  const total = (end - start) / 1000;
  if (total <= 0) return null;
  return { pct: Math.max(0, Math.min(100, (remaining / total) * 100)), total };
}

function collabAgentLabel(agentId) {
  const id = String(agentId || "");
  if (!id) return "";
  const agent = (state.collab?.agents || []).find((a) => a.agent_id === id);
  return agent?.name || id;
}

/* 指名执行人的下拉选项跟着在线 Agent 名单走：总线加了人，这里自动多一项 */
function syncPreferredAgentOptions() {
  const sel = $("collabTaskPreferred");
  if (!sel) return;
  const agents = (state.collab?.agents || []).filter((a) => a.agent_id);
  const sig = agents.map((a) => `${a.agent_id}:${a.name || ""}`).join(",");
  if (sel.dataset.sig === sig) return;
  sel.dataset.sig = sig;
  const prev = sel.value || "";
  sel.innerHTML =
    `<option value="">自动最优</option>` +
    agents
      .map((a) => `<option value="${escapeHtml(a.agent_id)}">${escapeHtml(a.name || a.agent_id)}</option>`)
      .join("");
  sel.value = [...sel.options].some((o) => o.value === prev) ? prev : "";
}

function renderCollabTasks() {
  const box = $("collabTaskList");
  if (!box) return;
  syncPreferredAgentOptions();
  const tasks = state.collab?.tasks || [];
  if (!tasks.length) {
    box.innerHTML = `<div class="empty-tip">暂无任务</div>`;
    return;
  }
  const renderCard = (task) => {
    const status = task.status || "pending";
    const holder = task.claimed_by || "";
    const remaining = Number(task.remaining_s || 0);
    const allScopes = (task.scope || []).map((raw) => String(raw || "").trim()).filter(Boolean);
    const shownScopes = allScopes.slice(0, 3);
    const extraCount = allScopes.length - shownScopes.length;
    const pills =
      shownScopes
        .map((text) => `<span class="scope-pill mono" title="${escapeHtml(text)}">${escapeHtml(collabBaseName(text))}</span>`)
        .join("") +
      (extraCount > 0
        ? `<span class="scope-pill mono" title="${escapeHtml(allScopes.join("\n"))}">+${extraCount}</span>`
        : "");
    const pref = String(task.preferred_agent || "").trim();
    const fallbackAllowed = task.allow_provider_fallback !== false;
    const prefTag = pref
      ? `<span class="task-pref-tag${fallbackAllowed ? "" : " no-fallback"}" title="${
          fallbackAllowed ? "指名优先；不可达时按能力回落" : "指名优先；不可达时排队等待，不回落"
        }">指名 ${escapeHtml(collabAgentLabel(pref))}${fallbackAllowed ? "" : " · 不回落"}</span>`
      : "";
    const meta = [
      holder ? `持有 ${holder}` : "",
      status === "running" && remaining ? `剩余 ${fmtCollabSeconds(remaining)}` : "",
    ]
      .filter(Boolean)
      .join(" · ");
    const progress = status === "running" ? collabTaskProgress(task) : null;
    const bar = progress
      ? `<span class="task-remain${progress.pct < 15 ? " is-hot" : progress.pct < 40 ? " is-warm" : ""}" aria-hidden="true"><i style="width:${progress.pct.toFixed(1)}%"></i></span>`
      : "";
    const brief = String(task.goal || "").replace(/\s+/g, " ").trim();
    const openAttr = status === "done" ? "" : " open";
    const ownerKey = String(holder || pref || "").toLowerCase();
    const roleClass = ownerKey.includes("trae")
      ? " role-traecode"
      : ownerKey.includes("workbuddy")
      ? " role-workbuddy"
      : ownerKey.includes("豆包") || ownerKey.includes("doubao")
      ? " role-doubao"
      : ownerKey.includes("antigravity")
      ? " role-antigravity"
      : ownerKey.includes("大尾巴鱼") || ownerKey.includes("daweibayu")
      ? " role-daweibayu"
      : ownerKey.includes("codebuddy")
      ? " role-codebuddy"
      : "";
    return `<details class="collab-task-card status-${escapeHtml(status)}${roleClass}"${openAttr}>
      <summary class="collab-task-summary">
        <div class="collab-task-head-top">
          <span class="collab-task-chevron" aria-hidden="true">▶</span>
          <span class="collab-task-id mono">${escapeHtml(task.task_id || "")}</span>
          ${holder ? `<span class="collab-task-holder">${escapeHtml(holder)}</span>` : ""}
          <span class="collab-task-status">${escapeHtml(collabTaskStatusText(status))}</span>
        </div>
        <div class="collab-task-brief" title="${escapeHtml(brief)}">${escapeHtml(brief)}</div>
      </summary>
      <div class="collab-task-detail">
        <div class="collab-task-goal">${escapeHtml(task.goal || "")}</div>
        ${prefTag || pills ? `<div class="task-scope">${prefTag}${pills}</div>` : ""}
        ${meta ? `<div class="collab-task-meta">${escapeHtml(meta)}</div>` : ""}
        ${task.verify ? `<div class="collab-task-verify">验收：${escapeHtml(task.verify)}</div>` : ""}
        ${task.result ? `<div class="collab-task-verify">结果：${escapeHtml(task.result)}</div>` : ""}
      </div>
      ${bar}
    </details>`;
  };
  const active = tasks.filter((t) => (t.status || "pending") !== "done");
  const done = tasks.filter((t) => (t.status || "pending") === "done");
  const parts = [];
  if (active.length) {
    parts.push(active.map(renderCard).join(""));
  }
  if (done.length) {
    parts.push(
      `<details class="collab-task-done-group"${active.length ? "" : " open"}>
        <summary><span>已完成任务 (${done.length})</span><span>点击展开 / 收起</span></summary>
        <div class="collab-task-done-list">${done.slice(0, 16).map(renderCard).join("")}</div>
      </details>`
    );
  }
  box.innerHTML = parts.join("");
}

function renderCollabDecisions() {
  const box = $("collabDecisionList");
  if (!box) return;
  /* ③ 只留「真需要你拍板」的：已裁决的历史在交付/决策记忆里查，不占调度台 */
  const decisions = (state.collab?.decisions || []).filter(
    (d) => String(d.status || "pending") === "pending"
  );
  box.innerHTML = decisions.length
    ? decisions
        .slice()
        .reverse()
        .map(
          (d) => `<div class="collab-row">
        <div class="collab-row-main">
          <div class="collab-row-title">${escapeHtml(d.topic || "")}</div>
          <div class="collab-row-sub">${escapeHtml(d.raised_by || "")}${d.recommend ? " · 建议 " + escapeHtml(d.recommend) : ""}${d.deadline ? " · 截止 " + escapeHtml(d.deadline) : ""}</div>
        </div>
        <div class="dispatch-side"><span class="dispatch-wait">待拍板</span></div>
      </div>`
        )
        .join("")
    : `<div class="empty-tip">暂无需要终裁的冲突</div>`;
}

function updateCollabSummary() {
  const text = $("collabSummaryText");
  const dot = $("collabSummaryDot");
  if (!text || !dot) return;
  const c = state.collab || {};
  const agents = c.agents || [];
  const stats = c.stats || {};
  const online = Number(stats.online_agents ?? agents.filter((a) => a.presence === "online").length);
  const running = Number(
    stats.running_tasks ?? (c.tasks || []).filter((t) => t.status === "running").length
  );
  text.textContent = `${online} 人在线 · ${running} 项进行中`;
  dot.className = `presence-dot ${online > 0 ? "online" : agents.some((a) => a.presence === "stale") ? "stale" : "offline"}`;
}

function setCollabDrawer(open) {
  const drawer = $("collabDrawer");
  if (!drawer) return;
  drawer.hidden = !open;
  $("collabSummaryBtn")?.setAttribute("aria-expanded", open ? "true" : "false");
  if (open) {
    renderCollabPane();
    renderCollabTasks();
  }
}

function toggleCollabDrawer() {
  const drawer = $("collabDrawer");
  setCollabDrawer(Boolean(drawer?.hidden));
}

async function refreshCollabState(opts = {}) {
  try {
    const ws = state.workspace?.root || "";
    /* 工作区为空时不要把 `workspace=` 空串塞给后端：让服务端按
       ui_state → config.last_workspace → 默认目录 自己回退，否则会把两边
       查到两个不同的 .collab 上，显示「0 人在线」而实际有人心跳 */
    const qs = [`_=${Date.now()}`];
    if (ws) qs.unshift(`workspace=${encodeURIComponent(ws)}`);
    /* 切换工作区必须强刷：状态条靠签名去重，工作区一变签名可能撞上旧值 */
    if (state.collabWorkspace !== ws) opts = { ...opts, force: true };
    state.collabWorkspace = ws;
    const res = await api(`/api/collab/state?${qs.join("&")}`, { cache: "no-store" });
    if (!res?.ok) return;
    state.collab = res;
    state.collab.loaded = true;
    renderCollabPane();
    renderCollabChat();
    renderCollabTasks();
    renderCollabDecisions();
    updateCollabSummary();
    renderAgentStatusBar(Boolean(opts.force));
    /* 提案不在 /api/collab/state 快照里，授权状态也不在：只在调度台可见时单独拉，避免空转 */
    const dispatchVisible = state.copilotTab === "decision" && !$("copilotTabDecision")?.hidden;
    if (dispatchVisible) {
      refreshCollabFindings();
      refreshCollabAuthorize();
    } else {
      renderCollabDispatch();
    }
  } catch (_) {}
}

/** 输入框高度跟随内容在 1–4 行之间伸缩，超过 4 行转为内部滚动。 */
function autoGrowCollabInput() {
  const input = $("collabChatInput");
  if (!input) return;
  const maxHeight = 88;
  input.style.height = "auto";
  const next = Math.min(input.scrollHeight, maxHeight);
  input.style.height = `${next}px`;
  input.style.overflowY = input.scrollHeight > maxHeight ? "auto" : "hidden";
}

async function sendCollabMessage() {
  const input = $("collabChatInput");
  const content = (input?.value || "").trim();
  if (!content) return;
  const ws = state.workspace?.root || "";
  let target = $("collabChatTarget")?.value || "all";
  const kind = $("collabChatKind")?.value || "note";
  // 支持输入开头 @Agent名 自动锁定目标
  const mAt = content.match(/^@([^\s,，:：]+)\s*/);
  if (mAt && target === "all") {
    const token = mAt[1].toLowerCase();
    const matched = (state.collab?.agents || []).find(
      (a) => String(a.agent_id || "").toLowerCase() === token || String(a.name || "").toLowerCase() === token
    );
    if (matched) target = matched.agent_id;
  }
  try {
    const res = await api("/api/collab/message", {
      method: "POST",
      body: JSON.stringify({ workspace: ws, content, role: "user", agent_name: "我", kind, target }),
    });
    input.value = "";
    autoGrowCollabInput();
    await refreshCollabState({ force: true });
    const wsCnt = Number(res?.ws_delivered || 0);
    if (wsCnt > 0) {
      setStatus(`✓ 群聊已实时推送给 ${wsCnt} 个在线长连接 Agent`);
    } else if (res?.enqueued_inbox) {
      setStatus("✓ 已写入协作收件箱（当前无长连接常驻监听，可在对应 Agent 会话中唤醒读取）");
    }
  } catch (err) {
    setStatus(`发送协作消息失败: ${err.message}`);
  }
}

/** 只读预检：这批文件是否已被他人占用（running 任务 scope 与遗留显式租约都查）。 */
async function checkWriteConflicts(files) {
  const list = (files || []).filter(Boolean);
  if (!list.length) return null;
  const ws = state.workspace?.root || "";
  try {
    const qs = new URLSearchParams({ workspace: ws });
    list.forEach((f) => qs.append("files", f));
    const res = await api(`/api/collab/write-intents/check?${qs.toString()}`, { cache: "no-store" });
    const conflicts = res?.conflicts || [];
    return conflicts.length ? conflicts[0] : null;
  } catch (_) {
    return null;
  }
}

function showTaskConflict(conflict) {
  const el = $("collabTaskConflict");
  if (!el) return;
  const who = conflict.owner || "其他 Agent";
  const remain = Number(conflict.remaining_s || 0);
  el.textContent = `${conflict.resource || "该文件"} 正由 ${who} 处理${remain ? `，剩 ${fmtCollabSeconds(remain)}` : ""}`;
  el.hidden = false;
}

function clearTaskConflict() {
  const el = $("collabTaskConflict");
  if (el) {
    el.hidden = true;
    el.textContent = "";
  }
}

async function createCollabTask() {
  const goalInput = $("collabTaskGoal");
  const scopeInput = $("collabTaskScope");
  const prefInput = $("collabTaskPreferred");
  const fallbackInput = $("collabTaskFallback");
  const goal = (goalInput?.value || "").trim();
  if (!goal) {
    setStatus("请先填写任务诉求");
    goalInput?.focus();
    return;
  }
  const scopeValue = (scopeInput?.value || "").trim();
  const scopes = scopeValue.split(/[,，\n]/).map((s) => s.trim()).filter(Boolean);
  const conflict = await checkWriteConflicts(scopes);
  if (conflict) {
    showTaskConflict(conflict);
    return;
  }
  clearTaskConflict();
  const ws = state.workspace?.root || "";
  const preferred = (prefInput?.value || "").trim();
  const allowFallback = fallbackInput ? Boolean(fallbackInput.checked) : true;
  const base = {
    workspace: ws,
    goal,
    scope: (scopeInput?.value || "").trim(),
    created_by: "我",
    role: "user",
  };
  /* 指名与回落是 T-08 才落库的字段，旧后端会按未知字段处理（Pydantic 默认忽略，串行器不认）。
     带上它、被明确拒（422/exclude）时去掉字段重发一次，保证旧后端下「发布诉求」永远可用。 */
  const withPref = { ...base, preferred_agent: preferred, allow_provider_fallback: allowFallback };
  try {
    let res = null;
    try {
      res = await api("/api/collab/task", { method: "POST", body: JSON.stringify(withPref) });
    } catch (err) {
      if (!preferred && allowFallback) throw err;
      res = await api("/api/collab/task", { method: "POST", body: JSON.stringify(base) });
      showAppToast("该版本后端还不认指名字段 · 已按「自动最优」发布", { tone: "warn", seconds: 4 });
    }
    if (!res?.ok) {
      setStatus(`发布任务失败: ${res?.error || "未知错误"}`);
      return;
    }
    goalInput.value = "";
    if (scopeInput) scopeInput.value = "";
    if (prefInput) prefInput.value = "";
    const who = res.task?.preferred_agent || preferred;
    setStatus(
      who
        ? `任务 ${res.task.task_id} 已发布，指名 ${who}${allowFallback ? "（不可达可回落）" : "（只等它）"}`
        : `任务 ${res.task.task_id} 已发布，等待 Agent 自主认领`
    );
    showAppToast(`任务 ${res.task.task_id} 已发布`, { tone: "ok" });
    await refreshCollabState();
  } catch (err) {
    setStatus(`发布任务失败: ${err.message}`);
  }
}

/* ===== T-02：一键唤醒与待调度提案 =====
   唤醒是三级链路（WS 下推 → wake_url webhook → 收件箱/群聊兜底）。前两级都没成时，
   前端不能只报"失败"——把服务端生成的 wake_prompt 复制到剪贴板，用户粘到对应
   Agent 会话里就能把人叫醒，这是第三条腿在人手上的落点。 */

function collabWorkspaceQuery() {
  const ws = state.workspace?.root || "";
  return ws ? `?workspace=${encodeURIComponent(ws)}` : "";
}

async function copyTextToClipboard(text) {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (_) {
    /* 非安全上下文（http 非 localhost）会拒绝，落到下面的兜底 */
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.top = "-1000px";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    document.body.removeChild(ta);
    return ok;
  } catch (_) {
    return false;
  }
}

/* 顶部轻提示（T-09）：替换掉关不掉的「唤醒口令」浮层。
   只报一句话，3 秒自动消失，点一下立刻收；不遮列表、不需要用户点关闭。 */
function positionAppToast() {
  const box = $("appToast");
  const stage = document.querySelector(".stage");
  if (!box || !stage) return;
  const rect = stage.getBoundingClientRect();
  if (rect.width < 240) return;
  /* 对齐画布中线，纵向让在工具条胶囊下面一行：既压不到顶栏 Tab，也不跟地图控件打架 */
  const dock = document.querySelector(".floating-dock");
  const dockRect = dock ? dock.getBoundingClientRect() : null;
  const below = dockRect && dockRect.height > 0 ? dockRect.bottom + 8 : rect.top + 46;
  box.style.left = `${Math.round(rect.left + rect.width / 2)}px`;
  box.style.top = `${Math.round(below)}px`;
}

function showAppToast(text, opts = {}) {
  const box = $("appToast");
  const body = $("appToastText");
  if (!box || !body) return;
  const msg = String(text || "").trim();
  if (!msg) return;
  body.textContent = msg;
  box.dataset.tone = opts.tone || "info";
  box.hidden = false;
  positionAppToast();
  /* 先脱掉 show 再上 rAF，才能让 transition 每次都跑（同一个元素连续弹两次） */
  box.classList.remove("show");
  requestAnimationFrame(() => box.classList.add("show"));
  clearTimeout(showAppToast._timer);
  const seconds = opts.seconds ?? 3;
  if (seconds > 0) showAppToast._timer = setTimeout(hideAppToast, seconds * 1000);
}

function hideAppToast() {
  clearTimeout(showAppToast._timer);
  const box = $("appToast");
  if (!box) return;
  box.classList.remove("show");
  /* 等过渡走完再 hidden，否则淡出被打断 */
  showAppToast._hideTimer = setTimeout(() => {
    box.hidden = true;
  }, 220);
}

/* 剪贴板被拒时不弹窗（弹窗就是上一版被投诉的东西）：
   把口令挂着，等下一次用户手势（点击/按键）静默重试一次。 */
function queueClipboardRetry(text) {
  if (!text) return;
  queueClipboardRetry._pending = text;
  if (queueClipboardRetry._armed) return;
  queueClipboardRetry._armed = true;
  const retry = async () => {
    const pending = queueClipboardRetry._pending;
    queueClipboardRetry._pending = "";
    queueClipboardRetry._armed = false;
    document.removeEventListener("pointerdown", retry, true);
    document.removeEventListener("keydown", retry, true);
    if (!pending) return;
    const ok = await copyTextToClipboard(pending);
    if (ok) showAppToast("唤醒口令已复制，粘到它的会话即可", { tone: "ok" });
  };
  document.addEventListener("pointerdown", retry, true);
  document.addEventListener("keydown", retry, true);
}

async function wakeCollabAgent(btn) {
  const id = btn?.dataset.agentId || "";
  const name = btn?.dataset.agentName || id;
  const taskId = btn?.dataset.taskId || "";
  if (!id) return;
  const label = btn.textContent;
  btn.disabled = true;
  btn.textContent = "唤醒中…";
  try {
    const res = await api("/api/collab/wake", {
      method: "POST",
      body: JSON.stringify({
        workspace: state.workspace?.root || "",
        target_agent_id: id,
        reason: taskId ? `请接手 ${taskId}` : "请回到协作总线查看最新派单",
        task_id: taskId,
      }),
    });
    const wsN = Number(res?.ws_delivered || 0);
    const hookOk = Boolean(res?.webhook_ok);
    if (hookOk) {
      setStatus(`✓ 已通过本地唤醒桥自动触发 ${name}`);
      showAppToast(`⚡ 已自动触发 ${name} 唤醒`, { tone: "ok" });
    } else if (wsN > 0) {
      setStatus(`✓ 已唤醒 ${name}：WS 实时推送到 ${wsN} 个长连接`);
      showAppToast(`已唤醒 ${name} · WS 实时送达`, { tone: "ok" });
    } else if (res?.wake_prompt) {
      /* 静默复制：口令直接进剪贴板，界面上只冒一句 3 秒提示，绝不弹窗挡住列表 */
      const copied = await copyTextToClipboard(res.wake_prompt);
      if (!copied) {
        queueClipboardRetry(res.wake_prompt);
        setStatus(`📋 ${name} 需手动贴入对话：派单指令已暂存，点界面任意处即可复制`);
        showAppToast(`派单指令已暂存 · 点界面即可复制贴入 ${name}`, { tone: "warn", seconds: 4 });
      } else {
        setStatus(`✓ 已复制 ${name} 派单指令，请直接粘贴到目标对话窗口`);
        showAppToast(`✓ 已复制派单指令 · 粘贴到 ${name} 目标对话即可`, { tone: "ok", seconds: 4 });
      }
    } else {
      setStatus(`⚠ ${name} 未确认送达（已入收件箱兜底）`);
      showAppToast(`${name} 未确认送达 · 已入收件箱兜底`, { tone: "warn" });
    }
    await refreshCollabState();
  } catch (err) {
    setStatus(`唤醒 ${name} 失败：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = label || "⚡ 唤醒";
  }
}

async function refreshCollabFindings(opts = {}) {
  const box = $("collabFindingList");
  if (!box) return;
  /* 快照里没有 findings（T-01 只做了独立读接口），所以单独拉一次；
     无变更时由本函数缓存，force 才重新请求。 */
  if (state.collabFindings && !opts.force) return;
  try {
    const res = await api(`/api/collab/findings${collabWorkspaceQuery()}`, { cache: "no-store" });
    state.collabFindings = Array.isArray(res?.findings) ? res.findings : [];
  } catch (_) {
    return;
  }
  renderCollabFindings();
}

function renderCollabFindings() {
  const box = $("collabFindingList");
  if (!box) return;
  const all = Array.isArray(state.collabFindings) ? state.collabFindings : [];
  const open = all.filter((f) => String(f.status || "") === "open");
  const dispatched = all.filter((f) => String(f.status || "") === "dispatched");
  const btn = $("btnDispatchFindings");
  if (btn) {
    btn.disabled = open.length === 0;
    btn.textContent = open.length ? `无冲突派单（${open.length}）` : "无冲突派单";
  }
  if (!all.length) {
    box.innerHTML = `<div class="empty-tip">暂无待调度提案</div>`;
    return;
  }
  if (!open.length) {
    const done = all.filter((f) => String(f.status || "") === "resolved").length;
    const bits = [];
    if (dispatched.length) bits.push(`已派单 ${dispatched.length}`);
    if (done) bits.push(`已复核 ${done}`);
    box.innerHTML = `<div class="empty-tip">没有 open 提案${bits.length ? `（${bits.join(" · ")}）` : ""}</div>`;
    return;
  }
  const statusText = { open: "待调度", dispatched: "已派单", resolved: "已复核" };
  box.innerHTML = open
    .map((f) => {
      const fid = String(f.finding_id || "");
      const st = String(f.status || "open");
      const file = String(f.file || "未指定文件");
      const rid = String(f.task_id || "");
      const sev = String(f.severity || "info");
      return `<div class="collab-row finding-card is-${st} sev-${escapeHtml(sev)}">
        <div class="collab-row-main">
          <div class="collab-row-title">
            <span class="finding-id mono">${escapeHtml(fid)}</span>
            <span class="finding-title" title="${escapeHtml(f.title || "")}">${escapeHtml(f.title || "(无标题)")}</span>
          </div>
          <div class="collab-row-sub mono" title="${escapeHtml(file)}">${escapeHtml(file)}${rid ? ` · → ${escapeHtml(rid)}` : ""}</div>
        </div>
        <div class="finding-side">
          <span class="finding-by" title="提议者">${escapeHtml(f.raised_by || "未知")}</span>
          <span class="finding-actions">
            <span class="finding-status">${statusText[st] || escapeHtml(st)}</span>
            <button class="finding-reject btn-text" type="button" data-finding-id="${escapeHtml(fid)}" title="驳回：不派单，标记为已裁决">驳回</button>
          </span>
        </div>
      </div>`;
    })
    .join("");
  renderCollabDispatch();
}

async function dispatchCollabFindings() {
  const btn = $("btnDispatchFindings");
  if (btn) btn.disabled = true;
  try {
    const res = await api("/api/collab/findings/dispatch", {
      method: "POST",
      body: JSON.stringify({ workspace: state.workspace?.root || "", created_by: "协调总线" }),
    });
    const n = (res?.dispatched || []).length;
    const skipped = res?.skipped || [];
    if (n) {
      setStatus(`✓ 无冲突派单 ${n} 组${skipped.length ? `，跳过 ${skipped.length} 条` : ""}`);
    } else {
      const why = skipped[0]?.reason ? `：${skipped[0].reason}` : "（无 open 提案）";
      setStatus(`未派单${why}`);
    }
    state.collabFindings = null;
    await refreshCollabFindings({ force: true });
    await refreshCollabState();
  } catch (err) {
    setStatus(`派单失败：${err.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* ---------- 调度台（T-05）：授权 → 派单 → 拍板 ----------
   角色分工：这里是「人动手」的地方（授权 / 派单 / 驳回 / 终裁）；
   顶部协作详情浮层只做只读速览。原先那张倒置的「发起升级」输入框已移除——
   升级只能由 Agent 之间真冲突时冒出来找你，用户不该被要求填报矛盾。 */

/** 待授权 = 还没被认领的 pending 任务。依赖没到齐的也列出来，但标清在等谁。 */
function collabPendingTasks() {
  return (state.collab?.tasks || []).filter((t) => String(t.status || "") === "pending");
}

function collabTaskWaitText(task) {
  const deps = (task.depends_on || []).filter(Boolean);
  if (!deps.length) return "";
  const tasks = state.collab?.tasks || [];
  const waiting = deps.filter((d) => String(tasks.find((x) => x.task_id === d)?.status || "") !== "done");
  return waiting.length ? `等 ${waiting.join("、")}` : "";
}

async function refreshCollabAuthorize(opts = {}) {
  if (!$("dispatchAuthList")) return;
  /* status 会把当前 run 的最新进展一并回（内部会推进一次），所以非 force 时也刷新；
     但没有 run 且已经拉过，就不必每 6 秒打一次。 */
  try {
    const res = await api(`/api/collab/authorize/status${collabWorkspaceQuery()}`, { cache: "no-store" });
    state.collabAuthorize = res?.ok ? res : null;
  } catch (_) {
    state.collabAuthorize = null;
  }
  renderCollabAuth();
  renderCollabDispatch();
}

function renderCollabAuth() {
  const box = $("dispatchAuthList");
  if (!box) return;
  const tasks = collabPendingTasks();
  const run = state.collabAuthorize?.run || null;
  const rows = tasks.slice(0, 10).map((task) => {
    const wait = collabTaskWaitText(task);
    const pills = (task.scope || [])
      .map((raw) => {
        const text = String(raw || "").trim();
        return text ? `<span class="scope-pill mono" title="${escapeHtml(text)}">${escapeHtml(collabBaseName(text))}</span>` : "";
      })
      .filter(Boolean)
      .join("");
    return `<div class="collab-row dispatch-row task-row">
      <div class="collab-row-main">
        <div class="collab-row-title">
          <span class="collab-task-id mono">${escapeHtml(task.task_id || "")}</span>
          <span class="dispatch-goal" title="${escapeHtml(task.goal || "")}">${escapeHtml(task.goal || "")}</span>
        </div>
        ${pills ? `<div class="task-scope">${pills}</div>` : ""}
      </div>
      <div class="dispatch-side">${wait ? `<span class="dispatch-wait">${escapeHtml(wait)}</span>` : `<span class="dispatch-ready">可执行</span>`}</div>
    </div>`;
  });
  const runLine = run
    ? `<div class="dispatch-run state-${escapeHtml(String(run.state || ""))}">
        <span class="dispatch-run-id mono">${escapeHtml(run.run_id || "")}</span>
        <span>${run.state === "running" ? "自动执行中" : run.state === "done" ? "本轮完成" : escapeHtml(String(run.state || ""))}</span>
        <span class="mono-dim">派发 ${(run.dispatched || []).length} · 完成 ${(run.completed || []).length}${(run.serialized || []).length ? ` · 串行 ${(run.serialized || []).length}` : ""}</span>
      </div>`
    : "";
  box.innerHTML = rows.length ? rows.join("") : `<div class="empty-tip">暂无待授权任务</div>`;
  if (runLine) box.insertAdjacentHTML("afterbegin", runLine);
  const btn = $("btnAuthorizeAll");
  if (btn) {
    const busy = String(run?.state || "") === "running";
    btn.disabled = busy || tasks.length === 0;
    btn.textContent = busy ? "自动执行中…" : "✓ 一键授权自动执行";
    btn.title = tasks.length ? `授权 ${tasks.length} 项待办，由总线按 scope 零冲突排程` : "没有待授权的任务";
  }
}

async function authorizeCollabTasks() {
  const btn = $("btnAuthorizeAll");
  const ids = collabPendingTasks().map((t) => t.task_id);
  if (btn) btn.disabled = true;
  try {
    const res = await api("/api/collab/authorize", {
      method: "POST",
      body: JSON.stringify({ workspace: state.workspace?.root || "", task_ids: ids, mode: "auto" }),
    });
    if (res?.ok) {
      const order = (res.order || []).join(" → ");
      setStatus(`✓ 已授权自动执行：${order || "无任务"}${(res.conflicts || []).length ? `（${res.conflicts.length} 处 scope 冲突已串行）` : ""}`);
    } else {
      setStatus(`授权未生效：${res?.error || "总线上没有可调度的任务"}`);
    }
    state.collabAuthorize = null;
    await refreshCollabAuthorize({ force: true });
    await refreshCollabState({ force: true });
  } catch (err) {
    setStatus(`授权失败：${err.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function rejectCollabFinding(fid, btn) {
  if (!fid) return;
  if (btn) btn.disabled = true;
  try {
    await api(`/api/collab/finding/${encodeURIComponent(fid)}/resolve`, {
      method: "POST",
      body: JSON.stringify({ workspace: state.workspace?.root || "", resolution: "用户驳回", resolved_by: "我" }),
    });
    setStatus(`已驳回提案 ${fid}`);
    state.collabFindings = null;
    await refreshCollabFindings({ force: true });
    await refreshCollabState();
  } catch (err) {
    setStatus(`驳回失败：${err.message}`);
  } finally {
    if (btn) btn.disabled = false;
  }
}

/** 三个区块的空态折叠：没内容就收起来，别把一屏留给「暂无」。 */
function foldDispatchBlock(sectionId, folded) {
  const section = $(sectionId);
  if (!section) return;
  section.classList.toggle("is-folded", Boolean(folded));
  const btn = section.querySelector(".dispatch-fold");
  if (btn) {
    btn.textContent = folded ? "展开" : "收起";
    btn.setAttribute("aria-expanded", folded ? "false" : "true");
  }
}

function renderCollabDispatch() {
  const pendingN = collabPendingTasks().length;
  const findingsAll = Array.isArray(state.collabFindings) ? state.collabFindings : [];
  const openN = findingsAll.filter((f) => String(f.status || "") === "open").length;
  const decisionN = (state.collab?.decisions || []).filter((d) => (d.status || "pending") === "pending").length;

  const setCount = (id, n) => {
    const el = $(id);
    if (!el) return;
    el.textContent = String(n);
    el.hidden = n === 0;
  };
  setCount("dispatchAuthCount", pendingN);
  setCount("dispatchFindingCount", openN);
  setCount("dispatchDecisionCount", decisionN);

  const badge = $("collabDecisionBadge");
  if (badge) {
    const total = pendingN + openN + decisionN;
    badge.textContent = String(total);
    badge.hidden = total === 0;
  }

  /* 折叠判定：空态自动收起；有内容时自动展开，但用户在标题栏手动折叠过就尊重他 */
  const wantFold = (count, manual) => (manual === true ? false : manual === false ? true : count === 0);
  const auth = $("dispatchBlockAuth");
  if (auth) {
    auth.classList.toggle("is-empty", pendingN === 0);
    foldDispatchBlock("dispatchBlockAuth", wantFold(pendingN, state.dispatchAuthOpen));
  }
  const finding = $("dispatchBlockFinding");
  if (finding) {
    finding.classList.toggle("is-empty", openN === 0);
    foldDispatchBlock("dispatchBlockFinding", wantFold(openN, state.dispatchFindingOpen));
  }
  const decision = $("dispatchBlockDecision");
  if (decision) {
    /* ③ 真的没冲突时整块隐藏，不留空壳 */
    decision.hidden = decisionN === 0;
    decision.classList.toggle("is-empty", decisionN === 0);
  }
}

function switchRail(name, allowToggle = false) {
  const grid = $("shellGrid");
  const map = {
    explorer: ["actExplorer", "paneExplorer"],
    toolbox: ["actToolbox", "paneToolbox"],
    carto: ["actCarto", "paneCarto"],
    settings: ["actSettings", "paneSettings"],
  };
  const alreadyActive = $(map[name]?.[0])?.classList.contains("active");
  if (allowToggle && alreadyActive && grid) {
    toggleInspector();
    return;
  }
  if (grid && grid.classList.contains("inspector-collapsed")) {
    toggleInspector(false);
  }
  Object.entries(map).forEach(([k, [btn, pane]]) => {
    const on = k === name;
    $(btn).classList.toggle("active", on);
    $(pane).hidden = !on;
  });
  if (name === "toolbox" && !$("qgisAlgList").children.length) {
    loadQgisAlgorithms("");
  }
  if (name === "carto") {
    ensureMapCatalogLoaded();
    renderLayerStyleEditor();
  }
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
  if (valid === "publication") {
    ensureMapCatalogLoaded();
    const grid = $("shellGrid");
    if (grid && !grid.classList.contains("inspector-collapsed")) {
      switchRail("carto");
    }
  }
  if (valid === "pipeline") refreshPipelineView();
  reportUiState();
}

function setCopilotTab(name) {
  /* 内部键仍是 decision（面板 id 不变），对外叫「调度台」；别处传 dispatch 也认 */
  const asked = name === "dispatch" ? "decision" : name;
  const valid = ["chat", "group", "decision"].includes(asked) ? asked : "chat";
  state.copilotTab = valid;
  const map = {
    chat: ["copilotTabChatBtn", "copilotTabChat"],
    group: ["copilotTabGroupBtn", "copilotTabGroup"],
    decision: ["copilotTabDecisionBtn", "copilotTabDecision"],
  };
  Object.entries(map).forEach(([key, [btnId, paneId]]) => {
    $(btnId)?.classList.toggle("active", key === valid);
    $(btnId)?.setAttribute("aria-selected", key === valid ? "true" : "false");
    if ($(paneId)) $(paneId).hidden = key !== valid;
  });
  if (valid === "group") {
    renderCollabChat();
    renderCollabTasks();
    refreshCollabState();
    autoGrowCollabInput();
  } else if (valid === "decision") {
    renderCollabDecisions();
    renderCollabDispatch();
    /* 打开即拉最新：提案池与授权状态都不在 state 快照里 */
    refreshCollabFindings({ force: true });
    refreshCollabAuthorize({ force: true });
    refreshCollabState();
  }
}

function setCollabMode(mode) {
  state.activeMode = mode;
  const open = mode !== "manual";
  $("copilotPane").hidden = !open;
  $("shellGrid").classList.toggle("copilot-collapsed", !open);
  if (!open) setCollabDrawer(false);
  // 窄屏（<1280px）展开右侧 AI 助手时自动收起左侧栏
  if (open && window.innerWidth < 1280 && !$("shellGrid").classList.contains("inspector-collapsed")) {
    $("shellGrid").classList.add("inspector-collapsed");
  }
  $("btnToggleCopilot").classList.toggle("active", open);
  $("chkAutoApprove").checked = mode === "auto";
  if (open) setCopilotTab(state.copilotTab);
  setStatus(open ? "已展开 AI 助手（助手 / 群聊 / 调度台）" : "已收起 AI 助手（纯手工模式）");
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
    state.savedPlans = Array.isArray(res.plans) ? res.plans : [];
    state.plansDir = res.plans_dir || state.plansDir;
    state.activePlanId = meta.plan_id || "";

    const sel = $("savedPlansSelect");
    if (sel) {
      const opts = [
        `<option value="">${meta.title ? `当前：${escapeHtml(meta.title)}` : "当前活跃规划（暂无）"}</option>`,
        ...state.savedPlans.map((p) => {
          const ts = (p.updated_at || "").slice(5, 16);
          const lbl = `${p.keyword || p.title || p.id}${ts ? ` · ${ts}` : ""} (${p.step_count || 0}步)`;
          return `<option value="${escapeHtml(p.id)}" ${p.id === state.activePlanId ? "selected" : ""}>${escapeHtml(lbl)}</option>`;
        }),
      ];
      sel.innerHTML = opts.join("");
    }
    if ($("btnDeleteSavedPlan")) {
      $("btnDeleteSavedPlan").hidden = !state.activePlanId || !state.savedPlans.some((p) => p.id === state.activePlanId);
    }

    const steps = res.steps || [];
    state.planSteps = steps;
    ensurePlanTicker();
    updateGlobalPlanAnchor();
    if (state.opsDrawerOpen) renderOpsDrawer();

    if (!steps.length && !meta.title) {
      box.innerHTML = `<div class="empty-tip">暂无执行规划。由外部 Agent 推送结构化规划或运行 QGIS 算法后自动生成（历史规划已按关键词 .md 归档在右上角下拉框）。</div>`;
      return;
    }

    const doneCnt = steps.filter((s) => s.status === "completed" || s.status === "done").length;
    const pct = steps.length ? Math.round((doneCnt / steps.length) * 100) : 0;
    const findingsHtml = (meta.findings || []).length
      ? `<ul class="plan-findings">${meta.findings.map((f) => `<li>${escapeHtml(f)}</li>`).join("")}</ul>`
      : "";

    const briefHtml = meta.title
      ? `
      <div class="plan-brief">
        <div class="row-gap" style="justify-content:space-between;">
          <div class="plan-brief-title">${escapeHtml(meta.title)}</div>
          <span class="tree-tag">${doneCnt}/${steps.length} 已完成 (${pct}%)</span>
        </div>
        <div class="plan-progress-wrap"><div class="plan-progress-fill" style="width:${pct}%;"></div></div>
        <div class="row-gap" style="flex-wrap:wrap;margin-top:6px;">
          ${meta.crs ? `<span class="tree-tag">CRS: ${escapeHtml(meta.crs)}</span>` : ""}
          ${meta.scope ? `<span class="tree-tag">${escapeHtml(meta.scope)}</span>` : ""}
        </div>
        ${meta.proxy_warning ? `<div class="plan-warn">⚠ ${escapeHtml(meta.proxy_warning)}</div>` : ""}
        ${findingsHtml}
      </div>`
      : "";

    const statusLabel = { completed: "已完成", done: "已完成", running: "执行中 ⟳", pending: "待执行", failed: "失败" };
    const runIdx = steps.findIndex((s) => s.status === "running");
    if (state.selectedPlanStepIdx < 0 || state.selectedPlanStepIdx >= steps.length) {
      state.selectedPlanStepIdx = runIdx >= 0 ? runIdx : Math.max(0, steps.length - 1);
    }

    const renderStepDetail = (idx) => {
      const s = steps[idx];
      if (!s) return `<div class="empty-tip">请在左侧选择一个规划步骤查看实时详情。</div>`;
      const stKey = s.status === "done" ? "completed" : s.status || "pending";
      const actSpec = getStepActionSpec(s);
      const paramTxt = s.params && Object.keys(s.params).length ? JSON.stringify(s.params) : "";
      const qaBadge =
        s.qa_status === "PASS"
          ? `<span class="tree-tag qa-pass">QA 通过</span>`
          : s.qa_status === "FAIL"
          ? `<span class="tree-tag qa-fail">QA 未过</span>`
          : "";
      const toolsHtml = (s.tools || []).length
        ? `<div class="step-tool-chain">${(s.tools || [])
            .map((t) => {
              const tst = t.status === "completed" ? "done" : t.status || "running";
              const ic = tst === "done" ? "✓" : tst === "failed" ? "✕" : "⟳";
              const dur = t.elapsed_s != null ? ` ${t.elapsed_s}s` : "";
              return `<span class="tool-chip ${escapeHtml(tst)}" title="${escapeHtml(t.args || "")}">${escapeHtml(t.engine || s.engine)} · ${escapeHtml(t.name)} ${ic}${dur}</span>`;
            })
            .join("")}</div>`
        : "";
      const codeHtml =
        s.code || (s.logs && s.logs.length)
          ? `
          <details class="step-live-code" open>
            <summary>${s.code ? `运行代码 (${escapeHtml(s.code_lang || "python")})` : "终端输出日志"}${s.logs && s.logs.length ? ` · ${s.logs.length} 行日志` : ""}</summary>
            ${s.code ? `<pre>${escapeHtml(s.code)}${stKey === "running" ? `<span class="code-cursor"></span>` : ""}</pre>` : ""}
            ${s.logs && s.logs.length ? `<div class="step-live-logs">${s.logs.map((ln) => escapeHtml(ln)).join("<br/>")}</div>` : ""}
          </details>`
          : `<div class="empty-tip" style="padding:14px;text-align:left;">该步骤暂无附带代码片段或输出日志。</div>`;
      return `
      <div class="plan-step-card st-${escapeHtml(stKey)}" data-idx="${idx}">
        <div class="row-gap" style="justify-content:space-between;">
          <strong style="font-size:13.5px;">步骤 ${idx + 1} · ${escapeHtml(s.title)}</strong>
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
        ${toolsHtml}
        ${codeHtml}
        ${s.verification ? `<div class="step-gate"><strong>验收门禁：</strong>${escapeHtml(s.verification)}</div>` : ""}
        <div class="row-gap" style="margin-top:4px;">
          ${actSpec ? `<button class="btn-primary-xs act-preview" data-idx="${idx}" data-act="${actSpec.act}">${actSpec.label}</button>` : ""}
          <button class="btn-outline-xs act-copy" data-idx="${idx}">复制结构化上下文</button>
          <button class="btn-outline-xs act-intervene" data-idx="${idx}">直发 Agent 干预</button>
        </div>
      </div>`;
    };

    const masterRowsHtml = steps
      .map((s, idx) => {
        const stKey = s.status === "done" ? "completed" : s.status || "pending";
        const selCls = idx === state.selectedPlanStepIdx ? "selected" : "";
        const tCount = (s.tools || []).length;
        return `
        <div class="plan-step-row st-${escapeHtml(stKey)} ${selCls}" data-step-idx="${idx}">
          <div class="row-gap" style="justify-content:space-between;">
            <div class="row-gap" style="min-width:0;">
              <span class="ops-mini-dot"></span>
              <strong style="font-size:12px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${idx + 1}. ${escapeHtml(s.title)}</strong>
            </div>
            <span class="mono-dim" style="font-size:10.5px;flex-shrink:0;">${escapeHtml(statusLabel[stKey] || stKey)}</span>
          </div>
          <div class="row-gap" style="justify-content:space-between;font-size:10.5px;">
            <span class="mono-dim">${escapeHtml(s.engine)}${tCount ? ` · ${tCount} 工具` : ""}</span>
            <span class="mono-dim">${s.elapsed_s ? `${s.elapsed_s}s` : ""}</span>
          </div>
        </div>`;
      })
      .join("");

    box.classList.add("plan-split-host");
    box.innerHTML = `
      <div class="plan-split">
        <div class="plan-master-col">
          ${briefHtml}
          ${masterRowsHtml}
        </div>
        <div id="planDetailCol" class="plan-detail-col">
          ${renderStepDetail(state.selectedPlanStepIdx)}
        </div>
      </div>`;

    box.querySelectorAll(".plan-step-row").forEach((row) => {
      row.addEventListener("click", () => {
        state.selectedPlanStepIdx = Number(row.getAttribute("data-step-idx"));
        refreshPipelineView();
      });
    });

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
  /* 明暗是一整套材质：给外壳一层 240ms 过渡，别让整屏颜色瞬间翻面 */
  document.documentElement.classList.add("theme-blend");
  setTimeout(() => document.documentElement.classList.remove("theme-blend"), MAT_SWAP_MS + 40);
  meta.content = next;
  try {
    localStorage.setItem("terails-scheme", next);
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
let _syncMapPendingOpts = { force: false, forceRebuild: false, fitBounds: false };
let _syncMapTimer = null;

function getStableLayerKey(path) {
  let h = 2166136261;
  const s = String(path || "");
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0).toString(16);
}

function applyLayerVisibilityFast(path, visible) {
  if (!state.map || !state.map.getStyle()) return false;
  const rec = state.mapLayerMeta.get(path);
  if (!rec) return false;
  const vis = visible ? "visible" : "none";
  for (const id of rec.layerIds) {
    if (state.map.getLayer(id)) state.map.setLayoutProperty(id, "visibility", vis);
  }
  reportUiState();
  return true;
}

function applyLayerPaintFast(path) {
  if (!state.map || !state.map.getStyle()) return false;
  const rec = state.mapLayerMeta.get(path);
  if (!rec) return false;
  const idx = Math.max(0, state.activeOrder.indexOf(path));
  const meta = getLayerMeta(path);
  const st = getSmartLayerStyle(path, meta?.geom_type || "", idx);
  if (rec.kind === "raster") {
    const id = rec.layerIds[0];
    if (id && state.map.getLayer(id)) state.map.setPaintProperty(id, "raster-opacity", st.alpha);
    return true;
  }
  if (rec.kind === "polygon") {
    const [fillId, lineId] = rec.layerIds;
    if (fillId && state.map.getLayer(fillId)) {
      state.map.setPaintProperty(fillId, "fill-color", st.color);
      state.map.setPaintProperty(fillId, "fill-opacity", st.alpha);
    }
    if (lineId && state.map.getLayer(lineId)) {
      state.map.setPaintProperty(lineId, "line-color", st.color);
    }
    return true;
  }
  if (rec.kind === "line") {
    const id = rec.layerIds[0];
    if (id && state.map.getLayer(id)) {
      state.map.setPaintProperty(id, "line-color", st.color);
      state.map.setPaintProperty(id, "line-opacity", st.alpha);
    }
    return true;
  }
  if (rec.kind === "point") {
    const id = rec.layerIds[0];
    if (id && state.map.getLayer(id)) {
      state.map.setPaintProperty(id, "circle-color", st.color);
      state.map.setPaintProperty(id, "circle-opacity", st.alpha);
    }
    return true;
  }
  return false;
}

function reorderMapLayersFast() {
  if (!state.map || !state.map.getStyle()) return false;
  if (state.activeOrder.some((p) => !state.mapLayerMeta.has(p))) return false;
  for (const p of state.activeOrder) {
    const rec = state.mapLayerMeta.get(p);
    if (!rec) continue;
    for (const id of rec.layerIds) {
      if (state.map.getLayer(id)) state.map.moveLayer(id);
    }
  }
  reportUiState();
  return true;
}

function syncMapLayers(opts = {}) {
  const merged = {
    force: Boolean(opts.force),
    forceRebuild: Boolean(opts.forceRebuild),
    fitBounds: opts.fitBounds === undefined ? true : Boolean(opts.fitBounds),
  };
  return new Promise((resolve) => {
    clearTimeout(_syncMapTimer);
    _syncMapTimer = setTimeout(async () => {
      await _doSyncMapLayers(merged);
      resolve();
    }, 16);
  });
}

async function _doSyncMapLayers(opts = {}) {
  const { force = false, forceRebuild = false, fitBounds = false } =
    typeof opts === "boolean" ? { force: opts, forceRebuild: opts, fitBounds: false } : opts;
  if (!state.map) return;
  const styleReady = Boolean(state.map.getStyle && state.map.getStyle());
  if (!force && !state.map.isStyleLoaded()) return;
  if (force && !styleReady) return;
  if (_syncMapRunning) {
    _syncMapPending = true;
    _syncMapPendingOpts = {
      force: _syncMapPendingOpts.force || force,
      forceRebuild: _syncMapPendingOpts.forceRebuild || forceRebuild,
      fitBounds: _syncMapPendingOpts.fitBounds || fitBounds,
    };
    return;
  }
  _syncMapRunning = true;
  try {
    await _renderMapLayersInner({ forceRebuild, fitBounds });
  } finally {
    _syncMapRunning = false;
    if (_syncMapPending) {
      const nextOpts = { ..._syncMapPendingOpts };
      _syncMapPending = false;
      _syncMapPendingOpts = { force: false, forceRebuild: false, fitBounds: false };
      _doSyncMapLayers({ ...nextOpts, force: true });
    }
  }
}

async function _renderMapLayersInner({ forceRebuild = false, fitBounds = false } = {}) {
  if (!state.map || !state.map.getStyle()) return;

  if (forceRebuild) {
    for (const id of state.map.getStyle().layers.map((l) => l.id)) {
      if (id.startsWith("terails_lyr_")) state.map.removeLayer(id);
    }
    for (const sid of Object.keys(state.map.getStyle().sources)) {
      if (sid.startsWith("terails_src_")) state.map.removeSource(sid);
    }
    state.mapLayerMeta.clear();
  }

  const activeSet = new Set(state.activeOrder);
  // 1. 仅移除已从工作图层移出的项
  for (const [p, rec] of [...state.mapLayerMeta.entries()]) {
    if (!activeSet.has(p)) {
      for (const id of rec.layerIds) {
        if (state.map.getLayer(id)) state.map.removeLayer(id);
      }
      if (state.map.getSource(rec.srcId)) state.map.removeSource(rec.srcId);
      state.mapLayerMeta.delete(p);
    }
  }

  // 2. 并发预取尚未缓存的新图层数据，避免串行阻塞造成画面卡顿
  const prefetchTasks = [];
  for (let idx = 0; idx < state.activeOrder.length; idx++) {
    const path = state.activeOrder[idx];
    const isRaster = /\.(tif|tiff|img)$/i.test(path);
    const existing = state.mapLayerMeta.get(path);
    if (isRaster) {
      const st = getSmartLayerStyle(path, "Raster", idx);
      const cmap = st.cmap || "viridis";
      const cacheKey = `${path}::${cmap}`;
      if (!state.rasterOverlayCache.has(cacheKey) && !(existing && existing.cmap === cmap)) {
        prefetchTasks.push(
          api("/api/map/raster", { method: "POST", body: JSON.stringify({ path, cmap }) })
            .then((ov) => state.rasterOverlayCache.set(cacheKey, ov))
            .catch(() => {})
        );
      }
    } else if (!state.geojsonCache.has(path) && !existing) {
      prefetchTasks.push(
        api("/api/map/geojson", { method: "POST", body: JSON.stringify({ path }) })
          .then((gj) => state.geojsonCache.set(path, gj))
          .catch(() => {})
      );
    }
  }
  if (prefetchTasks.length > 0) {
    setStatus(`正在并发加载 ${prefetchTasks.length} 个空间图层...`);
    await Promise.allSettled(prefetchTasks);
  }

  // 3. 增量加载新图层，或仅同步已存在图层的显隐与样式
  let addedAny = false;
  for (let idx = 0; idx < state.activeOrder.length; idx++) {
    const path = state.activeOrder[idx];
    const visible = !state.hiddenPaths.has(path);
    const visStr = visible ? "visible" : "none";
    try {
      const key = getStableLayerKey(path);
      const srcId = `terails_src_${key}`;
      const meta = getLayerMeta(path);
      const isRaster = /\.(tif|tiff|img)$/i.test(path);
      const existing = state.mapLayerMeta.get(path);

      if (isRaster) {
        const st = getSmartLayerStyle(path, "Raster", idx);
        const cmap = st.cmap || "viridis";
        if (existing && existing.cmap === cmap && state.map.getSource(existing.srcId)) {
          applyLayerVisibilityFast(path, visible);
          applyLayerPaintFast(path);
          continue;
        }
        // 色带变更时移除旧栅格源
        if (existing) {
          for (const id of existing.layerIds) if (state.map.getLayer(id)) state.map.removeLayer(id);
          if (state.map.getSource(existing.srcId)) state.map.removeSource(existing.srcId);
          state.mapLayerMeta.delete(path);
        }
        const cacheKey = `${path}::${cmap}`;
        let ov = state.rasterOverlayCache.get(cacheKey);
        if (!ov) {
          ov = await api("/api/map/raster", { method: "POST", body: JSON.stringify({ path, cmap }) });
          state.rasterOverlayCache.set(cacheKey, ov);
        }
        state.rasterBoundsCache.set(path, ov.coordinates);
        if (state.map.getSource(srcId)) state.map.removeSource(srcId);
        if (ov.tile_url) {
          state.map.addSource(srcId, {
            type: "raster",
            tiles: [`${location.origin}${ov.tile_url}`],
            tileSize: 256,
            bounds: ov.bounds || undefined,
            minzoom: 0,
            maxzoom: 17,
          });
        } else {
          state.map.addSource(srcId, { type: "image", url: ov.image_url, coordinates: ov.coordinates });
        }
        const lyrId = `terails_lyr_ras_${key}`;
        state.map.addLayer({
          id: lyrId,
          type: "raster",
          source: srcId,
          layout: { visibility: visStr },
          paint: {
            "raster-opacity": st.alpha,
            "raster-resampling": ov.is_discrete_lv ? "nearest" : "linear",
            "raster-fade-duration": 0,
          },
        });
        state.mapLayerMeta.set(path, { srcId, layerIds: [lyrId], kind: "raster", cmap });
        addedAny = true;
        continue;
      }

      if (existing && state.map.getSource(existing.srcId)) {
        applyLayerVisibilityFast(path, visible);
        applyLayerPaintFast(path);
        continue;
      }

      let gj = state.geojsonCache.get(path);
      if (!gj) {
        gj = await api("/api/map/geojson", { method: "POST", body: JSON.stringify({ path }) });
        state.geojsonCache.set(path, gj);
      }
      const firstType = gj.features?.[0]?.geometry?.type || meta?.geom_type || "";
      const st = getSmartLayerStyle(path, firstType, idx);
      if (state.map.getSource(srcId)) state.map.removeSource(srcId);
      state.map.addSource(srcId, { type: "geojson", data: gj });

      if (firstType.includes("Polygon")) {
        const fillId = `terails_lyr_fill_${key}`;
        const lineId = `terails_lyr_line_${key}`;
        state.map.addLayer({
          id: fillId,
          type: "fill",
          source: srcId,
          layout: { visibility: visStr },
          paint: { "fill-color": st.color, "fill-opacity": st.alpha },
        });
        state.map.addLayer({
          id: lineId,
          type: "line",
          source: srcId,
          layout: { visibility: visStr },
          paint: {
            "line-color": st.color,
            "line-width": st.isBoundary ? 1.6 : 1.1,
            "line-opacity": st.isBoundary ? 0.92 : 0.85,
          },
        });
        state.mapLayerMeta.set(path, { srcId, layerIds: [fillId, lineId], kind: "polygon", cmap: "" });
      } else if (firstType.includes("Line")) {
        const lineId = `terails_lyr_line_${key}`;
        state.map.addLayer({
          id: lineId,
          type: "line",
          source: srcId,
          layout: { visibility: visStr },
          paint: { "line-color": st.color, "line-width": 0.95, "line-opacity": st.alpha },
        });
        state.mapLayerMeta.set(path, { srcId, layerIds: [lineId], kind: "line", cmap: "" });
      } else {
        const ptId = `terails_lyr_pt_${key}`;
        const featCount = gj.features?.length || 0;
        const isDense = featCount > 300;
        state.map.addLayer({
          id: ptId,
          type: "circle",
          source: srcId,
          layout: { visibility: visStr },
          paint: {
            "circle-radius": isDense ? 2.6 : 4.8,
            "circle-color": st.color,
            "circle-opacity": st.alpha,
            "circle-stroke-color": isDense ? "rgba(15,23,42,0.55)" : "#ffffff",
            "circle-stroke-width": isDense ? 0.5 : 1.1,
          },
        });
        state.mapLayerMeta.set(path, { srcId, layerIds: [ptId], kind: "point", cmap: "" });
      }
      addedAny = true;
    } catch (_) {}
  }

  // 3. 按 activeOrder 从底到顶统一图层堆叠顺序
  for (const p of state.activeOrder) {
    const rec = state.mapLayerMeta.get(p);
    if (!rec) continue;
    for (const id of rec.layerIds) {
      if (state.map.getLayer(id)) state.map.moveLayer(id);
    }
  }

  if (fitBounds && addedAny) fitMapToLoadedLayers();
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

let _saveSessTimer = null;

function scheduleSaveSession() {
  clearTimeout(_saveSessTimer);
  _saveSessTimer = setTimeout(async () => {
    try {
      const stylesObj = {};
      for (const [k, v] of state.layerStyles.entries()) stylesObj[k] = v;
      await api("/api/session/save", {
        method: "POST",
        body: JSON.stringify({
          workspace: state.workspace?.root || "",
          active_order: state.activeOrder,
          hidden_paths: [...state.hiddenPaths],
          layer_styles: stylesObj,
          produced_items: state.producedItems.slice(0, 40),
          pub_gallery: state.pubGallery.slice(-12),
        }),
      });
    } catch (_) {}
  }, 400);
}

async function addLayerFilesFromDialog() {
  if (!window.pywebview?.api?.pick_files) {
    setStatus("请在桌面端点击「+ 添加图层」或直接输入目录路径打开");
    return;
  }
  const files = await window.pywebview.api.pick_files();
  if (!files || !files.length) return;
  let added = 0;
  for (const fp of files) {
    registerProducedLayer(fp, "");
    added += 1;
  }
  if (added > 0) {
    switchExplorerSubTab("active");
    await syncMapLayers({ fitBounds: true });
    scheduleSaveSession();
    setStatus(`已跨目录添加 ${added} 个图层至工作画布`);
  }
}

async function loadWorkspace(folder) {
  setStatus("正在静默扫描工作区（含 .gdb 展开）...");
  try {
    const prevRoot = state.workspace?.root || "";
    const data = await api("/api/workspace/scan", { method: "POST", body: JSON.stringify({ folder }) });
    state.workspace = data;
    refreshCollabState();
    if (prevRoot && prevRoot !== data.root) {
      state.producedItems = [];
      state.pubGallery = [];
      state.activePubIdx = -1;
    }
    state.checkedPaths.clear();
    state.activeOrder = [];
    state.hiddenPaths.clear();
    $("folderInput").value = data.root;
    $("workspaceBadge").textContent = data.root;
    $("sbCrs").textContent = data.crs_list.length ? `CRS: ${data.crs_list[0]}` : "CRS: —";

    // 优先恢复该工作区上次保存的会话（含跨目录分析产出、工作图层、符号与出版图队列）
    let restored = false;
    try {
      const sres = await api(`/api/session/load?workspace=${encodeURIComponent(data.root)}`);
      if (sres.found && sres.session) {
        const ss = sres.session;
        if (Array.isArray(ss.produced_items) && ss.produced_items.length) {
          state.producedItems = ss.produced_items;
        }
        if (ss.layer_styles && typeof ss.layer_styles === "object") {
          for (const [k, v] of Object.entries(ss.layer_styles)) state.layerStyles.set(k, v);
        }
        if (Array.isArray(ss.active_order) && ss.active_order.length) {
          ss.active_order.forEach((p) => addActiveLayer(p, false));
          (ss.hidden_paths || []).forEach((p) => state.hiddenPaths.add(p));
          restored = true;
        }
        if (Array.isArray(ss.pub_gallery) && ss.pub_gallery.length) {
          const seenTitles = new Map();
          ss.pub_gallery.forEach((rawItem) => {
            const fixed = healPubGalleryItem(rawItem);
            const k = String(fixed.title || "").trim() || `__idx_${seenTitles.size}`;
            seenTitles.set(k, fixed);
          });
          state.pubGallery = Array.from(seenTitles.values());
          showPubGalleryAt(state.pubGallery.length - 1);
        }
      }
    } catch (_) {}

    if (!restored) {
      data.items
        .filter((i) => i.kind === "vector" && !isInternalTableName(i.name) && !/(格网|grid|fishnet)/i.test(i.name))
        .slice(0, 3)
        .forEach((v) => addActiveLayer(v.path, true));
    }

    renderActiveLayers();
    renderLayerTree();
    renderLayerStyleEditor();
    renderPanelAssignSelectors();
    if (state.currentQgisSchema) renderQgisParamForm(state.currentQgisSchema);
    await syncMapLayers({ fitBounds: true });
    refreshPipelineView();
    setStatus(restored ? `已恢复上次工作台会话（${state.activeOrder.length} 个工作图层 · ${state.producedItems.length} 项产出）` : `已加载 ${data.count} 项空间数据`);
  } catch (err) {
    setStatus(`扫描失败: ${err.message}`);
  }
}

const RAMP_GRADIENTS = {
  dual_eval_lv: "linear-gradient(90deg,#1a9850,#91cf60,#fee08b,#fc8d59,#d73027)",
  water_cap_lv: "linear-gradient(90deg,#2166ac,#67a9cf,#f7f5bc,#f4a582,#b2182b)",
  terrain: "linear-gradient(90deg,#3b82f6,#4ade80,#eab308,#92400e)",
  YlOrRd: "linear-gradient(90deg,#fef08a,#fb923c,#dc2626)",
  RdYlGn: "linear-gradient(90deg,#dc2626,#facc15,#16a34a)",
  viridis: "linear-gradient(90deg,#440154,#21918c,#fde725)",
  tab10: "linear-gradient(90deg,#1f77b4,#ff7f0e,#2ca02c,#d62728)",
};

function switchExplorerSubTab(tab) {
  state.explorerSubTab = tab === "catalog" ? "catalog" : "active";
  const isAct = state.explorerSubTab === "active";
  $("subTabActive")?.classList.toggle("active", isAct);
  $("subTabCatalog")?.classList.toggle("active", !isAct);
  if ($("activeLayersSection")) $("activeLayersSection").hidden = !isAct;
  if ($("catalogSection")) $("catalogSection").hidden = isAct;
}

function renderActiveLayers() {
  const box = $("activeLayersList");
  const countEl = $("activeLayerCount");
  if (!box) return;
  if (countEl) countEl.textContent = String(state.activeOrder.length);
  if (!state.activeOrder.length) {
    box.innerHTML = `<div class="empty-tip" style="padding:14px 8px;">暂无工作图层，切至「项目文件」点击条目即可一键叠加。</div>`;
    return;
  }

  // 列表顶部展示最上层绘制的图层（即 activeOrder 逆序）
  const displayList = [...state.activeOrder].reverse();
  box.innerHTML = displayList
    .map((p, dispIdx) => {
      const orderIdx = state.activeOrder.length - 1 - dispIdx;
      const meta = getLayerMeta(p);
      const isRaster = /\.(tif|tiff|img)$/i.test(p) || meta?.kind === "raster";
      const st = getSmartLayerStyle(p, meta?.geom_type || "", orderIdx);
      const visible = !state.hiddenPaths.has(p);
      const expanded = state.expandedLayerPath === p;
      const shortName = st.label || meta?.name || p.split(/[\\/]/).pop();
      const rampBg = RAMP_GRADIENTS[st.cmap] || RAMP_GRADIENTS.viridis;
      const symbolEl = isRaster
        ? `<span class="ramp-pill act-toggle-drawer" data-path="${escapeHtml(p)}" style="background:${rampBg}" title="点击展开符号设置"></span>`
        : `<input type="color" class="active-swatch act-color" data-path="${escapeHtml(p)}" value="${escapeHtml(st.color)}" title="调整图层颜色" />`;
      return `
        <div class="active-card ${visible ? "" : "is-hidden"} ${expanded ? "is-expanded" : ""}" data-path="${escapeHtml(p)}">
          <div class="active-row-top">
            <input type="checkbox" class="act-vis" data-path="${escapeHtml(p)}" ${visible ? "checked" : ""} title="显示/隐藏" />
            ${symbolEl}
            <span class="tree-name act-name act-toggle-drawer" data-path="${escapeHtml(p)}" title="${escapeHtml(p)}">${escapeHtml(shortName)}</span>
            <button class="mini-icon-btn act-toggle-drawer" data-path="${escapeHtml(p)}" title="展开/收起样式与调序">${expanded ? "▴" : "▾"}</button>
            <button class="mini-icon-btn act-rm" data-path="${escapeHtml(p)}" title="移出工作图层">×</button>
          </div>
          ${
            expanded
              ? `<div class="active-drawer">
                  <div class="active-row-ctrl">
                    <span>透明</span>
                    <input type="range" class="active-alpha act-alpha" data-path="${escapeHtml(p)}" min="0.04" max="1" step="0.02" value="${st.alpha}" />
                    <span class="mono-dim alpha-val">${Math.round(st.alpha * 100)}%</span>
                  </div>
                  ${
                    isRaster
                      ? `<div class="active-row-ctrl">
                          <span>符号</span>
                          <select class="act-cmap" data-path="${escapeHtml(p)}" style="flex:1;padding:2px 6px;font-size:11px;">
                            <option value="dual_eval_lv" ${st.cmap === "dual_eval_lv" ? "selected" : ""}>双评价五级 (绿-红)</option>
                            <option value="water_cap_lv" ${st.cmap === "water_cap_lv" ? "selected" : ""}>水容量五级 (蓝-红)</option>
                            <option value="terrain" ${st.cmap === "terrain" ? "selected" : ""}>地形高程</option>
                            <option value="YlOrRd" ${st.cmap === "YlOrRd" ? "selected" : ""}>暖红强度</option>
                            <option value="RdYlGn" ${st.cmap === "RdYlGn" ? "selected" : ""}>生态绿红</option>
                            <option value="viridis" ${st.cmap === "viridis" ? "selected" : ""}>翠紫连续</option>
                            <option value="tab10" ${st.cmap === "tab10" ? "selected" : ""}>离散分类</option>
                          </select>
                        </div>`
                      : ""
                  }
                  <div class="active-row-actions">
                    <div class="row-gap">
                      <button class="btn-outline-xs act-up" data-path="${escapeHtml(p)}">↑ 上移</button>
                      <button class="btn-outline-xs act-down" data-path="${escapeHtml(p)}">↓ 下移</button>
                    </div>
                    ${isRaster ? `<span class="tree-tag kind-badge-ras">栅格</span>` : `<button class="btn-outline-xs act-open-tbl" data-path="${escapeHtml(p)}">属性表</button>`}
                  </div>
                </div>`
              : ""
          }
        </div>`;
    })
    .join("");

  box.querySelectorAll(".act-toggle-drawer").forEach((el) => {
    el.addEventListener("click", () => {
      const p = el.getAttribute("data-path");
      state.expandedLayerPath = state.expandedLayerPath === p ? "" : p;
      renderActiveLayers();
    });
  });
  box.querySelectorAll(".act-vis").forEach((el) => {
    el.addEventListener("change", () => {
      const p = el.getAttribute("data-path");
      const card = el.closest(".active-card");
      if (el.checked) state.hiddenPaths.delete(p);
      else state.hiddenPaths.add(p);
      if (card) card.classList.toggle("is-hidden", !el.checked);
      if (!applyLayerVisibilityFast(p, el.checked)) syncMapLayers({ fitBounds: false });
    });
  });
  box.querySelectorAll(".act-color").forEach((el) => {
    el.addEventListener("input", () => {
      const p = el.getAttribute("data-path");
      const cur = state.layerStyles.get(p) || {};
      cur.color = el.value;
      state.layerStyles.set(p, cur);
      if (!applyLayerPaintFast(p)) syncMapLayers({ fitBounds: false });
    });
    el.addEventListener("change", () => renderLayerStyleEditor());
  });
  box.querySelectorAll(".act-alpha").forEach((el) => {
    el.addEventListener("input", () => {
      const p = el.getAttribute("data-path");
      const val = Number(el.value);
      const cur = state.layerStyles.get(p) || {};
      cur.alpha = val;
      state.layerStyles.set(p, cur);
      const valEl = el.parentElement?.querySelector(".alpha-val");
      if (valEl) valEl.textContent = `${Math.round(val * 100)}%`;
      if (!applyLayerPaintFast(p)) syncMapLayers({ fitBounds: false });
    });
  });
  box.querySelectorAll(".act-cmap").forEach((el) => {
    el.addEventListener("change", () => {
      const p = el.getAttribute("data-path");
      const cur = state.layerStyles.get(p) || {};
      cur.cmap = el.value;
      state.layerStyles.set(p, cur);
      renderActiveLayers();
      syncMapLayers({ fitBounds: false });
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
      const p = el.getAttribute("data-path");
      if (state.expandedLayerPath === p) state.expandedLayerPath = "";
      removeActiveLayer(p);
      renderActiveLayers();
      renderLayerTree();
      renderLayerStyleEditor();
      syncMapLayers({ fitBounds: false });
    });
  });
  box.querySelectorAll(".act-open-tbl").forEach((el) => {
    el.addEventListener("click", () => openTable(el.getAttribute("data-path")));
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

  const totalCat = outItems.length + baseItems.length;
  if ($("catalogFileCount")) $("catalogFileCount").textContent = String(totalCat);

  const groups = [
    { key: "produced", label: "分析产出文件", list: outItems },
    { key: "vector", label: "矢量数据", list: mainVectors },
    { key: "raster", label: "栅格与 DEM", list: mainRasters },
    { key: "table", label: "表格与点位", list: mainTables },
    { key: "internal", label: "系统内部表 (GDB)", list: internalItems },
    { key: "other", label: "工程与文档", list: otherItems },
  ]
    .filter((g) => g.list.length > 0)
    .map((g) => ({ ...g, open: Boolean(filter) || state.openTreeGroups.has(g.key) }));

  if (!groups.length) {
    box.innerHTML = `<div class="empty-tip">未匹配到项目文件。</div>`;
    return;
  }

  box.innerHTML = groups
    .map(
      (g) => `
      <details class="tree-group" data-gkey="${g.key}" ${g.open ? "open" : ""}>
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

  box.querySelectorAll("details.tree-group").forEach((det) => {
    det.addEventListener("toggle", () => {
      const k = det.getAttribute("data-gkey");
      if (!k) return;
      if (det.open) state.openTreeGroups.add(k);
      else state.openTreeGroups.delete(k);
    });
  });
  box.querySelectorAll(".cat-add-btn").forEach((btn) => {
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const p = btn.getAttribute("data-path");
      if (state.activeOrder.includes(p)) removeActiveLayer(p);
      else addActiveLayer(p, true);
      renderActiveLayers();
      renderLayerTree();
      renderLayerStyleEditor();
      renderPanelAssignSelectors();
      syncMapLayers();
      scheduleSaveSession();
    });
  });
  /* 只有一处监听：矢量/栅格行点一次只做加入或移出工作图层，表格行才开属性表。
     历史 bug：这里原本叠了两段 .tree-row 监听，点矢量行会先加入图层再弹属性表。 */
  box.querySelectorAll(".tree-row").forEach((row) => {
    row.addEventListener("click", () => {
      const p = row.getAttribute("data-path");
      const kind = row.getAttribute("data-kind");
      if (!p) return;
      if (kind === "vector" || kind === "raster") {
        if (state.activeOrder.includes(p)) removeActiveLayer(p);
        else addActiveLayer(p, true);
        renderActiveLayers();
        renderLayerTree();
        renderLayerStyleEditor();
        renderPanelAssignSelectors();
        syncMapLayers();
        scheduleSaveSession();
      } else if (kind === "table") {
        openTable(p);
      }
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
  if (typeof forceOpen === "boolean") {
    setBottomDockState(forceOpen, "table");
    return;
  }
  if (state.bottomDockOpen && state.bottomDockTab === "table") {
    setBottomDockState(false);
  } else {
    setBottomDockState(true, "table");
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
  a.download = `${(td.name || "terails_table").replace(/[^\w\u4e00-\u9fa5-]/g, "_")}.csv`;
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

function updateGateBadge(waiting) {
  const pill = $("decisionGateBadge");
  const ban = $("decisionBanner");
  if (pill) {
    pill.textContent = waiting ? "● Agent 等待确认" : "○ Agent 空闲";
    pill.className = `gate-pill ${waiting ? "waiting" : "idle"}`;
  }
  if (ban) ban.classList.toggle("waiting-agent", Boolean(waiting));
}

function renderPanelAssignSelectors() {
  const box = $("pubPanelAssignBox");
  const mode = $("pubLayoutMode")?.value || "1x1";
  if (!box) return;
  if (mode === "1x1") {
    box.hidden = true;
    box.innerHTML = "";
    state.panelPaths = [];
    return;
  }
  const n = mode === "1x2" ? 2 : 4;
  const tags = ["(a)", "(b)", "(c)", "(d)"];
  const candidates = state.activeOrder.map((p) => ({
    path: p,
    name: getLayerMeta(p)?.name || p.split(/[\\/]/).pop(),
  }));
  box.hidden = false;
  box.innerHTML = Array.from({ length: n }, (_, i) => {
    const curVal = state.panelPaths[i] || candidates[i]?.path || "";
    const opts = `<option value="">自动分配</option>` + candidates
      .map((c) => `<option value="${escapeHtml(c.path)}" ${c.path === curVal ? "selected" : ""}>${escapeHtml(c.name)}</option>`)
      .join("");
    return `<div class="panel-assign-row"><span>子图 ${tags[i]}</span><select class="panel-sel" data-pidx="${i}">${opts}</select></div>`;
  }).join("");
  box.querySelectorAll(".panel-sel").forEach((sel) => {
    sel.addEventListener("change", () => {
      const idx = Number(sel.getAttribute("data-pidx"));
      state.panelPaths[idx] = sel.value;
    });
  });
}

function inspectDecisionRecord(rec) {
  if (!rec) return;
  state.selectedDecisionRecord = rec;
  state.lastCompiledPrompt = rec.compiled_prompt || "";
  if ($("decisionCardHead")) {
    const stTxt = rec.status === "consumed" ? "✓ 已消费" : "● 待执行";
    $("decisionCardHead").textContent = `${rec.keyword || "决策记忆"} · ${stTxt}`;
  }
  if ($("decisionStatus")) {
    const notePart = rec.notes ? `【补充信息】\n${rec.notes}\n\n` : "";
    $("decisionStatus").textContent = `${notePart}${rec.compiled_prompt || ""}`;
  }
  if ($("btnCopyDecisionPrompt")) $("btnCopyDecisionPrompt").hidden = !state.lastCompiledPrompt;
  if ($("btnReuseDecisionNotes")) $("btnReuseDecisionNotes").hidden = false;
  renderDecisionHistory(state.decisionHistory);
}

function renderDecisionHistory(history = []) {
  const box = $("decisionHistoryList");
  if (!box) return;
  if (!history.length) {
    box.innerHTML = `<div class="empty-tip" style="padding:8px;">暂无决策记忆，提交后将自动以关键词 .md 归档。</div>`;
    return;
  }
  const activeId = state.selectedDecisionRecord?.id || "";
  box.innerHTML = history
    .slice(0, 12)
    .map((h) => {
      const consumed = h.status === "consumed";
      const stHtml = consumed ? `<span class="dec-st-ok">✓ 已消费</span>` : `<span class="dec-st-wait">● 待执行</span>`;
      const kw = h.keyword || "出图决策";
      const sub = `${(h.created_at || "").slice(5, 16)} · ${h.layout_mode || "1x1"}${h.generate_aprx ? " + .aprx" : ""}`;
      return `
        <div class="dec-hist-item ${h.id === activeId ? "active" : ""}" data-did="${escapeHtml(h.id)}" title="${escapeHtml(h.file_path || h.notes || kw)}">
          <div class="dec-hist-main">
            <span class="dec-hist-kw">${escapeHtml(kw)}</span>
            <span class="dec-hist-sub">${escapeHtml(sub)}</span>
          </div>
          ${stHtml}
          <button class="mini-icon-btn dec-del-btn" data-did="${escapeHtml(h.id)}" title="删除该条记忆及其 .md 文件">×</button>
        </div>`;
    })
    .join("");

  box.querySelectorAll(".dec-hist-item").forEach((row) => {
    row.addEventListener("click", () => {
      const did = row.getAttribute("data-did");
      const found = state.decisionHistory.find((x) => x.id === did);
      if (found) inspectDecisionRecord(found);
    });
  });
  box.querySelectorAll(".dec-del-btn").forEach((btn) => {
    btn.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      const did = btn.getAttribute("data-did");
      try {
        const res = await api(`/api/decision/${encodeURIComponent(did)}`, { method: "DELETE" });
        state.decisionHistory = res.history || [];
        if (state.selectedDecisionRecord?.id === did) {
          state.selectedDecisionRecord = null;
          state.lastCompiledPrompt = "";
          if ($("decisionCardHead")) $("decisionCardHead").textContent = "已删除该条记忆";
          if ($("decisionStatus")) $("decisionStatus").textContent = "已同步从磁盘删除对应 .md 文件。";
          if ($("btnCopyDecisionPrompt")) $("btnCopyDecisionPrompt").hidden = true;
          if ($("btnReuseDecisionNotes")) $("btnReuseDecisionNotes").hidden = true;
        }
        renderDecisionHistory(state.decisionHistory);
        setStatus("已删除该决策记忆及 .md 文件");
      } catch (err) {
        setStatus(`删除失败: ${err.message}`);
      }
    });
  });
}

async function refreshDecisionState() {
  try {
    const res = await api("/api/decision/latest");
    updateGateBadge(Boolean(res.has_pending_gate));
    if (res.decisions_dir) state.decisionsDir = res.decisions_dir;
    if (res.has_pending_gate && res.pending_gate_ids?.length) {
      state.pendingDecisionId = res.pending_gate_ids[0];
    }
    if (Array.isArray(res.history)) {
      state.decisionHistory = res.history;
      renderDecisionHistory(res.history);
    }
  } catch (_) {}
}

function getActivePubItem() {
  return state.activePubIdx >= 0 ? state.pubGallery[state.activePubIdx] || null : null;
}

function setLightboxZoom(nextZoom) {
  const z = Math.max(0.5, Math.min(4.0, Number(nextZoom) || 1));
  state.lightboxZoom = z;
  const img = $("lbImg");
  if (img) img.style.transform = `scale(${z})`;
  if ($("lbZoomBadge")) $("lbZoomBadge").textContent = `${Math.round(z * 100)}%`;
}

function openPubLightbox(src, title = "") {
  const lb = $("pubLightbox");
  const img = $("lbImg");
  if (!lb || !img || !src) return;
  img.src = src;
  img.alt = title || "高清放大预览";
  setLightboxZoom(1);
  lb.hidden = false;
}

function closePubLightbox() {
  const lb = $("pubLightbox");
  if (lb) lb.hidden = true;
}

async function runAutoLayoutAnalysis() {
  const layers = state.activeOrder.filter((p) => !state.hiddenPaths.has(p));
  if (!layers.length) {
    setStatus("请先加入至少一个工作图层后再执行智能避让排版");
    return;
  }
  showAgentTelemetry("✨ 正在构建 16×16 空间占用网格并计算数据质心...", 6500);
  try {
    const res = await api("/api/map/layout-analysis", {
      method: "POST",
      body: JSON.stringify({ layer_paths: layers }),
    });
    const rec = res.recommended || {};
    if (rec.legend_xy) state.cartoCoords.legend = rec.legend_xy;
    if (rec.north_xy) state.cartoCoords.north = rec.north_xy;
    if (rec.scale_xy) state.cartoCoords.scale = rec.scale_xy;
    showAgentTelemetry(`✨ 智能避让完成：${res.note || ""}`, 7000);
    await renderPublicationMap(false, true);
  } catch (err) {
    setStatus(`智能排版失败: ${err.message}`);
  }
}

function healPubGalleryItem(item) {
  const next = { ...(item || {}) };
  const pngPath = String(next.pngPath || next.png_path || next.preview_png || "").trim();
  let url = String(next.previewUrl || next.preview_url || "").trim();
  if (pngPath && (!url || url.startsWith("/api/files/raw") || /\?t=/.test(url.split("?")[1] || ""))) {
    url = `/api/map/preview-file?path=${encodeURIComponent(pngPath)}&t=${Date.now()}`;
  }
  next.pngPath = pngPath;
  next.previewUrl = url;
  return next;
}

function showPubGalleryAt(idx) {
  const item = state.pubGallery[idx];
  if (!item) return;
  state.activePubIdx = idx;
  const img = $("pubMapImg");
  img.onerror = () => {
    if (img.dataset.fallbackTried === "1" || !item.pngPath) return;
    img.dataset.fallbackTried = "1";
    item.previewUrl = `/api/map/preview-file?path=${encodeURIComponent(item.pngPath)}&t=${Date.now()}`;
    img.src = item.previewUrl;
  };
  img.dataset.fallbackTried = "0";
  img.src = item.previewUrl;
  img.hidden = false;
  $("pubEmpty").hidden = true;
  if ($("pubBarTitle")) {
    $("pubBarTitle").textContent = `${item.title || "科研专题图"} · ${item.layoutMode || "1x1"}（点击图幅全屏放大）`;
  }
  if ($("btnZoomPub")) $("btnZoomPub").hidden = false;
  const pngPath = item.pngPath || (item.pdf ? item.pdf.replace(/\.pdf$/i, ".png") : "");
  if ($("btnOpenPubPng")) $("btnOpenPubPng").hidden = !pngPath;
  if ($("btnOpenPubPdf")) $("btnOpenPubPdf").hidden = !item.pdf;
  if ($("btnOpenPubDirTop")) $("btnOpenPubDirTop").hidden = !(item.pdf || pngPath);
  if (item.pdf || pngPath) {
    state.lastPubPdf = item.pdf || pngPath;
    if ($("btnOpenPubDir")) $("btnOpenPubDir").hidden = false;
  }
  renderPubGallery();
}

function resetPubStageEmpty() {
  state.activePubIdx = -1;
  const img = $("pubMapImg");
  if (img) {
    img.hidden = true;
    img.removeAttribute("src");
  }
  if ($("pubEmpty")) $("pubEmpty").hidden = false;
  if ($("pubBarTitle")) $("pubBarTitle").textContent = "点击图幅全屏放大";
  ["btnZoomPub", "btnOpenPubPng", "btnOpenPubPdf", "btnOpenPubDirTop"].forEach((id) => {
    if ($(id)) $(id).hidden = true;
  });
}

function pushPubGalleryItem(item) {
  const healed = healPubGalleryItem(item);
  const keyTitle = String(healed?.title || "").trim();
  const existIdx = keyTitle
    ? state.pubGallery.findIndex((x) => String(x?.title || "").trim() === keyTitle)
    : -1;
  if (existIdx >= 0) {
    state.pubGallery[existIdx] = { ...state.pubGallery[existIdx], ...healed };
    showPubGalleryAt(existIdx);
  } else {
    state.pubGallery.push(healed);
    if (state.pubGallery.length > 12) state.pubGallery.shift();
    showPubGalleryAt(state.pubGallery.length - 1);
  }
  scheduleSaveSession();
}

function removePubGalleryAt(idx) {
  if (idx < 0 || idx >= state.pubGallery.length) return;
  state.pubGallery.splice(idx, 1);
  if (!state.pubGallery.length) {
    resetPubStageEmpty();
    renderPubGallery();
  } else {
    const nextIdx = Math.min(idx, state.pubGallery.length - 1);
    showPubGalleryAt(nextIdx);
  }
  scheduleSaveSession();
}

function clearPubGallery() {
  state.pubGallery = [];
  resetPubStageEmpty();
  renderPubGallery();
  scheduleSaveSession();
}

function renderPubGallery() {
  const wrap = $("pubGalleryWrap");
  const box = $("pubGallery");
  const cnt = $("pubGalleryCount");
  if (!box) return;
  if (!state.pubGallery.length) {
    if (wrap) wrap.hidden = true;
    box.hidden = true;
    box.innerHTML = "";
    return;
  }
  if (wrap) wrap.hidden = false;
  box.hidden = false;
  if (cnt) cnt.textContent = `出图记录 · ${state.pubGallery.length}`;
  box.innerHTML = state.pubGallery
    .map(
      (it, idx) => `
      <div class="pub-thumb ${idx === state.activePubIdx ? "active" : ""}" data-idx="${idx}" title="${escapeHtml(it.title)}">
        <img src="${escapeHtml(it.previewUrl)}" alt="" />
        <div class="pub-thumb-meta">
          <span>图${idx + 1} · ${escapeHtml(it.layoutMode || "1x1")}</span>
          <span class="mono-dim">${escapeHtml(it.title)}</span>
        </div>
        <button class="pub-thumb-close" type="button" data-close-idx="${idx}" title="移除此图记录">×</button>
      </div>`
    )
    .join("");
  box.querySelectorAll(".pub-thumb").forEach((el) => {
    el.addEventListener("click", () => showPubGalleryAt(Number(el.getAttribute("data-idx"))));
  });
  box.querySelectorAll(".pub-thumb-close").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      removePubGalleryAt(Number(btn.getAttribute("data-close-idx")));
    });
  });
}

async function submitDeliveryDecision() {
  const layers = state.activeOrder
    .filter((p) => !state.hiddenPaths.has(p))
    .map((p, idx) => {
      const meta = getLayerMeta(p);
      const st = getSmartLayerStyle(p, meta?.geom_type || "", idx);
      return { path: p, label: st.label || meta?.name || "", color: st.color, cmap: st.cmap, alpha: st.alpha };
    });
  const titleVal = $("mapTitle")?.value?.trim() || "研究区空间分布专题图";
  const panelPaths = ($("pubLayoutMode")?.value || "1x1") === "1x1"
    ? []
    : Array.from(document.querySelectorAll("#pubPanelAssignBox .panel-sel")).map((s) => s.value).filter(Boolean);

  const payload = {
    decision_id: state.pendingDecisionId || "",
    stage: "publication_delivery",
    workspace: state.workspace?.root || "",
    layout_mode: $("pubLayoutMode")?.value || "1x1",
    preset_id: $("mapPreset")?.value || "nature_double",
    export_dpi: Number($("mapDpi")?.value) || 600,
    title: titleVal,
    subtitle: $("mapSubtitle")?.value?.trim() || "",
    panel_paths: panelPaths,
    generate_aprx: Boolean($("chkGenAprx")?.checked),
    notes: $("pubAgentNotes")?.value?.trim() || "",
    layers,
  };
  try {
    const res = await api("/api/decision/submit", { method: "POST", body: JSON.stringify(payload) });
    state.pendingDecisionId = "";
    state.lastCompiledPrompt = res.compiled_prompt || "";
    updateGateBadge(false);
    if ($("decisionSub")) {
      $("decisionSub").textContent = res.woke_agent ? "✓ 已直接唤醒 Agent 继续执行" : "✓ 决策单已入队并复制到剪贴板";
    }
    if (!res.woke_agent && navigator.clipboard && state.lastCompiledPrompt) {
      try {
        await navigator.clipboard.writeText(state.lastCompiledPrompt);
      } catch (_) {}
    }
    if (res.decisions_dir) state.decisionsDir = res.decisions_dir;
    if (Array.isArray(res.history)) {
      state.decisionHistory = res.history;
    }
    if (res.decision) {
      inspectDecisionRecord(res.decision);
    }
    scheduleSaveSession();
    setStatus(res.woke_agent ? "已唤醒 Agent 按确认配置执行" : "交付决策已入队并复制");
  } catch (err) {
    if ($("decisionStatus")) $("decisionStatus").textContent = `✕ 提交失败: ${err.message}`;
  }
}

let _liveCartoTimer = null;

function scheduleLiveCartoPreview() {
  if (!$("chkLiveCarto")?.checked) return;
  if (!state.activeOrder.some((p) => !state.hiddenPaths.has(p))) return;
  clearTimeout(_liveCartoTimer);
  _liveCartoTimer = setTimeout(() => {
    renderPublicationMap(false, true);
  }, 320);
}

async function renderPublicationMap(alsoBuildAprx = false, fastPreview = false) {
  const layers = state.activeOrder
    .filter((p) => !state.hiddenPaths.has(p))
    .map((p, idx) => {
      const meta = getLayerMeta(p);
      const st = getSmartLayerStyle(p, meta?.geom_type || "", idx);
      return { path: p, label: st.label || "", color: st.color || "", cmap: st.cmap || "", alpha: st.alpha, label_field: st.label_field || "", visible: true };
    });
  if (!layers.length) {
    if (!fastPreview) setStatus("请先在左侧「工作图层」中加入至少一个图层");
    return;
  }
  switchTopTab("publication");
  const layoutMode = $("pubLayoutMode")?.value || "1x1";
  const titleVal = $("mapTitle")?.value?.trim() || "研究区空间分布专题图";
  const panelPaths = layoutMode === "1x1"
    ? []
    : Array.from(document.querySelectorAll("#pubPanelAssignBox .panel-sel")).map((s) => s.value).filter(Boolean);

  setStatus(fastPreview ? "正在实时刷新科研排版预览..." : `正在生成 600 DPI 科研出版图（${layoutMode}）...`);
  setPubRendering(true);
  try {
    const res = await api("/api/map/render", {
      method: "POST",
      body: JSON.stringify({
        title: titleVal,
        subtitle: $("mapSubtitle")?.value?.trim() || "",
        preset_id: $("mapPreset")?.value || "nature_double",
        palette_id: $("mapPalette")?.value || "eco_atlas",
        layout_mode: layoutMode,
        panel_paths: panelPaths,
        layers,
        show_graticule: Boolean($("optGraticule")?.checked),
        show_north_arrow: Boolean($("optNorth")?.checked),
        show_scalebar: Boolean($("optScale")?.checked),
        show_legend: Boolean($("optLegend")?.checked),
        export_dpi: Number($("mapDpi")?.value) || 600,
        journal_style: $("mapJournalStyle")?.value || "nature_minimal",
        graticule_mode: $("mapGraticuleMode")?.value || "lonlat_ticks",
        graticule_density: Number($("mapGraticuleDensity")?.value) || 4,
        legend_loc: "inside_br",
        north_style: $("mapNorthStyle")?.value || "classic_swallow",
        north_loc: "tr",
        scale_style: $("mapScaleStyle")?.value || "alternating",
        scale_loc: "bl",
        legend_xy: state.cartoCoords.legend || null,
        north_xy: state.cartoCoords.north || null,
        scale_xy: state.cartoCoords.scale || null,
        fast_preview: Boolean(fastPreview),
      }),
    });
    const previewUrl = `${res.preview_url}?t=${Date.now()}`;
    if (fastPreview) {
      const img = $("pubMapImg");
      if (img) {
        img.classList.remove("fresh-in");
        img.src = previewUrl;
        img.hidden = false;
        void img.offsetWidth;
        img.classList.add("fresh-in");
      }
      if ($("pubEmpty")) $("pubEmpty").hidden = true;
      if ($("pubBarTitle")) $("pubBarTitle").textContent = `${titleVal} · 实时预览（满意后点「出 600DPI」保存终稿）`;
      if ($("btnZoomPub")) $("btnZoomPub").hidden = false;
      if (state.activePubIdx >= 0 && state.pubGallery[state.activePubIdx]) {
        state.pubGallery[state.activePubIdx].previewUrl = previewUrl;
        state.pubGallery[state.activePubIdx].pngPath = res.preview_png || state.pubGallery[state.activePubIdx].pngPath;
      }
      setStatus("✓ 实时预览已刷新");
      return;
    }

    pushPubGalleryItem({
      title: titleVal,
      layoutMode: res.layout_mode || layoutMode,
      previewUrl,
      pngPath: res.preview_png || "",
      pdf: res.publication_pdf || "",
    });
    $("pubOutputPaths").innerHTML = `PDF: ${escapeHtml(res.publication_pdf)}<br/>ArcPy: ${escapeHtml(res.native_aprx_script)}`;

    if (alsoBuildAprx && $("chkGenAprx")?.checked) {
      setStatus("出版图已就绪，正在同步生成原生 .aprx 工程...");
      const wsName = (state.workspace?.root || "").split(/[\\/]/).filter(Boolean).pop() || "";
      const projName = titleVal && titleVal !== "研究区空间分布专题图" ? titleVal : (wsName || titleVal || "空间分析工程");
      const aprxRes = await api("/api/aprx/build", {
        method: "POST",
        body: JSON.stringify({ layer_paths: layers.map((l) => l.path), project_name: projName }),
      });
      if (aprxRes.ok && $("decisionStatus")) {
        $("decisionStatus").textContent = `✓ 已完成出图并生成原生 .aprx：\n${aprxRes.aprx_path}`;
      }
    }
    setStatus("出版级地图已生成并加入底部图幅队列");
  } catch (err) {
    setStatus(`生成失败: ${err.message}`);
  } finally {
    setPubRendering(false);
  }
}

async function ensureMapCatalogLoaded() {
  if (state.mapCatalogLoaded) return;
  state.mapCatalogLoaded = true;
  try {
    const cat = await api("/api/map/catalog");
    $("mapPreset").innerHTML = cat.presets.map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`).join("");
    $("mapPalette").innerHTML = cat.palettes.map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`).join("");
    if (Array.isArray(cat.journal_styles) && cat.journal_styles.length && $("mapJournalStyle")) {
      const prev = $("mapJournalStyle").value || "nature_minimal";
      $("mapJournalStyle").innerHTML = cat.journal_styles
        .map((s) => `<option value="${escapeHtml(s.id)}" ${s.id === prev ? "selected" : ""}>${escapeHtml(s.name)}</option>`)
        .join("");
    }
  } catch (_) {
    state.mapCatalogLoaded = false;
  }
}

async function loadConfigUI() {
  try {
    const cfg = await api("/api/config");
    state.config = cfg;

    try {
      const savedEngine = localStorage.getItem("terails-chat-engine");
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
    if ($("chkAutoAuthor")) $("chkAutoAuthor").checked = Boolean(cfg.auto_attach_author);
    if ($("inpLocalAuthor")) $("inpLocalAuthor").value = cfg.default_author_info || "";

    if (!state.workspace && cfg.last_workspace) {
      $("folderInput").value = cfg.last_workspace;
      const defer = window.requestIdleCallback || ((fn) => setTimeout(fn, 180));
      defer(() => {
        if (!state.workspace && cfg.last_workspace) loadWorkspace(cfg.last_workspace);
      });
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
      tip.innerHTML = `<div class="mono-dim">⚡ 已投递至外部 IDE Agent 队列 (${escapeHtml(res.message?.id || "")}，含 ${ctxPayload.checked_layers.length} 个图层上下文)。切回 Antigravity 说一句「处理 Terails 指令」即可执行；如需在窗口内直接秒回，请在下方切至带绿点 ● 的实时模型。</div>`;
      $("chatMessages").appendChild(tip);
      autoScrollBottom($("chatMessages"));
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
  autoScrollBottom($("chatMessages"));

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
        autoScrollBottom($("chatMessages"));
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

let uiAuditPre = null;

async function collectUiAudit() {
  if (!new URLSearchParams(location.search).has("ui_audit")) return;
  for (let i = 0; i < 20 && !state.workspace; i += 1) await new Promise((resolve) => setTimeout(resolve, 300));
  await refreshCollabState();
  const rect = (el) => {
    const r = el?.getBoundingClientRect?.();
    return r ? { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) } : null;
  };
  const intersects = (a, b) => Boolean(a && b && a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h);
  const bottom = {
    basemapToggle: rect($("btnToggleBasemap")),
    basemapSelect: rect($("basemapSelect")),
    fitBounds: rect($("btnFitBounds")),
    goPub: rect($("btnGoPub")),
    attribution: rect(document.querySelector(".maplibregl-ctrl-attrib")),
  };
  const bottomPairs = [];
  const keys = Object.keys(bottom);
  for (let i = 0; i < keys.length; i += 1) {
    for (let j = i + 1; j < keys.length; j += 1) {
      if (intersects(bottom[keys[i]], bottom[keys[j]])) bottomPairs.push([keys[i], keys[j]]);
    }
  }
  const agents = state.collab?.agents || [];
  const messages = [...document.querySelectorAll("#collabChatLog .collab-msg")];
  const metrics = {
    viewport: { w: window.innerWidth, h: window.innerHeight },
    canvas: rect($("maplibreCanvas")),
    canvas_ratio: Number(((rect($("maplibreCanvas"))?.w || 0) / window.innerWidth).toFixed(4)),
    collab_panels: document.querySelectorAll('[data-panel="collab"]').length,
    agents_visible: agents.filter((a) => a.presence !== "offline").length,
    agents: agents.map((a) => ({ name: a.name, presence: a.presence, last_seen: a.last_seen, ttl: a.presence_ttl_s })),
    presence_violations: agents.filter(
      (a) => a.seconds_since_seen != null && a.seconds_since_seen < Number(a.presence_ttl_s || 0) && a.presence !== "online"
    ).map((a) => a.name),
    message_heights: messages.map((el) => Math.round(el.getBoundingClientRect().height)),
    message_max_height: messages.reduce((max, el) => Math.max(max, el.getBoundingClientRect().height), 0),
    message_details: messages.slice(0, 3).map((el) => {
      const text = el.querySelector(".collab-msg-text");
      const body = el.querySelector(".collab-msg-body");
      return {
        id: el.dataset.msgId,
        text_len: text?.textContent?.length || 0,
        text_height: Math.round(text?.getBoundingClientRect().height || 0),
        body_height: Math.round(body?.getBoundingClientRect().height || 0),
        color: text ? getComputedStyle(text).color : "",
        opacity: text ? getComputedStyle(text).opacity : "",
      };
    }),
    bottom,
    bottom_intersections: bottomPairs,
  };
  if (!uiAuditPre || !uiAuditPre.isConnected) {
    uiAuditPre = document.createElement("pre");
    uiAuditPre.id = "uiAuditJson";
    uiAuditPre.style.cssText = "position:fixed;left:8px;bottom:8px;z-index:9999;max-width:520px;max-height:240px;overflow:auto;background:#000;color:#0f0;font:12px/1.4 monospace;padding:6px;";
    document.body.appendChild(uiAuditPre);
  }
  uiAuditPre.textContent = JSON.stringify(metrics, null, 2);
  document.body.dataset.uiAudit = JSON.stringify(metrics);
  console.info("[UI_METRICS]", JSON.stringify(metrics));
}

document.addEventListener("DOMContentLoaded", () => {
  initMapLibre();
  connectControlBus();
  const uiParams = new URLSearchParams(location.search);
  if (uiParams.has("ui_audit") || uiParams.has("ui_demo")) {
    setCollabMode("assist");
    setCopilotTab("group");
    if (uiParams.get("ui_demo") === "drawer") setCollabDrawer(true);
    if (uiParams.has("ui_audit")) collectUiAudit();
  }
  const inspector = document.querySelector(".inspector");
  if (inspector && $("shellGrid")?.classList.contains("inspector-collapsed")) {
    inspector.setAttribute("inert", "");
    inspector.setAttribute("aria-hidden", "true");
  }

  $("actExplorer").addEventListener("click", () => switchRail("explorer", true));
  $("actToolbox").addEventListener("click", () => switchRail("toolbox", true));
  $("actCarto").addEventListener("click", () => switchRail("carto", true));
  $("actSettings").addEventListener("click", () => switchRail("settings", true));
  $("btnTogglePubDrawer")?.addEventListener("click", () => togglePubDrawer());
  window.addEventListener("keydown", (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "b") {
      ev.preventDefault();
      toggleInspector();
    }
  });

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

  $("btnToggleTableDrawer")?.addEventListener("click", () => toggleTableDrawer());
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
      const titleVal = $("mapTitle")?.value?.trim() || "";
      const wsName = (state.workspace?.root || "").split(/[\\/]/).filter(Boolean).pop() || "";
      const projName = titleVal && titleVal !== "研究区空间分布专题图" ? titleVal : (wsName || titleVal || "空间分析工程");
      const res = await api("/api/aprx/build", {
        method: "POST",
        body: JSON.stringify({ layer_paths: layers, project_name: projName }),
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
  $("savedPlansSelect")?.addEventListener("change", async (e) => {
    const pid = e.target.value;
    if (!pid) {
      if ($("btnDeleteSavedPlan")) $("btnDeleteSavedPlan").hidden = true;
      return;
    }
    try {
      await api(`/api/pipeline/plans/${encodeURIComponent(pid)}/activate`, { method: "POST" });
      await refreshPipelineView();
      setStatus("已切换并加载历史归档规划");
    } catch (err) {
      setStatus(`切换规划失败: ${err.message}`);
    }
  });
  $("btnDeleteSavedPlan")?.addEventListener("click", async () => {
    const pid = $("savedPlansSelect")?.value || state.activePlanId;
    if (!pid) return;
    try {
      await api(`/api/pipeline/plans/${encodeURIComponent(pid)}`, { method: "DELETE" });
      await refreshPipelineView();
      setStatus("已删除该条归档规划及其 .md 文件");
    } catch (err) {
      setStatus(`删除规划失败: ${err.message}`);
    }
  });
  $("btnOpenPlansDir")?.addEventListener("click", async () => {
    if (!state.plansDir) await refreshPipelineView();
    if (state.plansDir) {
      api("/api/system/open-folder", { method: "POST", body: JSON.stringify({ path: state.plansDir }) });
    }
  });
  $("btnInitStdWorkspace")?.addEventListener("click", async () => {
    const root = state.workspace?.root || $("folderInput")?.value?.trim();
    if (!root) {
      setStatus("请先在顶部打开一个项目文件夹，再初始化标准目录");
      return;
    }
    try {
      const res = await api("/api/workspace/init-standard", {
        method: "POST",
        body: JSON.stringify({ folder: root }),
      });
      await loadWorkspace(root);
      const createdCnt = (res.created || []).length;
      setStatus(createdCnt ? `已创建 ${createdCnt} 个标准科研子目录（01_原始数据~05_出版与工程）` : "当前项目目录已具备完整 5 段式标准结构");
      showLiveBanner("✓ 标准 5 段式科研项目目录已就绪");
    } catch (err) {
      setStatus(`初始化标准目录失败: ${err.message}`);
    }
  });

  // 出版画板高清灯箱与顶部快捷打开按钮
  $("pubMapImg")?.addEventListener("click", () => {
    const item = getActivePubItem();
    if (item?.previewUrl) openPubLightbox(item.previewUrl, item.title);
  });
  $("btnZoomPub")?.addEventListener("click", () => {
    const item = getActivePubItem();
    if (item?.previewUrl) openPubLightbox(item.previewUrl, item.title);
  });
  $("btnOpenPubPng")?.addEventListener("click", async () => {
    const item = getActivePubItem();
    const target = item?.pngPath || (item?.pdf ? item.pdf.replace(/\.pdf$/i, ".png") : "");
    if (!target) return;
    try {
      await api("/api/system/open-file", { method: "POST", body: JSON.stringify({ path: target }) });
    } catch (err) {
      setStatus(`打开原图失败: ${err.message}`);
    }
  });
  $("btnOpenPubPdf")?.addEventListener("click", async () => {
    const item = getActivePubItem();
    if (!item?.pdf) return;
    try {
      await api("/api/system/open-file", { method: "POST", body: JSON.stringify({ path: item.pdf }) });
    } catch (err) {
      setStatus(`打开 PDF 失败: ${err.message}`);
    }
  });
  $("btnOpenPubDirTop")?.addEventListener("click", () => {
    const item = getActivePubItem();
    const target = item?.pdf || item?.pngPath || state.lastPubPdf;
    if (target) api("/api/system/open-folder", { method: "POST", body: JSON.stringify({ path: target }) });
  });
  $("lbZoomIn")?.addEventListener("click", () => setLightboxZoom(state.lightboxZoom + 0.25));
  $("lbZoomOut")?.addEventListener("click", () => setLightboxZoom(state.lightboxZoom - 0.25));
  $("lbZoomReset")?.addEventListener("click", () => setLightboxZoom(1));
  $("lbClose")?.addEventListener("click", closePubLightbox);
  $("pubLightbox")?.addEventListener("click", (ev) => {
    if (ev.target === $("pubLightbox") || ev.target === $("lbViewport")) closePubLightbox();
  });
  $("lbViewport")?.addEventListener(
    "wheel",
    (ev) => {
      if ($("pubLightbox")?.hidden) return;
      ev.preventDefault();
      setLightboxZoom(state.lightboxZoom + (ev.deltaY < 0 ? 0.2 : -0.2));
    },
    { passive: false }
  );
  window.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && $("pubLightbox") && !$("pubLightbox").hidden) {
      closePubLightbox();
    }
  });

  $("btnTheme").addEventListener("click", toggleTheme);
  $("btnAddLayerFiles")?.addEventListener("click", addLayerFilesFromDialog);
  $("btnOpenFolder").addEventListener("click", openFolder);
  $("subTabActive")?.addEventListener("click", () => switchExplorerSubTab("active"));
  $("subTabCatalog")?.addEventListener("click", () => switchExplorerSubTab("catalog"));
  $("pubLayoutMode")?.addEventListener("change", renderPanelAssignSelectors);
  $("btnCopyDecisionPrompt")?.addEventListener("click", async () => {
    if (!state.lastCompiledPrompt) return;
    try {
      await navigator.clipboard.writeText(state.lastCompiledPrompt);
      setStatus("已复制完整结构化决策指令");
    } catch (_) {}
  });
  $("btnReuseDecisionNotes")?.addEventListener("click", () => {
    const rec = state.selectedDecisionRecord;
    if (!rec) return;
    if ($("pubAgentNotes")) $("pubAgentNotes").value = rec.notes || "";
    if ($("pubLayoutMode") && rec.layout_mode) {
      $("pubLayoutMode").value = rec.layout_mode;
      renderPanelAssignSelectors();
    }
    if ($("chkGenAprx")) $("chkGenAprx").checked = Boolean(rec.generate_aprx);
    setStatus(`已将「${rec.keyword || "历史记忆"}」回填至补充信息框`);
  });
  $("btnOpenDecisionsDir")?.addEventListener("click", async () => {
    if (!state.decisionsDir) await refreshDecisionState();
    if (state.decisionsDir) {
      api("/api/system/open-folder", { method: "POST", body: JSON.stringify({ path: state.decisionsDir }) });
    }
  });
  refreshDecisionState();
  refreshCollabState();
  setInterval(refreshCollabState, 6000);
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
  window.addEventListener("pywebviewready", () => {
    syncTitlebarTheme(getCurrentTheme());
    try {
      window.pywebview?.api?.notify_ready?.();
    } catch (_) {}
  });
  requestAnimationFrame(() => {
    try {
      window.pywebview?.api?.notify_ready?.();
    } catch (_) {}
  });
  $("btnFitBounds").addEventListener("click", fitMapToLoadedLayers);
  $("btnGoPub").addEventListener("click", () => renderPublicationMap(false));
  $("btnRenderPub").addEventListener("click", () => renderPublicationMap(false));
  $("btnAutoLayout")?.addEventListener("click", runAutoLayoutAnalysis);
  document.querySelectorAll(".carto-live").forEach((el) => {
    const evType = el.tagName === "INPUT" && el.type === "text" ? "input" : "change";
    el.addEventListener(evType, scheduleLiveCartoPreview);
  });
  $("btnSubmitDecision")?.addEventListener("click", submitDeliveryDecision);
  const saveAuthorPref = async () => {
    try {
      await api("/api/config/author", {
        method: "POST",
        body: JSON.stringify({
          auto_attach_author: Boolean($("chkAutoAuthor")?.checked),
          default_author_info: $("inpLocalAuthor")?.value?.trim() || "",
        }),
      });
      setStatus("本地落款偏好已保存（仅存本机 ~/.terails/config.json）");
    } catch (_) {}
  };
  $("chkAutoAuthor")?.addEventListener("change", saveAuthorPref);
  $("inpLocalAuthor")?.addEventListener("change", saveAuthorPref);
  $("btnOpenPubDir").addEventListener("click", () => {
    if (state.lastPubPdf) api("/api/system/open-folder", { method: "POST", body: JSON.stringify({ path: state.lastPubPdf }) });
  });

  $("quickModelSelect").addEventListener("change", async (e) => {
    const val = e.target.value;
    state.chatEngine = val;
    try {
      localStorage.setItem("terails-chat-engine", val);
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

  $("btnTogglePubGallery")?.addEventListener("click", () => {
    const wrap = $("pubGalleryWrap");
    if (!wrap) return;
    const collapsed = wrap.classList.toggle("collapsed");
    const btn = $("btnTogglePubGallery");
    if (btn) btn.textContent = collapsed ? "展开 ▴" : "收起 ▾";
  });
  $("btnClearPubGallery")?.addEventListener("click", () => {
    clearPubGallery();
  });

  $("btnToggleOpsDrawer")?.addEventListener("click", () => toggleOpsDrawer());
  $("agentReadout")?.addEventListener("click", () => toggleOpsDrawer());
  $("btnCloseBottomDock")?.addEventListener("click", () => setBottomDockState(false));
  $("dockTabOps")?.addEventListener("click", () => setBottomDockState(true, "ops"));
  $("dockTabTable")?.addEventListener("click", () => setBottomDockState(true, "table"));
  $("copilotTabChatBtn")?.addEventListener("click", () => setCopilotTab("chat"));
  $("copilotTabGroupBtn")?.addEventListener("click", () => setCopilotTab("group"));
  $("copilotTabDecisionBtn")?.addEventListener("click", () => setCopilotTab("decision"));
  $("collabSummaryBtn")?.addEventListener("click", toggleCollabDrawer);
  /* 状态胶囊条：点谁就把群聊发送目标切给谁 */
  $("agentStatusBar")?.addEventListener("click", (ev) => {
    const chip = ev.target.closest(".agent-chip");
    const id = chip?.dataset.agent;
    if (!id) return;
    const sel = $("collabChatTarget");
    if (!sel || ![...sel.options].some((o) => o.value === id)) return;
    sel.value = id;
    setCopilotTab("group");
    renderAgentStatusBar._sig = "";
    renderAgentStatusBar();
    $("collabChatInput")?.focus();
    setStatus(`群聊发送目标：${chip.dataset.name || id}`);
  });
  $("collabChatTarget")?.addEventListener("change", () => {
    renderAgentStatusBar._sig = "";
    renderAgentStatusBar();
  });
  $("btnCloseCollabDrawer")?.addEventListener("click", () => setCollabDrawer(false));
  /* 成员卡的 ⚡ 唤醒用事件委托：卡片每 6 秒整体重绘，逐张绑定会不断堆积监听器 */
  $("collabAgentList")?.addEventListener("click", (ev) => {
    const btn = ev.target.closest(".act-wake-agent");
    if (btn) wakeCollabAgent(btn);
  });
  $("btnDispatchFindings")?.addEventListener("click", dispatchCollabFindings);
  /* 顶部提示点一下就收；不再有「关闭」「复制」两个按钮需要用户按键 */
  $("appToast")?.addEventListener("click", hideAppToast);
  $("btnToggleFindings")?.addEventListener("click", () => {
    const section = $("dispatchBlockFinding");
    if (!section) return;
    const folded = !section.classList.contains("is-folded");
    state.dispatchFindingOpen = !folded;
    foldDispatchBlock("dispatchBlockFinding", folded);
  });
  $("btnDispatchAuthFold")?.addEventListener("click", () => {
    const section = $("dispatchBlockAuth");
    if (!section) return;
    const folded = !section.classList.contains("is-folded");
    state.dispatchAuthOpen = !folded;
    foldDispatchBlock("dispatchBlockAuth", folded);
  });
  $("btnDispatchDecisionFold")?.addEventListener("click", () => {
    const section = $("dispatchBlockDecision");
    if (!section) return;
    foldDispatchBlock("dispatchBlockDecision", !section.classList.contains("is-folded"));
  });
  $("btnAuthorizeAll")?.addEventListener("click", authorizeCollabTasks);
  $("collabFindingList")?.addEventListener("click", (ev) => {
    const btn = ev.target.closest(".finding-reject");
    if (btn) rejectCollabFinding(btn.dataset.findingId || "", btn);
  });
  $("btnShowOffline")?.addEventListener("click", () => {
    state.collabShowOffline = !state.collabShowOffline;
    renderCollabPane();
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") setCollabDrawer(false);
  });
  document.addEventListener("click", (ev) => {
    const drawer = $("collabDrawer");
    if (!drawer || drawer.hidden) return;
    if (drawer.contains(ev.target) || $("collabSummaryBtn")?.contains(ev.target)) return;
    setCollabDrawer(false);
  });
  $("collabChatLog")?.addEventListener("click", (ev) => {
    const expand = ev.target.closest(".msg-expand");
    if (expand) {
      const msg = expand.closest(".collab-msg");
      const id = msg?.dataset.msgId;
      const log = $("collabChatLog");
      const top = log?.scrollTop || 0;
      if (id) {
        if (state.collabExpanded.has(id)) state.collabExpanded.delete(id);
        else state.collabExpanded.add(id);
        renderCollabChat._sig = "";
        renderCollabChat();
        if (log) log.scrollTop = top;
      }
      return;
    }
    const copy = ev.target.closest(".json-copy");
    if (copy) {
      const code = copy.parentElement?.querySelector("code")?.textContent || "";
      navigator.clipboard?.writeText(code).then(() => {
        copy.textContent = "已复制";
        setTimeout(() => (copy.textContent = "复制"), 1200);
      }).catch(() => {});
    }
  });
  $("collabTaskGoal")?.addEventListener("input", clearTaskConflict);
  $("collabTaskScope")?.addEventListener("input", clearTaskConflict);
  $("btnCollabSend")?.addEventListener("click", sendCollabMessage);
  $("collabChatInput")?.addEventListener("input", autoGrowCollabInput);
  $("collabChatInput")?.addEventListener("keydown", (e) => {
    /* Enter 发送、Shift+Enter 换行；中文输入法组合期间的 Enter 不能当作发送 */
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      sendCollabMessage();
    }
  });
  $("btnCreateTask")?.addEventListener("click", createCollabTask);
  $("collabTaskGoal")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      createCollabTask();
    }
  });
  $("collabTaskScope")?.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      createCollabTask();
    }
  });
  $("btnOpsOpenPlan")?.addEventListener("click", () => {
    setBottomDockState(false);
    switchTopTab("pipeline");
  });
  $("btnClearOpsTrace")?.addEventListener("click", async () => {
    try {
      await api("/api/control/ops/clear", { method: "POST" });
    } catch (_) {}
    state.opsTrace = [];
    updateGlobalPlanAnchor();
    renderOpsDrawer();
  });
  initBottomDockResizer();
  initColumnResizers();
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === "j") {
      e.preventDefault();
      setBottomDockState(!state.bottomDockOpen, state.bottomDockTab);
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
