<script setup lang="ts">
import { nextTick, onMounted, ref, watch } from "vue";

const props = defineProps<{
  markdown: string;
}>();

interface Segment {
  kind: "markdown" | "mermaid";
  content: string;
  id: string;
}

const segments = ref<Segment[]>([]);
const renderedSvgs = ref<Record<string, string>>({});
const mermaidErrors = ref<Record<string, string>>({});
const copiedId = ref<string>("");

let renderSeq = 0;

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatInline(escaped: string): string {
  return escaped
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>");
}

function renderMarkdownBlock(raw: string): string {
  const lines = escapeHtml(raw).split("\n");
  const out: string[] = [];
  let inUl = false;
  let inCode = false;
  let codeLines: string[] = [];
  let tableRows: string[][] = [];

  const flushList = () => {
    if (inUl) {
      out.push("</ul>");
      inUl = false;
    }
  };
  const flushTable = () => {
    if (!tableRows.length) return;
    const header = tableRows[0];
    const body = tableRows.slice(1).filter(
      (r) => !r.every((cell) => /^:?-{2,}:?$/.test(cell.trim())),
    );
    out.push("<table><thead><tr>");
    for (const cell of header) out.push(`<th>${formatInline(cell.trim())}</th>`);
    out.push("</tr></thead><tbody>");
    for (const row of body) {
      out.push("<tr>");
      for (const cell of row) out.push(`<td>${formatInline(cell.trim())}</td>`);
      out.push("</tr>");
    }
    out.push("</tbody></table>");
    tableRows = [];
  };

  for (const line of lines) {
    const trimmed = line.trim();
    if (trimmed.startsWith("```")) {
      flushList();
      flushTable();
      if (!inCode) {
        inCode = true;
        codeLines = [];
      } else {
        out.push(`<pre><code>${codeLines.join("\n")}</code></pre>`);
        inCode = false;
        codeLines = [];
      }
      continue;
    }
    if (inCode) {
      codeLines.push(line);
      continue;
    }
    if (trimmed.startsWith("|") && trimmed.endsWith("|")) {
      flushList();
      const cells = trimmed.slice(1, -1).split("|");
      tableRows.push(cells);
      continue;
    } else {
      flushTable();
    }

    if (!trimmed) {
      flushList();
      continue;
    }
    if (/^####\s+/.test(trimmed)) {
      flushList();
      out.push(`<h5>${formatInline(trimmed.replace(/^####\s+/, ""))}</h5>`);
    } else if (/^###\s+/.test(trimmed)) {
      flushList();
      out.push(`<h4>${formatInline(trimmed.replace(/^###\s+/, ""))}</h4>`);
    } else if (/^##\s+/.test(trimmed)) {
      flushList();
      out.push(`<h3>${formatInline(trimmed.replace(/^##\s+/, ""))}</h3>`);
    } else if (/^#\s+/.test(trimmed)) {
      flushList();
      out.push(`<h2>${formatInline(trimmed.replace(/^#\s+/, ""))}</h2>`);
    } else if (/^[-*]\s+/.test(trimmed)) {
      if (!inUl) {
        out.push("<ul>");
        inUl = true;
      }
      out.push(`<li>${formatInline(trimmed.replace(/^[-*]\s+/, ""))}</li>`);
    } else {
      flushList();
      out.push(`<p>${formatInline(trimmed)}</p>`);
    }
  }
  if (inCode && codeLines.length) {
    out.push(`<pre><code>${codeLines.join("\n")}</code></pre>`);
  }
  flushList();
  flushTable();
  return out.join("\n");
}

function splitSegments(md: string): Segment[] {
  const result: Segment[] = [];
  const regex = /```mermaid\s*\n([\s\S]*?)```/gi;
  let lastIndex = 0;
  let idx = 0;
  let match: RegExpExecArray | null;
  while ((match = regex.exec(md)) !== null) {
    if (match.index > lastIndex) {
      result.push({
        kind: "markdown",
        content: md.slice(lastIndex, match.index),
        id: `md-${idx++}`,
      });
    }
    result.push({
      kind: "mermaid",
      content: match[1].trim(),
      id: `mmd-${idx++}`,
    });
    lastIndex = regex.lastIndex;
  }
  if (lastIndex < md.length) {
    result.push({
      kind: "markdown",
      content: md.slice(lastIndex),
      id: `md-${idx++}`,
    });
  }
  return result;
}

