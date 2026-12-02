const $ = (id) => document.getElementById(id);

const appState = {
  lastCheckup: null,
  lastAnalysis: null,
  presets: [],
};

async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json();
  if (!res.ok) {
    throw new Error(data.detail || data.error || res.statusText);
  }
  return data;
}

function setGlobalStatus(text) {
  $("statusGlobal").textContent = text;
}

function switchCabin(name) {
  const map = {
    checkup: { tab: "tabCheckup", panel: "cabinCheckup" },
    analyze: { tab: "tabAnalyze", panel: "cabinAnalyze" },
    carto: { tab: "tabCarto", panel: "cabinCarto" },
  };
  Object.entries(map).forEach(([key, ids]) => {
    const active = key === name;
    $(ids.tab).classList.toggle("active", active);
    $(ids.tab).setAttribute("aria-selected", String(active));
    $(ids.panel).hidden = !active;
  });
}

function toggleTheme() {
  const meta = document.querySelector('meta[name="color-scheme"]');
  const sysDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
  const stored = localStorage.getItem("color-scheme");
  const currentDark = stored ? stored === "dark" : sysDark;
  const target = currentDark ? "light" : "dark";
  const matchesSystem = (target === "dark") === sysDark;
  try {
    if (matchesSystem) {
      localStorage.removeItem("color-scheme");
      meta.content = "light dark";
    } else {
      localStorage.setItem("color-scheme", target);
      meta.content = target;
    }
  } catch (_) {
    meta.content = target;
  }
}

async function refreshCapabilities() {
  setGlobalStatus("正在探测本机 GIS 工具链能力...");
  try {
    const data = await apiFetch("/api/capabilities?fast=true");
    const arc = data.engines.arcgis_pro;
    const qgis = data.engines.qgis;
    const gdal = data.engines.gdal;

    $("dotArcpy").className = `dot ${arc.available ? "ok" : "warn"}`;
    $("statusArcpy").textContent = arc.available ? "ArcGIS Pro: Ready" : "ArcGIS Pro: 降级";

    $("dotQgis").className = `dot ${qgis.available ? "ok" : "warn"}`;
    $("statusQgis").textContent = qgis.available ? "QGIS: Ready" : "QGIS: 未检出";

    $("statusGdal").textContent = gdal.available ? "GDAL/OGR: Ready" : "GDAL: 轻量模式";
    setGlobalStatus(`主推引擎: ${data.recommended_primary}`);
  } catch (err) {
    setGlobalStatus(`探测失败: ${err.message}`);
  }
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;");
}

async function handleCheckup() {
  const folder = $("inputFolder").value.trim();
  if (!folder) {
    setGlobalStatus("请先输入本地项目文件夹路径");
    return;
  }
  setGlobalStatus("正在执行空间体检...");
  try {
    const report = await apiFetch("/api/checkup", {
      method: "POST",
      body: JSON.stringify({ folder }),
    });
    appState.lastCheckup = report;

    $("checkupStatsBadge").textContent =
      `共 ${report.total_assets} 项 | 栅格 ${report.counts.raster} · 矢量 ${report.counts.vector} · 表格 ${report.counts.table}`;
    $("statusCrs").textContent = report.crs_summary.length
      ? `CRS: ${report.crs_summary[0]}`
      : "CRS: 未检出投影信息";

    $("checkupAlerts").innerHTML = report.alerts.length
      ? report.alerts
          .map(
            (a) =>
              `<div class="alert-item ${escapeHtml(a.level)}"><strong>[${escapeHtml(a.code)}] ${escapeHtml(a.target)}</strong><div>${escapeHtml(a.message)}</div><div class="muted">建议：${escapeHtml(a.suggestion)}</div></div>`
          )
          .join("")
      : `<div class="alert-item INFO">未发现坐标系冲突或明显表格空值隐患。</div>`;

    $("checkupAssets").innerHTML = report.assets.length
      ? report.assets
          .slice(0, 40)
          .map(
            (a) =>
              `<div class="asset-item"><strong>${escapeHtml(a.name)}</strong> <span class="mono-badge">${escapeHtml(a.category)}</span> ${a.crs_name ? `<span class="mono-text">${escapeHtml(a.crs_name)}</span>` : ""}</div>`
          )
          .join("")
      : `<div class="empty-state">目录内未识别到受支持的 GIS 数据资产。</div>`;

    if (report.extracted_task_preview && !$("inputQuery").value.trim()) {
      $("inputQuery").value = report.extracted_task_preview;
    }
    setGlobalStatus("空间体检完成");
  } catch (err) {
    setGlobalStatus(`体检失败: ${err.message}`);
  }
}

