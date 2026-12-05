/*!
 * Terails — AI 助手回复排版规范化（reply_format.js）
 *
 * 目的：把 Agent 回推的纯文本回复渲染成有层级的块结构，而不是"整段 <p> + <br/>"。
 * 纯函数、无依赖、不碰 DOM，可被 app.js 直接调用，也可在 node 下单测。
 *
 * 块的类型：
 *   title    —— 【…】或 **…** 独占一行的小节标题
 *   lead     —— 首个内容块，渲染为结论卡（左侧强调竖线）
 *   para     —— 段落（内部软换行保留为 <br/>）
 *   list     —— 有序（1. / ①）或无序（- / · / •）
 *   code     —— ``` 围栏代码块
 *
 * 用法：
 *   window.TerailsReply.renderReplyHtml(text)  -> 一段 HTML（不含外层容器）
 *   window.TerailsReply.formatAgentReply(text) -> {blocks, chars, collapsed}
 */
(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (root) root.TerailsReply = api;
})(typeof window !== "undefined" ? window : null, function () {
  "use strict";

  const CN_ORDINAL = "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳";
  // 超过这个字数就把后半段折进「展开全文」，避免窄面板里一屏读不完
  const COLLAPSE_CHARS = 520;
  const LEAD_BUDGET = 260;

  function escapeHtml(text) {
    return String(text == null ? "" : text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  /* ---------------------------------------------------------------- 行内 */

  const TOKEN_RE = /`([^`]+)`/g;
  const COMMIT_RE = /\b([0-9a-f]{7,40})\b/g;
  const REF_RE = /\b([A-T]-\d{2}(?:\/R\d+(?:-修正)?)?)\b/g;
  const STRONG_RE = /\*\*([^*]+)\*\*/g;

  /** 行内格式：先把 `code` 抽成占位符，再处理哈希/编号引用/加粗，最后还原。 */
  function inline(raw) {
    const codes = [];
    let out = escapeHtml(raw).replace(TOKEN_RE, function (_, body) {
      codes.push(body);
      return "@@C" + (codes.length - 1) + "@@";
    });
    out = out.replace(COMMIT_RE, '<code class="tok-commit">$1</code>');
    out = out.replace(REF_RE, '<code class="tok-ref">$1</code>');
    out = out.replace(STRONG_RE, "<strong>$1</strong>");
    out = out.replace(/@@C(\d+)@@/g, function (_, i) {
      return '<code class="tok-inline">' + codes[Number(i)] + "</code>";
    });
    return out;
  }

  /* ---------------------------------------------------------------- 判型 */

  function listMarker(line) {
    const trimmed = line.trim();
    let m = trimmed.match(/^([-*·•])\s+(.+)$/);
    if (m) return { ordered: false, text: m[2] };
    m = trimmed.match(/^(\d+)[.、)]\s+(.+)$/);
    if (m) return { ordered: true, text: m[2] };
    m = trimmed.match(new RegExp("^([" + CN_ORDINAL + "])\\s*(.+)$"));
    if (m) return { ordered: true, text: m[2] };
    return null;
  }

  function titleOf(line) {
    const trimmed = line.trim();
    let m = trimmed.match(/^#{1,4}\s+(.+)$/);
    if (m) return m[1].trim();
    m = trimmed.match(/^【([^】]+)】\s*(.*)$/);
    if (m) return { text: m[1].trim(), rest: m[2].trim() };
    m = trimmed.match(/^\*\*([^*]+)\*\*\s*$/);
    if (m) return m[1].trim();
    return null;
  }

  function isFence(line) {
    return /^\s*```/.test(line);
  }

  /* ---------------------------------------------------------------- 分块 */

  function formatAgentReply(text) {
    const src = String(text == null ? "" : text)
      .replace(/\r\n?/g, "\n")
      .replace(/\t/g, "  ")
      .trim();
    const lines = src ? src.split("\n") : [];
    const blocks = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];

      if (!line.trim()) {
        i += 1;
        continue;
      }

      if (isFence(line)) {
        const lang = (line.trim().slice(3) || "").trim();
        const body = [];
        i += 1;
        while (i < lines.length && !isFence(lines[i])) {
          body.push(lines[i]);
          i += 1;
        }
        i += 1; // 跳过收尾围栏
        blocks.push({ type: "code", lang: lang, text: body.join("\n") });
        continue;
      }

      const title = titleOf(line);
      if (title) {
        if (typeof title === "string") {
          blocks.push({ type: "title", text: title, rest: "" });
        } else {
          blocks.push({ type: "title", text: title.text, rest: title.rest });
        }
        i += 1;
        continue;
      }

      const marker = listMarker(line);
      if (marker) {
        const items = [];
        let ordered = marker.ordered;
        while (i < lines.length) {
          const cur = listMarker(lines[i]);
          if (!cur) break;
          if (cur.ordered !== ordered && items.length) break;
          ordered = cur.ordered;
          // 续行：下一行既不是列表也不是空行，则并入当前条目
          let item = cur.text;
          i += 1;
          while (i < lines.length && lines[i].trim() && !listMarker(lines[i]) && !titleOf(lines[i])) {
            item += " " + lines[i].trim();
            i += 1;
          }
          items.push(item);
        }
        blocks.push({ type: "list", ordered: ordered, items: items });
        continue;
      }

      // 普通段落：吃到空行或遇到其它块型为止
      const para = [];
      while (
        i < lines.length &&
        lines[i].trim() &&
        !isFence(lines[i]) &&
        !listMarker(lines[i]) &&
        !titleOf(lines[i])
      ) {
        para.push(lines[i].trim());
        i += 1;
      }
      if (para.length) blocks.push({ type: "para", lines: para });
    }

    // 首块若为段落/标题，标记为结论位
    let lead = -1;
    for (let k = 0; k < blocks.length; k += 1) {
      if (blocks[k].type === "para" || blocks[k].type === "title") {
        lead = k;
        break;
      }
      if (blocks[k].type !== "code") break;
    }
    if (lead >= 0) blocks[lead].lead = true;

    // 长文折叠：结论位之后累计超过预算的部分折进 details
    let collapsed = false;
    let used = 0;
    let cut = blocks.length;
    for (let k = 0; k < blocks.length; k += 1) {
      const b = blocks[k];
      const size =
        b.type === "list" ? b.items.join("").length : b.type === "code" ? b.text.length : (b.lines || [b.text || "", b.rest || ""]).join("").length;
      used += size;
      if (used > LEAD_BUDGET && k > lead) {
        cut = k;
        break;
      }
    }
    if (cut < blocks.length && src.length > COLLAPSE_CHARS) collapsed = true;

    return {
      blocks: collapsed ? blocks.slice(0, cut) : blocks,
      tail: collapsed ? blocks.slice(cut) : [],
      chars: src.length,
      collapsed: collapsed,
      headCharCount: collapsed ? blocks.slice(0, cut).reduce(countBlock, 0) : src.length,
    };
  }

  function countBlock(sum, b) {
    if (b.type === "list") return sum + b.items.join("").length;
    if (b.type === "code") return sum + b.text.length;
    return sum + (b.lines || [b.text || "", b.rest || ""]).join("").length;
  }

  /* ---------------------------------------------------------------- 出 HTML */

  function blockHtml(b) {
    if (b.type === "title") {
      const cls = b.lead ? "reply-title is-lead" : "reply-title";
      const head = '<div class="' + cls + '">' + inline(b.text) + "</div>";
      return head + (b.rest ? '<p class="reply-lead-text">' + inline(b.rest) + "</p>" : "");
    }
    if (b.type === "list") {
      const tag = b.ordered ? "ol" : "ul";
      const cls = b.lead ? "reply-list is-lead" : "reply-list";
      const items = b.items.map((it) => "<li>" + inline(it) + "</li>").join("");
      return "<" + tag + ' class="' + cls + '">' + items + "</" + tag + ">";
    }
    if (b.type === "code") {
      const cls = b.lang ? ' class="language-' + escapeHtml(b.lang) + '"' : "";
      return '<pre class="reply-code"><code' + cls + ">" + escapeHtml(b.text) + "</code></pre>";
    }
    const cls = b.lead ? ' class="reply-lead-text"' : "";
    return "<p" + cls + ">" + b.lines.map(inline).join("<br/>") + "</p>";
  }

  function renderReplyHtml(text) {
    const f = formatAgentReply(text);
    let html = f.blocks.map(blockHtml).join("");
    if (f.collapsed && f.tail.length) {
      html +=
        '<details class="reply-more"><summary>展开全文（共 ' +
        f.chars +
        " 字，已折叠 " +
        (f.chars - f.headCharCount) +
        " 字）</summary>" +
        f.tail.map(blockHtml).join("") +
        "</details>";
    }
    return html;
  }

  return {
    version: "1.0.0",
    formatAgentReply: formatAgentReply,
    renderReplyHtml: renderReplyHtml,
    escapeHtml: escapeHtml,
  };
});