async function renderDiagrams() {
  const currentSeq = ++renderSeq;
  const parsed = splitSegments(props.markdown || "");
  segments.value = parsed;
  renderedSvgs.value = {};
  mermaidErrors.value = {};

  const mermaidBlocks = parsed.filter((s) => s.kind === "mermaid");
  if (!mermaidBlocks.length) return;

  await nextTick();
  try {
    const mod = await import("mermaid");
    const mermaid = mod.default;
    mermaid.initialize({
      startOnLoad: false,
      securityLevel: "strict",
      theme: "base",
      themeVariables: {
        primaryColor: "#f6ebe4",
        primaryBorderColor: "#b85332",
        primaryTextColor: "#1f1b16",
        secondaryColor: "#f3efe8",
        tertiaryColor: "#fffdf9",
        lineColor: "#7a6f64",
        pie1: "#4d7c5d",
        pie2: "#b85332",
        pie3: "#c98a3c",
        pie4: "#8f857b",
        pieStrokeColor: "#fffdf9",
        pieTitleTextColor: "#1f1b16",
        pieSectionTextColor: "#ffffff",
        fontFamily: "Inter, -apple-system, BlinkMacSystemFont, sans-serif",
      },
    });
    for (const block of mermaidBlocks) {
      if (currentSeq !== renderSeq) return;
      try {
        const uid = `sc-mmd-${currentSeq}-${block.id}`;
        const { svg } = await mermaid.render(uid, block.content);
        if (currentSeq !== renderSeq) return;
        renderedSvgs.value = { ...renderedSvgs.value, [block.id]: svg };
      } catch (err) {
        const msg = err instanceof Error ? err.message : "图表语法解析失败，已回退显示源码";
        mermaidErrors.value = { ...mermaidErrors.value, [block.id]: msg };
      }
    }
  } catch {
    for (const block of mermaidBlocks) {
      mermaidErrors.value = { ...mermaidErrors.value, [block.id]: "Mermaid 渲染器加载失败" };
    }
  }
}

async function copyCode(id: string, text: string) {
  try {
    await navigator.clipboard.writeText(text);
    copiedId.value = id;
    setTimeout(() => {
      if (copiedId.value === id) copiedId.value = "";
    }, 1600);
  } catch {
    // ignore clipboard restrictions
  }
}

watch(
  () => props.markdown,
  () => {
    void renderDiagrams();
  },
);

onMounted(() => {
  void renderDiagrams();
});
</script>

<template>
  <div class="mmd-preview">
    <template v-for="seg in segments" :key="seg.id">
      <div
        v-if="seg.kind === 'markdown'"
        class="md-chunk"
        v-html="renderMarkdownBlock(seg.content)"
      ></div>
      <div v-else class="diagram-card">
        <div class="diagram-head">
          <span class="diagram-tag">Mermaid 图表</span>
          <button type="button" class="copy-btn" @click="copyCode(seg.id, seg.content)">
            {{ copiedId === seg.id ? "已复制" : "复制源码" }}
          </button>
        </div>
        <div
          v-if="renderedSvgs[seg.id]"
          class="diagram-svg"
          v-html="renderedSvgs[seg.id]"
        ></div>
        <div v-else class="diagram-fallback">
          <div v-if="mermaidErrors[seg.id]" class="fallback-note">
            已回退为源码视图（{{ mermaidErrors[seg.id] }}）
          </div>
          <pre><code>{{ seg.content }}</code></pre>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.mmd-preview {
  padding: 16px 18px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  font-size: 13.5px;
  line-height: 1.65;
  max-height: 680px;
  overflow-y: auto;
}
.md-chunk :deep(h2),
.md-chunk :deep(h3),
.md-chunk :deep(h4),
.md-chunk :deep(h5) {
  margin: 14px 0 6px;
  color: var(--text-1);
}
.md-chunk :deep(p) {
  margin: 6px 0;
}
.md-chunk :deep(ul) {
  margin: 4px 0 8px;
  padding-left: 20px;
}
.md-chunk :deep(pre) {
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--surface-1);
  border: 1px solid var(--border-subtle);
  overflow-x: auto;
  font-size: 12px;
}
.md-chunk :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 10px 0;
  background: var(--surface-1);
  font-size: 12.5px;
}
.md-chunk :deep(th),
.md-chunk :deep(td) {
  border: 1px solid var(--border-subtle);
  padding: 6px 10px;
  text-align: left;
}
.md-chunk :deep(th) {
  background: var(--surface-2);
  font-weight: 600;
}
.diagram-card {
  margin: 12px 0;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-subtle);
  background: var(--surface-1);
  overflow: hidden;
}
.diagram-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 6px 10px;
  background: var(--surface-2);
  border-bottom: 1px solid var(--border-subtle);
}
.diagram-tag {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-2);
}
.copy-btn {
  padding: 2px 8px;
  font-size: 11.5px;
}
.diagram-svg {
  padding: 14px;
  overflow-x: auto;
  display: flex;
  justify-content: center;
}
.diagram-svg :deep(svg) {
  max-width: 100%;
  height: auto;
}
.diagram-fallback {
  padding: 10px 12px;
}
.fallback-note {
  font-size: 11.5px;
  color: var(--warn);
  margin-bottom: 6px;
}
.diagram-fallback pre {
  margin: 0;
  overflow-x: auto;
  font-size: 12px;
}
</style>