async function handleBenchmarkDiff() {
  const reference_path = $("inputRefPath").value.trim();
  const candidate_path = $("inputCandPath").value.trim();
  if (!reference_path || !candidate_path) {
    setGlobalStatus("请同时填写基准文件与待校验文件路径");
    return;
  }
  setGlobalStatus("正在执行结果比对校验...");
  try {
    const res = await apiFetch("/api/benchmark/diff", {
      method: "POST",
      body: JSON.stringify({ reference_path, candidate_path }),
    });
    $("diffOutput").innerHTML = `
      <div class="alert-item ${res.overall_status === "FAIL" ? "ERROR" : "INFO"}">
        <strong>综合校验结论：${escapeHtml(res.overall_status)}</strong>（已写入记忆 ID: <code>${escapeHtml(res.memory_record_id || "-")}</code>）
        ${res.items
          .map(
            (i) =>
              `<div>• <code>${escapeHtml(i.metric)}</code>: 基准=${escapeHtml(i.reference_value)} / 新值=${escapeHtml(i.candidate_value)} → <strong>${escapeHtml(i.status)}</strong>（${escapeHtml(i.note)}）</div>`
          )
          .join("")}
      </div>`;
    setGlobalStatus(`比对完成: ${res.overall_status}`);
  } catch (err) {
    setGlobalStatus(`比对失败: ${err.message}`);
  }
}

async function handleAnalyze() {
  const query = $("inputQuery").value.trim();
  if (!query) {
    setGlobalStatus("请先输入分析目标或题面");
    return;
  }
  setGlobalStatus("正在检索知识本体、反例护栏与记忆库...");
  try {
    const report = await apiFetch("/api/analyze", {
      method: "POST",
      body: JSON.stringify({ query, checkup_summary: appState.lastCheckup }),
    });
    appState.lastAnalysis = report;

    $("analyzeGuardBadge").textContent = `证据 ${report.evidence_chain.length} 条 | 反例拦截 ${report.anti_pattern_alerts.length}`;
    $("analyzeGuardBanner").textContent = report.hallucination_guard;
    $("analyzeGuardBanner").classList.add("visible");

    $("antiPatternBox").innerHTML = report.anti_pattern_alerts
      .map(
        (ap) =>
          `<div class="alert-item ERROR"><strong>反例护栏已拦截：${escapeHtml(ap.wrong_category)}</strong><div>${escapeHtml(ap.message)}</div></div>`
      )
      .join("");

    $("stepsBox").innerHTML = report.recommended_steps.length
      ? report.recommended_steps
          .map(
            (s) => `
            <div class="step-item">
              <div class="step-title">Step ${s.order} · ${escapeHtml(s.title)}</div>
              <div class="route-line"><span class="route-tag">[ArcGIS Pro]</span>${escapeHtml(s.arcgis_pro_path)}</div>
              <div class="route-line"><span class="route-tag">[QGIS 替代]</span>${escapeHtml(s.qgis_path)}</div>
              <div class="muted" style="margin-top:6px;">避坑检查：${s.checks.map(escapeHtml).join("；")}</div>
            </div>`
          )
          .join("")
      : `<div class="empty-state">未命中明确领域模板，请补充具体 GIS 指标或数据类型。</div>`;

    $("confirmBox").innerHTML = report.confirmation_checklist.length
      ? `<h3>人工确认清单（防幻觉约束）</h3>` +
        report.confirmation_checklist.map((c) => `<div class="alert-item">${escapeHtml(c)}</div>`).join("")
      : "";

    $("evidenceBox").innerHTML = report.evidence_chain.length
      ? `<h3>可回溯证据链（Provenance）</h3>` +
        report.evidence_chain
          .slice(0, 8)
          .map(
            (e) =>
              `<div class="asset-item"><span class="mono-badge">${escapeHtml(e.source_type)}</span> <strong>${escapeHtml(e.title)}</strong><div class="muted">${escapeHtml(e.excerpt)}</div></div>`
          )
          .join("")
      : "";

    setGlobalStatus("防幻觉分析完成");
  } catch (err) {
    setGlobalStatus(`分析失败: ${err.message}`);
  }
}

