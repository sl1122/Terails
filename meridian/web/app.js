const $ = (id) => document.getElementById(id);

const BASEMAPS = {
  carto_dark: {
    version: 8,
    sources: {
      tiles: {
        type: "raster",
        tiles: ["https://a.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}@2x.png"],
        tileSize: 256,
        attribution: "© CARTO © OSM",
      },
    },
    layers: [{ id: "base", type: "raster", source: "tiles" }],
  },
  carto_light: {
    version: 8,
    sources: {
      tiles: {
        type: "raster",
        tiles: ["https://a.basemaps.cartocdn.com/light_all/{z}/{x}/{y}@2x.png"],
        tileSize: 256,
        attribution: "© CARTO © OSM",
      },
    },
    layers: [{ id: "base", type: "raster", source: "tiles" }],
  },
  esri_sat: {
    version: 8,
    sources: {
      tiles: {
        type: "raster",
        tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
        tileSize: 256,
        attribution: "© Esri",
      },
    },
    layers: [{ id: "base", type: "raster", source: "tiles" }],
  },
  osm: {
    version: 8,
    sources: {
      tiles: {
        type: "raster",
        tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
        tileSize: 256,
        attribution: "© OpenStreetMap",
      },
    },
    layers: [{ id: "base", type: "raster", source: "tiles" }],
  },
};

const LAYER_COLORS = ["#79b791", "#60a5fa", "#f59e0b", "#e07a5f", "#a78bfa", "#2dd4bf"];

