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
  layerStyles: new Map(), // path -> { label, color, label_field }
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
    });
  }
  if (!isTable) state.checkedPaths.add(filePath);
  state.lastOutput = filePath;
  renderLayerTree();
  renderLayerStyleEditor();
  if (state.currentQgisSchema) renderQgisParamForm(state.currentQgisSchema);
  reportUiState();
}

function getCheckedLayersSnapshot() {
  return [...state.checkedPaths].map((p) => {
    const st = state.layerStyles.get(p) || {};
    return {
      path: p,
      label: st.label || "",
      color: st.color || "",
      label_field: st.label_field || "",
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

function formatRichStepContext(step) {
  return [
    `[Meridian Step Context #${step.id || "step"}]`,
    `- 步骤名称: ${step.title || ""}`,
    `- 状态与引擎: ${step.status || "completed"} | ${step.engine || ""} ${step.alg_id ? `(${step.alg_id})` : ""} | 耗时 ${step.elapsed_s ?? 0}s`,
    step.inputs && Object.keys(step.inputs).length ? `- 输入数据: ${JSON.stringify(step.inputs, null, 0)}` : "",
    step.params && Object.keys(step.params).length ? `- 执行参数: ${JSON.stringify(step.params, null, 0)}` : "",
    step.output ? `- 产出文件: ${step.output}` : "",
    `- 人工干预指令: （请在此输入你的调整要求，例如修改参数或重跑）`,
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
    if (p.code) $("scriptEditor").value = p.code;
    if (p.terminal) {
      $("terminalOut").textContent = (p.terminal.stdout || "") + (p.terminal.stderr ? `\n[STDERR]\n${p.terminal.stderr}` : "");
    }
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
  state.map.once("style.load", syncMapLayers);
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
  state.activeTab = name;
  const map = {
    interactive: ["tabInteractive", "viewInteractive"],
    publication: ["tabPublication", "viewPublication"],
    pipeline: ["tabPipeline", "viewPipeline"],
    table: ["tabTable", "viewTable"],
    script: ["tabScript", "viewScript"],
  };
  Object.entries(map).forEach(([k, [tab, view]]) => {
    const on = k === name;
    $(tab).classList.toggle("active", on);
    $(view).hidden = !on;
  });
  if (name === "interactive" && state.map) setTimeout(() => state.map.resize(), 40);
  if (name === "pipeline") refreshPipelineView();
  reportUiState();
}

function setCollabMode(mode) {
  state.activeMode = mode;
  const modes = { manual: "modeManual", assist: "modeAssist", auto: "modeAuto" };
  Object.entries(modes).forEach(([k, id]) => $(id).classList.toggle("active", k === mode));

  if (mode === "manual") {
    $("copilotPane").hidden = true;
    $("shellGrid").classList.add("copilot-collapsed");
    $("chkAutoApprove").checked = false;
    setStatus("已切换至纯手工模式");
  } else if (mode === "assist") {
    $("copilotPane").hidden = false;
    $("shellGrid").classList.remove("copilot-collapsed");
    $("chkAutoApprove").checked = false;
    setStatus("已切换至 AI 辅助模式（关键操作需许可）");
  } else if (mode === "auto") {
    $("copilotPane").hidden = false;
    $("shellGrid").classList.remove("copilot-collapsed");
    $("chkAutoApprove").checked = true;
    setStatus("已切换至 AI 接管模式（自动推进流水线）");
  }
  if (state.map) setTimeout(() => state.map.resize(), 60);
  reportUiState();
}

async function refreshPipelineView() {
  try {
    const res = await api("/api/pipeline/steps");
    const box = $("pipelineList");
    if (!res.steps?.length) {
      box.innerHTML = `<div class="empty-tip">暂无流程步骤记录。运行任意 QGIS 算法、科研积木或 AI 任务后自动生成。</div>`;
      return;
    }
    box.innerHTML = res.steps
      .map(
        (s, idx) => `
        <div class="tool-group pipe-node" data-idx="${idx}">
          <div class="row-gap" style="justify-content:space-between;">
            <strong>${escapeHtml(s.title)}</strong>
            <span class="tree-tag">${escapeHtml(s.status || "done")} · ${escapeHtml(s.engine)} · ${escapeHtml(s.elapsed_s ?? 0)}s</span>
          </div>
          ${s.output ? `<div class="mono-dim">${escapeHtml(s.output)}</div>` : ""}
          <div class="row-gap" style="margin-top:4px;">
            ${s.output ? `<button class="btn-outline-xs act-preview" data-idx="${idx}">预览变化</button>` : ""}
            <button class="btn-outline-xs act-copy" data-idx="${idx}">复制富上下文</button>
            <button class="btn-outline-xs act-intervene" data-idx="${idx}">引用到对话干预</button>
          </div>
        </div>`
      )
      .join("");

    box.querySelectorAll(".act-preview").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const s = res.steps[Number(btn.getAttribute("data-idx"))];
        if (!s?.output) return;
        if (/\.(gpkg|shp|geojson|tif|tiff)$/i.test(s.output)) {
          registerProducedLayer(s.output, s.title);
          switchTopTab("interactive");
          await syncMapLayers();
          showLiveBanner(`聚焦预览：${s.title}`);
        } else if (/\.(csv|xlsx)$/i.test(s.output)) {
          openTable(s.output);
        }
      });
    });

    box.querySelectorAll(".act-copy").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const s = res.steps[Number(btn.getAttribute("data-idx"))];
        const ctx = formatRichStepContext(s);
        try {
          await navigator.clipboard.writeText(ctx);
          btn.textContent = "已复制 ✓";
          setTimeout(() => (btn.textContent = "复制富上下文"), 1500);
        } catch (_) {
          setStatus("剪贴板不可用，请点击「引用到对话干预」");
        }
      });
    });

    box.querySelectorAll(".act-intervene").forEach((btn) => {
      btn.addEventListener("click", () => {
        const s = res.steps[Number(btn.getAttribute("data-idx"))];
        setCollabMode("assist");
        $("chatInput").value = formatRichStepContext(s);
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

async function syncMapLayers() {
  if (!state.map || !state.map.isStyleLoaded()) return;

  for (const id of state.map.getStyle().layers.map((l) => l.id)) {
    if (id.startsWith("meridian_lyr_")) state.map.removeLayer(id);
  }
  for (const sid of Object.keys(state.map.getStyle().sources)) {
    if (sid.startsWith("meridian_src_")) state.map.removeSource(sid);
  }

  let idx = 0;
  for (const path of state.checkedPaths) {
    try {
      const srcId = `meridian_src_${idx}`;
      if (/\.(tif|tiff|img)$/i.test(path)) {
        const ov = await api("/api/map/raster", { method: "POST", body: JSON.stringify({ path, cmap: "viridis" }) });
        state.rasterBoundsCache.set(path, ov.coordinates);
        state.map.addSource(srcId, { type: "image", url: `${ov.image_url}?t=${Date.now()}`, coordinates: ov.coordinates });
        state.map.addLayer({ id: `meridian_lyr_ras_${idx}`, type: "raster", source: srcId, paint: { "raster-opacity": 0.82 } });
        idx += 1;
        continue;
      }

      let gj = state.geojsonCache.get(path);
      if (!gj) {
        gj = await api("/api/map/geojson", { method: "POST", body: JSON.stringify({ path }) });
        state.geojsonCache.set(path, gj);
      }
      const custom = state.layerStyles.get(path) || {};
      const color = custom.color || LAYER_COLORS[idx % LAYER_COLORS.length];
      state.map.addSource(srcId, { type: "geojson", data: gj });

      const firstType = gj.features?.[0]?.geometry?.type || "";
      if (firstType.includes("Polygon")) {
        state.map.addLayer({
          id: `meridian_lyr_fill_${idx}`,
          type: "fill",
          source: srcId,
          paint: { "fill-color": color, "fill-opacity": 0.24 },
        });
        state.map.addLayer({
          id: `meridian_lyr_line_${idx}`,
          type: "line",
          source: srcId,
          paint: { "line-color": color, "line-width": 1.5, "line-opacity": 0.9 },
        });
      } else if (firstType.includes("Line")) {
        state.map.addLayer({
          id: `meridian_lyr_line_${idx}`,
          type: "line",
          source: srcId,
          paint: { "line-color": custom.color || "#cbd5e1", "line-width": 1.1, "line-opacity": 0.78 },
        });
      } else {
        state.map.addLayer({
          id: `meridian_lyr_pt_${idx}`,
          type: "circle",
          source: srcId,
          paint: {
            "circle-radius": 5,
            "circle-color": color,
            "circle-stroke-color": "#ffffff",
            "circle-stroke-width": 1.2,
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
    $("folderInput").value = data.root;
    $("workspaceBadge").textContent = data.root;
    $("sbCrs").textContent = data.crs_list.length ? `CRS: ${data.crs_list[0]}` : "CRS: —";

    data.items.filter((i) => i.kind === "vector").slice(0, 3).forEach((v) => state.checkedPaths.add(v.path));
    renderLayerTree();
    renderLayerStyleEditor();
    if (state.currentQgisSchema) renderQgisParamForm(state.currentQgisSchema);
    await syncMapLayers();
    setStatus(`已加载 ${data.count} 项空间数据`);
  } catch (err) {
    setStatus(`扫描失败: ${err.message}`);
  }
}

function renderLayerTree() {
  const box = $("layerTree");
  const filter = ($("layerFilterInput").value || "").trim().toLowerCase();
  const baseItems = (state.workspace?.items || []).filter((i) => !filter || i.name.toLowerCase().includes(filter));
  const outItems = state.producedItems.filter((i) => !filter || i.name.toLowerCase().includes(filter));

  const groups = [
    { key: "produced", label: "分析产出图层", open: true, list: outItems },
    { key: "vector", label: "矢量图层 (含 GDB)", open: true, list: baseItems.filter((i) => i.kind === "vector") },
    { key: "table", label: "表格与点位", open: true, list: baseItems.filter((i) => i.kind === "table") },
    { key: "raster", label: "栅格与 DEM", open: Boolean(filter), list: baseItems.filter((i) => i.kind === "raster") },
    { key: "other", label: "工程与文档", open: false, list: baseItems.filter((i) => !["vector", "table", "raster"].includes(i.kind)) },
  ].filter((g) => g.list.length > 0);

  if (!groups.length) {
    box.innerHTML = `<div class="empty-tip">未匹配到图层文件。</div>`;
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
              const chk = state.checkedPaths.has(item.path) ? "checked" : "";
              return `
                <div class="tree-row" data-path="${escapeHtml(item.path)}" data-kind="${escapeHtml(item.kind)}">
                  ${mappable ? `<input type="checkbox" class="lyr-chk" data-path="${escapeHtml(item.path)}" ${chk} />` : `<span style="width:14px"></span>`}
                  <span class="tree-name" title="${escapeHtml(item.path)}">${escapeHtml(item.name)}</span>
                  <span class="tree-tag">${escapeHtml(item.geom_type || item.kind)}</span>
                </div>`;
            })
            .join("")}
        </div>
      </details>`
    )
    .join("");

  box.querySelectorAll(".lyr-chk").forEach((el) => {
    el.addEventListener("change", (ev) => {
      ev.stopPropagation();
      const p = el.getAttribute("data-path");
      if (el.checked) state.checkedPaths.add(p);
      else state.checkedPaths.delete(p);
      renderLayerStyleEditor();
      syncMapLayers();
    });
  });
  box.querySelectorAll(".tree-row").forEach((row) => {
    row.addEventListener("click", (ev) => {
      if (ev.target.classList.contains("lyr-chk")) return;
      const p = row.getAttribute("data-path");
      const k = row.getAttribute("data-kind");
      if (k === "vector" || k === "table") openTable(p);
    });
  });
}

function renderLayerStyleEditor() {
  const box = $("layerStyleEditor");
  const paths = [...state.checkedPaths];
  if (!paths.length) {
    box.innerHTML = `<div class="mono-dim">勾选左侧图层后在此自定义中文图例名、颜色与标注字段。</div>`;
    return;
  }
  box.innerHTML = paths
    .map((p, idx) => {
      const st = state.layerStyles.get(p) || {};
      const defaultName = p.includes("|layername=") ? p.split("|layername=")[1] : p.split(/[\\/]/).pop().replace(/\.[^.]+$/, "");
      const defColor = st.color || LAYER_COLORS[idx % LAYER_COLORS.length];
      return `
        <div class="tool-group" style="padding:7px;">
          <div class="row-gap">
            <input type="color" class="st-color" data-path="${escapeHtml(p)}" value="${escapeHtml(defColor)}" style="width:32px;height:26px;padding:1px;" />
            <input type="text" class="st-label" data-path="${escapeHtml(p)}" value="${escapeHtml(st.label || defaultName)}" placeholder="中文图例名" />
          </div>
          <input type="text" class="st-lfield" data-path="${escapeHtml(p)}" value="${escapeHtml(st.label_field || "")}" placeholder="可选标注字段（如：街道 / NAME）" />
        </div>`;
    })
    .join("");

  const bind = (cls, key) => {
    box.querySelectorAll(`.${cls}`).forEach((el) => {
      el.addEventListener("change", () => {
        const p = el.getAttribute("data-path");
        const cur = state.layerStyles.get(p) || {};
        cur[key] = el.value.trim();
        state.layerStyles.set(p, cur);
        if (key === "color") syncMapLayers();
        else reportUiState();
      });
    });
  };
  bind("st-color", "color");
  bind("st-label", "label");
  bind("st-lfield", "label_field");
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

async function openTable(path) {
  state.selectedTable = path;
  switchTopTab("table");
  setStatus("正在读取属性表...");
  try {
    const res = await api("/api/workspace/table", { method: "POST", body: JSON.stringify({ path, limit: 100 }) });
    $("tableMeta").textContent = `${res.name} · ${res.row_count} 行 · ${res.columns.length} 列`;
    const th = `<tr>${res.columns.map((c) => `<th>${escapeHtml(c)}</th>`).join("")}</tr>`;
    const tb = res.rows.map((r) => `<tr>${res.columns.map((c) => `<td>${escapeHtml(r[c])}</td>`).join("")}</tr>`).join("");
    $("tableScroll").innerHTML = `<table class="attr-table"><thead>${th}</thead><tbody>${tb}</tbody></table>`;
    setStatus("属性表就绪");
  } catch (err) {
    $("tableScroll").innerHTML = `<div class="empty-tip">${escapeHtml(err.message)}</div>`;
  }
}

async function renderPublicationMap() {
  const layers = [...state.checkedPaths].map((p) => {
    const st = state.layerStyles.get(p) || {};
    return { path: p, label: st.label || "", color: st.color || "", label_field: st.label_field || "", visible: true };
  });
  if (!layers.length) {
    setStatus("请先在左侧勾选至少一个图层");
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

    $("quickModelSelect").innerHTML = cfg.providers
      .map(
        (p) =>
          `<option value="${escapeHtml(p.id)}" ${p.id === cfg.active_provider_id ? "selected" : ""}>${escapeHtml(p.name)} · ${escapeHtml(p.model || "未设")}</option>`
      )
      .join("");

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
  $("tabTable").addEventListener("click", () => switchTopTab("table"));
  $("tabScript").addEventListener("click", () => switchTopTab("script"));

  $("modeManual").addEventListener("click", () => setCollabMode("manual"));
  $("modeAssist").addEventListener("click", () => setCollabMode("assist"));
  $("modeAuto").addEventListener("click", () => setCollabMode("auto"));

  $("btnLaunchArcPro").addEventListener("click", async () => {
    setStatus("正在拉起本机 ArcGIS Pro...");
    try {
      await api("/api/system/launch-native", { method: "POST", body: JSON.stringify({ app_name: "arcgis_pro", target_path: "" }) });
      setStatus("已启动 ArcGIS Pro");
    } catch (err) {
      setStatus(`启动失败: ${err.message}`);
    }
  });
  $("btnLaunchQgis").addEventListener("click", async () => {
    setStatus("正在拉起本机 QGIS...");
    const first = [...state.checkedPaths][0] || "";
    try {
      await api("/api/system/launch-native", { method: "POST", body: JSON.stringify({ app_name: "qgis", target_path: first }) });
      setStatus("已启动 QGIS");
    } catch (err) {
      setStatus(`启动失败: ${err.message}`);
    }
  });

  $("btnBuildAprx").addEventListener("click", async () => {
    const layers = [...state.checkedPaths];
    if (!layers.length) {
      setStatus("请先在左侧勾选至少一个图层");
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

  $("btnFetchOsm").addEventListener("click", async () => {
    if (!state.map) return;
    const b = state.map.getBounds();
    $("toolboxLog").textContent = "正在拉取 OSM 数据...";
    try {
      const res = await api("/api/toolbox/osm", {
        method: "POST",
        body: JSON.stringify({ bbox: [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()], category: $("osmCategory").value }),
      });
      if (res.output) {
        if (res.geojson) state.geojsonCache.set(res.output, res.geojson);
        registerProducedLayer(res.output, `OSM_${res.category}`);
        await syncMapLayers();
      }
      $("toolboxLog").textContent = `✓ 拉取完成 (${res.feature_count} 个要素): ${res.output}`;
    } catch (err) {
      $("toolboxLog").textContent = `✕ 拉取失败: ${err.message}`;
    }
  });

  $("quickModelSelect").addEventListener("change", async (e) => {
    const found = state.config?.providers?.find((x) => x.id === e.target.value);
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

  $("btnRunScript").addEventListener("click", async () => {
    const code = $("scriptEditor").value.trim();
    if (!code) return;
    $("terminalOut").textContent = "运行中...";
    const res = await api("/api/script/run", { method: "POST", body: JSON.stringify({ code }) });
    $("terminalOut").textContent = `[exit=${res.returncode}]\n${res.stdout || ""}${res.stderr ? `\n[STDERR]\n${res.stderr}` : ""}`;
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