async function handleIndexReflections() {
  const dir = $("inputReflectionDir").value.trim();
  if (!dir) {
    setGlobalStatus("请填写 Markdown 反思目录路径");
    return;
  }
  setGlobalStatus("正在索引反思文档...");
  try {
    const res = await apiFetch("/api/memory/index-reflections", {
      method: "POST",
      body: JSON.stringify({ directories: [dir] }),
    });
    $("reflectionIndexStatus").textContent = `已索引 ${res.file_count} 篇文档 / ${res.section_count} 个章节`;
    setGlobalStatus("反思库索引更新完成");
  } catch (err) {
    setGlobalStatus(`索引失败: ${err.message}`);
  }
}

async function handleExportArcPy() {
  const steps = appState.lastAnalysis
    ? appState.lastAnalysis.recommended_steps.map((s) => `${s.title} (${s.arcgis_pro_path})`)
    : ["统一投影坐标系", "执行核心空间分析", "输出统计与专题图层"];
  const workspace = $("inputFolder").value.trim() || "outputs";
  try {
    const res = await apiFetch("/api/export/arcpy", {
      method: "POST",
      body: JSON.stringify({
        task_title: ($("inputQuery").value.trim() || "GIS 科研分析流程").slice(0, 48),
        workspace,
        steps,
      }),
    });
    $("arcpyCodeBox").textContent = res.script;
    setGlobalStatus("已生成可复现 ArcPy 脚本模板");
  } catch (err) {
    setGlobalStatus(`导出脚本失败: ${err.message}`);
  }
}

async function loadCartographyCatalog() {
  try {
    const data = await apiFetch("/api/cartography/catalog");
    appState.presets = data.presets;
    $("cartoPreset").innerHTML = data.presets
      .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`)
      .join("");
    $("cartoPalette").innerHTML = data.palettes
      .map((p) => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`)
      .join("");
  } catch (_) {}
}

async function handleRenderCarto() {
  setGlobalStatus("正在渲染科研版面预览并生成原生 .aprx 脚本...");
  try {
    const payload = {
      title: $("cartoTitle").value.trim() || "研究区空间格局专题图",
      subtitle: $("cartoSubtitle").value.trim(),
      preset_id: $("cartoPreset").value || "acta_geographica",
      palette_id: $("cartoPalette").value || "prussian_atlas",
      classes: Number($("cartoClasses").value) || 5,
      export_dpi: Number($("cartoDpi").value) || 600,
      target_layer_path: $("cartoLayerPath").value.trim(),
      show_graticule: $("chkGraticule").checked,
      show_north_arrow: $("chkNorth").checked,
      show_scalebar: $("chkScale").checked,
      show_inset_hist: $("chkInsetHist").checked,
    };
    const res = await apiFetch("/api/cartography/render", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    const img = $("cartoPreviewImg");
    img.src = `${res.preview_url}?t=${Date.now()}`;
    img.hidden = false;
    $("cartoPlaceholder").hidden = true;
    $("cartoMetaBadge").textContent = `${res.preset.width_mm} × ${res.preset.height_mm} mm · ${payload.export_dpi} DPI`;
    $("cartoArtifacts").innerHTML = `
      <div class="alert-item INFO">
        <strong>已产出出版级资产：</strong>
        <div>• 矢量 PDF：<code>${escapeHtml(res.publication_pdf)}</code></div>
        <div>• 原生 ArcGIS Pro CIM 脚本：<code>${escapeHtml(res.native_aprx_script)}</code></div>
      </div>`;
    setGlobalStatus("科研出图预览与原生脚本已更新");
  } catch (err) {
    setGlobalStatus(`渲染失败: ${err.message}`);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  $("tabCheckup").addEventListener("click", () => switchCabin("checkup"));
  $("tabAnalyze").addEventListener("click", () => switchCabin("analyze"));
  $("tabCarto").addEventListener("click", () => switchCabin("carto"));

  $("btnThemeToggle").addEventListener("click", toggleTheme);
  $("btnProbeCaps").addEventListener("click", refreshCapabilities);
  $("btnRunCheckup").addEventListener("click", handleCheckup);
  $("btnSendToAnalyze").addEventListener("click", () => switchCabin("analyze"));
  $("btnRunDiff").addEventListener("click", handleBenchmarkDiff);
  $("btnRunAnalyze").addEventListener("click", handleAnalyze);
  $("btnIndexReflections").addEventListener("click", handleIndexReflections);
  $("btnExportArcPy").addEventListener("click", handleExportArcPy);
  $("btnRenderCarto").addEventListener("click", handleRenderCarto);

  refreshCapabilities();
  loadCartographyCatalog();
});