const state = {
  workspace: null,
  checkedPaths: new Set(),
  geojsonCache: new Map(),
  map: null,
  config: null,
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

function setStatus(msg) {
  $("sbMsg").textContent = msg;
}

function escapeHtml(s) {
  return String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

function initMapLibre() {
  if (typeof maplibregl === "undefined") {
    $("maplibreCanvas").innerHTML = `<div class="empty-tip" style="margin:auto;padding-top:120px;">离线模式下无法加载在线底图引擎，可直接切至「出版布局」渲染本地真实图层。</div>`;
    return;
  }
  state.map = new maplibregl.Map({
    container: "maplibreCanvas",
    style: BASEMAPS.carto_dark,
    center: [114.25, 22.72],
    zoom: 10,
  });
  state.map.addControl(new maplibregl.NavigationControl({ showCompass: true }), "top-right");
  state.map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-left");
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
}

function switchTopTab(name) {
  const map = {
    interactive: ["tabInteractive", "viewInteractive"],
    publication: ["tabPublication", "viewPublication"],
    table: ["tabTable", "viewTable"],
    script: ["tabScript", "viewScript"],
  };
  Object.entries(map).forEach(([k, [tab, view]]) => {
    const on = k === name;
    $(tab).classList.toggle("active", on);
    $(view).hidden = !on;
  });
  if (name === "interactive" && state.map) {
    setTimeout(() => state.map.resize(), 40);
  }
}

function toggleCopilot() {
  const hidden = $("copilotPane").hidden;
  $("copilotPane").hidden = !hidden;
  $("shellGrid").classList.toggle("copilot-collapsed", !hidden);
  if (state.map) setTimeout(() => state.map.resize(), 60);
}

function toggleTheme() {
  const meta = document.querySelector('meta[name="color-scheme"]');
  const next = meta.content === "light" ? "dark" : "light";
  meta.content = next;
  try {
    localStorage.setItem("meridian-scheme", next);
  } catch (_) {}
}

async function syncMapLayers() {
  if (!state.map || !state.map.isStyleLoaded()) return;

  // 清除旧用户图层
  for (const id of state.map.getStyle().layers.map((l) => l.id)) {
    if (id.startsWith("meridian_lyr_")) state.map.removeLayer(id);
  }
  for (const sid of Object.keys(state.map.getStyle().sources)) {
    if (sid.startsWith("meridian_src_")) state.map.removeSource(sid);
  }

  let idx = 0;
  for (const path of state.checkedPaths) {
    try {
      let gj = state.geojsonCache.get(path);
      if (!gj) {
        gj = await api("/api/map/geojson", { method: "POST", body: JSON.stringify({ path }) });
        state.geojsonCache.set(path, gj);
      }
      const srcId = `meridian_src_${idx}`;
      const color = LAYER_COLORS[idx % LAYER_COLORS.length];
      state.map.addSource(srcId, { type: "geojson", data: gj });

      const firstType = gj.features?.[0]?.geometry?.type || "";
      if (firstType.includes("Polygon")) {
        state.map.addLayer({
          id: `meridian_lyr_fill_${idx}`,
          type: "fill",
          source: srcId,
          paint: { "fill-color": color, "fill-opacity": idx === 0 ? 0.16 : 0.48 },
        });
        state.map.addLayer({
          id: `meridian_lyr_line_${idx}`,
          type: "line",
          source: srcId,
          paint: { "line-color": color, "line-width": 1.2 },
        });
      } else if (firstType.includes("Line")) {
        state.map.addLayer({
          id: `meridian_lyr_line_${idx}`,
          type: "line",
          source: srcId,
          paint: { "line-color": "#94a3b8", "line-width": 1.0, "line-opacity": 0.75 },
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
}

function fitMapToLoadedLayers() {
  if (!state.map || typeof maplibregl === "undefined") return;
  const bounds = new maplibregl.LngLatBounds();
  let hasAny = false;
  for (const path of state.checkedPaths) {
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
        } else if (Array.isArray(c)) {
          c.forEach(walk);
        }
      };
      walk(g.coordinates);
    }
  }
  if (hasAny) {
    state.map.fitBounds(bounds, { padding: 48, duration: 500 });
  }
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
  setStatus("正在扫描工作区...");
  try {
    const data = await api("/api/workspace/scan", { method: "POST", body: JSON.stringify({ folder }) });
    state.workspace = data;
    state.checkedPaths.clear();
    $("workspaceBadge").textContent = data.root;
    $("sbCrs").textContent = data.crs_list.length ? `CRS: ${data.crs_list[0]}` : "CRS: —";

    data.items.filter((i) => i.kind === "vector").slice(0, 4).forEach((v) => state.checkedPaths.add(v.path));
    renderLayerTree();
    populateToolboxSelectors();
    await syncMapLayers();
    setStatus(`已加载 ${data.count} 项空间数据`);
  } catch (err) {
    setStatus(`扫描失败: ${err.message}`);
  }
}

function renderLayerTree() {
  const box = $("layerTree");
  if (!state.workspace?.items?.length) {
    box.innerHTML = `<div class="empty-tip">目录内未识别到 GIS 数据。</div>`;
    return;
  }
  box.innerHTML = state.workspace.items
    .map((item) => {
      const mappable = item.kind === "vector" || item.kind === "table";
      const chk = state.checkedPaths.has(item.path) ? "checked" : "";
      return `
        <div class="tree-row" data-path="${escapeHtml(item.path)}" data-kind="${escapeHtml(item.kind)}">
          ${mappable ? `<input type="checkbox" class="lyr-chk" data-path="${escapeHtml(item.path)}" ${chk} />` : `<span style="width:14px"></span>`}
          <span class="tree-name" title="${escapeHtml(item.path)}">${escapeHtml(item.name)}</span>
          <span class="tree-tag">${escapeHtml(item.geom_type || item.kind)}</span>
        </div>`;
    })
    .join("");

  box.querySelectorAll(".lyr-chk").forEach((el) => {
    el.addEventListener("change", (ev) => {
      ev.stopPropagation();
      const p = el.getAttribute("data-path");
      if (el.checked) state.checkedPaths.add(p);
      else state.checkedPaths.delete(p);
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

function populateToolboxSelectors() {
  const items = state.workspace?.items || [];
  const vecs = items.filter((i) => i.kind === "vector");
  const rasts = items.filter((i) => i.kind === "raster");
  const spatial = [...vecs, ...rasts];
  const optHtml = (list, empty) =>
    list.length
      ? list.map((i) => `<option value="${escapeHtml(i.path)}">${escapeHtml(i.name)}</option>`).join("")
      : `<option value="">${empty}</option>`;

  $("toolReprojInput").innerHTML = optHtml(spatial, "请先打开含矢量/栅格的目录");
  $("toolBufInput").innerHTML = optHtml(vecs, "无矢量图层");
  $("toolClipInput").innerHTML = optHtml(spatial, "无待裁剪图层");
  $("toolClipMask").innerHTML = optHtml(vecs, "无边界矢量");
  $("toolDemInput").innerHTML = optHtml(rasts, "无 DEM 栅格");
}

async function openTable(path) {
  switchTopTab("table");
  try {
    const res = await api("/api/workspace/table", { method: "POST", body: JSON.stringify({ path, limit: 100 }) });
    $("tableMeta").textContent = `${res.name} · ${res.row_count} 行 · ${res.columns.length} 列`;
    const th = `<tr>${res.columns.map((c) => `<th>${escapeHtml(c)}</th>`).join("")}</tr>`;
    const tb = res.rows.map((r) => `<tr>${res.columns.map((c) => `<td>${escapeHtml(r[c])}</td>`).join("")}</tr>`).join("");
    $("tableScroll").innerHTML = `<table class="attr-table"><thead>${th}</thead><tbody>${tb}</tbody></table>`;
  } catch (err) {
    $("tableScroll").innerHTML = `<div class="empty-tip">${escapeHtml(err.message)}</div>`;
  }
}

async function renderPublicationMap() {
  const layers = [...state.checkedPaths].map((p) => ({ path: p, visible: true }));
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
    $("pubOutputPaths").innerHTML = `PDF: ${escapeHtml(res.publication_pdf)}<br/>ArcPy: ${escapeHtml(res.native_aprx_script)}`;
    setStatus("出版级地图与原生 .aprx 脚本已生成");
  } catch (err) {
    setStatus(`生成失败: ${err.message}`);
  }
}

async function runToolboxAction(endpoint, payload, label) {
  $("toolboxLog").textContent = `正在执行 ${label}...`;
  try {
    const res = await api(endpoint, { method: "POST", body: JSON.stringify(payload) });
    $("toolboxLog").textContent = `✓ ${label} 完成\n输出: ${res.output || ""}`;
    if (res.output && (res.output.endsWith(".gpkg") || res.output.endsWith(".geojson"))) {
      state.checkedPaths.add(res.output);
      if (res.geojson) state.geojsonCache.set(res.output, res.geojson);
      await syncMapLayers();
    }
    setStatus(`${label} 完成`);
  } catch (err) {
    $("toolboxLog").textContent = `✕ ${label} 失败: ${err.message}`;
  }
}

async function loadConfigUI() {
  try {
    const cfg = await api("/api/config");
    state.config = cfg;
    $("copilotModelLabel").textContent = cfg.has_api_key ? `AI 辅助 · ${cfg.active_model}` : "AI 辅助 (未配置)";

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
        if (!found) return;
        $("presetProviderSelect").value = pid;
        $("cfgBaseUrl").value = found.base_url;
        $("cfgModel").value = found.model;
        await api("/api/providers/upsert", {
          method: "POST",
          body: JSON.stringify({ id: pid, name: found.name, base_url: found.base_url, model: found.model, activate: true }),
        });
        loadConfigUI();
      });
    });

    $("cfgBaseUrl").value = cfg.active_base_url || "";
    $("cfgModel").value = cfg.active_model || "";

    const cat = await api("/api/map/catalog");
    $("mapPreset").innerHTML = cat.presets.map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`).join("");
    $("mapPalette").innerHTML = cat.palettes.map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`).join("");
  } catch (_) {}
}

async function sendChat() {
  const text = $("chatInput").value.trim();
  if (!text) return;
  $("chatInput").value = "";
  const uDiv = document.createElement("div");
  uDiv.className = "msg user";
  uDiv.textContent = text;
  $("chatMessages").appendChild(uDiv);
  state.chatHistory.push({ role: "user", content: text });
  $("chatHint").textContent = "响应中...";

  try {
    const res = await api("/api/copilot/chat", {
      method: "POST",
      body: JSON.stringify({ messages: state.chatHistory, workspace_context: state.workspace }),
    });
    const aDiv = document.createElement("div");
    aDiv.className = "msg assistant";
    aDiv.textContent = res.reply;
    $("chatMessages").appendChild(aDiv);
    $("chatMessages").scrollTop = $("chatMessages").scrollHeight;
    if (res.ok) state.chatHistory.push({ role: "assistant", content: res.reply });
    if (res.side_effects?.map_patch) {
      const mp = res.side_effects.map_patch;
      if (mp.title) $("mapTitle").value = mp.title;
      if (mp.preset_id) $("mapPreset").value = mp.preset_id;
      if (mp.palette_id) $("mapPalette").value = mp.palette_id;
      await renderPublicationMap();
    }
  } catch (err) {
    const eDiv = document.createElement("div");
    eDiv.className = "msg assistant";
    eDiv.textContent = `请求失败: ${err.message}`;
    $("chatMessages").appendChild(eDiv);
  } finally {
    $("chatHint").textContent = "待命";
  }
}

document.addEventListener("DOMContentLoaded", () => {
  initMapLibre();

  $("actExplorer").addEventListener("click", () => switchRail("explorer"));
  $("actToolbox").addEventListener("click", () => switchRail("toolbox"));
  $("actCarto").addEventListener("click", () => switchRail("carto"));
  $("actSettings").addEventListener("click", () => switchRail("settings"));

  $("tabInteractive").addEventListener("click", () => switchTopTab("interactive"));
  $("tabPublication").addEventListener("click", () => switchTopTab("publication"));
  $("tabTable").addEventListener("click", () => switchTopTab("table"));
  $("tabScript").addEventListener("click", () => switchTopTab("script"));

  $("btnToggleCopilot").addEventListener("click", toggleCopilot);
  $("btnTheme").addEventListener("click", toggleTheme);
  $("btnOpenFolder").addEventListener("click", openFolder);
  $("folderInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.value.trim()) loadWorkspace(e.target.value.trim());
  });

  $("basemapSelect").addEventListener("change", (e) => {
    if (!state.map) return;
    state.map.setStyle(BASEMAPS[e.target.value] || BASEMAPS.carto_dark);
    state.map.once("style.load", syncMapLayers);
  });
  $("btnFitBounds").addEventListener("click", fitMapToLoadedLayers);
  $("btnGoPub").addEventListener("click", renderPublicationMap);
  $("btnRenderPub").addEventListener("click", renderPublicationMap);

  $("btnFetchOsm").addEventListener("click", () => {
    if (!state.map) return;
    const b = state.map.getBounds();
    runToolboxAction("/api/toolbox/osm", { bbox: [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()], category: $("osmCategory").value }, "拉取 OSM 数据");
  });
  $("btnToolReproj").addEventListener("click", () =>
    runToolboxAction("/api/toolbox/reproject", { input_path: $("toolReprojInput").value, target_epsg: $("toolReprojEpsg").value.trim() }, "重投影")
  );
  $("btnToolBuffer").addEventListener("click", () =>
    runToolboxAction("/api/toolbox/buffer", { input_path: $("toolBufInput").value, distance_m: Number($("toolBufDist").value) || 500 }, "缓冲区分析")
  );
  $("btnToolClip").addEventListener("click", () =>
    runToolboxAction("/api/toolbox/clip", { input_path: $("toolClipInput").value, clip_mask_path: $("toolClipMask").value }, "空间裁剪")
  );
  $("btnToolDem").addEventListener("click", () =>
    runToolboxAction("/api/toolbox/dem", { dem_path: $("toolDemInput").value, mode: $("toolDemMode").value }, "DEM 地形分析")
  );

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

  api("/api/toolchain?fast=true").then((d) => {
    $("sbArcpy").classList.toggle("ok", Boolean(d.engines.arcgis_pro.available));
    $("sbQgis").classList.toggle("ok", Boolean(d.engines.qgis.available));
    $("sbGdal").classList.toggle("ok", Boolean(d.engines.gdal.available));
  });
  loadConfigUI();
});
