<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { api } from "../api/client";
import type {
  RequirementAttachment,
  RequirementClarificationAnswer,
  RequirementDocument,
  RequirementWorkspace,
} from "../api/types";
import { useCapabilities } from "../composables/useCapabilities";
import { formatDateTime } from "../utils/time";

const props = defineProps<{
  projectId: string;
}>();

const emit = defineEmits<{
  (e: "confirmed", doc: RequirementDocument): void;
}>();

const { can } = useCapabilities();

type StepKey = "input" | "diagnose" | "draft";

const loading = ref(false);
const workspace = ref<RequirementWorkspace | null>(null);
const activeStep = ref<StepKey>("input");
const error = ref("");
const notice = ref("");

// Step 1: Raw input & reference selections
const rawInput = ref("");
const attachments = ref<RequirementAttachment[]>([]);
const selectedResourceIds = ref<string[]>([]);
const selectedHistoryDocIds = ref<string[]>([]);
const parsingFile = ref(false);
const dragOver = ref(false);

// Step 2: Diagnosis & clarifications
const diagnosing = ref(false);
const clarifications = ref<Record<string, RequirementClarificationAnswer>>({});
const extraInstruction = ref("");

// Step 3: Draft editor & versions
const generating = ref(false);
const savingDoc = ref(false);
const confirmingDoc = ref(false);
const activeDocId = ref<string>("");
const editorTitle = ref("");
const editorMarkdown = ref("");
const previewMode = ref(false);

// Collapsible side chat
const chatOpen = ref(false);
const chatInput = ref("");
const chatting = ref(false);

const QUICK_PROMPTS = [
  "补充异常与边界场景",
  "细化角色与权限边界",
  "补充验收标准并更新初稿",
  "整理待确认沟通清单",
];

const activeDoc = computed<RequirementDocument | null>(() => {
  const docs = workspace.value?.documents ?? [];
  if (!docs.length) return null;
  return docs.find((d) => d.doc_id === activeDocId.value) ?? docs[0] ?? null;
});

const checklistGapItems = computed(() =>
  (workspace.value?.session.checklist_items ?? []).filter((i) => i.status !== "covered"),
);
const checklistCoveredItems = computed(() =>
  (workspace.value?.session.checklist_items ?? []).filter((i) => i.status === "covered"),
);

const checklistStats = computed(() => {
  const items = workspace.value?.session.checklist_items ?? [];
  return {
    covered: items.filter((i) => i.status === "covered").length,
    partial: items.filter((i) => i.status === "partial").length,
    missing: items.filter((i) => i.status === "missing").length,
  };
});

const hasDiagnosis = computed(
  () =>
    (workspace.value?.session.checklist_items.length ?? 0) > 0 ||
    (workspace.value?.session.ambiguities.length ?? 0) > 0,
);

const inputAttachments = computed(() => attachments.value.filter((a) => a.role === "input"));
const refAttachments = computed(() => attachments.value.filter((a) => a.role === "reference"));

function syncFromWorkspace(ws: RequirementWorkspace, opts?: { selectLatestDoc?: boolean; autoPickStep?: boolean }) {
  workspace.value = ws;
  rawInput.value = ws.session.raw_input || "";
  attachments.value = (ws.session.attachments || []).map((a) => ({ ...a }));
  selectedResourceIds.value = [...(ws.session.selected_resource_ids || [])];
  selectedHistoryDocIds.value = [...(ws.session.selected_history_doc_ids || [])];

  const nextClar: Record<string, RequirementClarificationAnswer> = {};
  for (const amb of ws.session.ambiguities || []) {
    const existing = ws.session.clarifications?.[amb.id];
    nextClar[amb.id] = {
      answer: existing?.answer ?? "",
      deferred: Boolean(existing?.deferred),
    };
  }
  clarifications.value = nextClar;

  const docs = ws.documents || [];
  if (docs.length > 0) {
    const target =
      opts?.selectLatestDoc || !activeDocId.value
        ? docs[0]
        : docs.find((d) => d.doc_id === activeDocId.value) ?? docs[0];
    activeDocId.value = target.doc_id;
    editorTitle.value = target.title;
    editorMarkdown.value = target.content_markdown;
  } else {
    activeDocId.value = "";
    editorTitle.value = `${ws.project.name} · 需求规格说明书`;
    editorMarkdown.value = "";
  }

  if (opts?.autoPickStep) {
    if (docs.length > 0) activeStep.value = "draft";
    else if (ws.session.checklist_items.length > 0 || ws.session.ambiguities.length > 0) activeStep.value = "diagnose";
    else activeStep.value = "input";
  }
}

async function loadWorkspace() {
  if (!props.projectId) return;
  loading.value = true;
  error.value = "";
  try {
    const ws = await api.getRequirementWorkspace(props.projectId);
    syncFromWorkspace(ws, { selectLatestDoc: true, autoPickStep: true });
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
}

watch(
  () => props.projectId,
  () => {
    notice.value = "";
    error.value = "";
    activeDocId.value = "";
    void loadWorkspace();
  },
  { immediate: true },
);

function selectVersion(docId: string) {
  const doc = workspace.value?.documents.find((d) => d.doc_id === docId);
  if (!doc) return;
  activeDocId.value = doc.doc_id;
  editorTitle.value = doc.title;
  editorMarkdown.value = doc.content_markdown;
}

function toggleResource(id: string) {
  const idx = selectedResourceIds.value.indexOf(id);
  if (idx >= 0) selectedResourceIds.value.splice(idx, 1);
  else selectedResourceIds.value.push(id);
}

function toggleHistoryDoc(id: string) {
  const idx = selectedHistoryDocIds.value.indexOf(id);
  if (idx >= 0) selectedHistoryDocIds.value.splice(idx, 1);
  else selectedHistoryDocIds.value.push(id);
}

function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunkSize));
  }
  return btoa(binary);
}

async function ingestFiles(fileList: FileList | null, role: "input" | "reference") {
  if (!fileList || fileList.length === 0) return;
  parsingFile.value = true;
  error.value = "";
  notice.value = "";
  try {
    let added = 0;
    for (const file of Array.from(fileList)) {
      if (file.size > 2 * 1024 * 1024) {
        error.value = `${file.name} 超过 2MB 上限`;
        continue;
      }
      const lower = file.name.toLowerCase();
      let extracted = "";
      if (lower.endsWith(".docx")) {
        const buf = await file.arrayBuffer();
        const res = await api.parseRequirementFile(props.projectId, {
          filename: file.name,
          content_base64: arrayBufferToBase64(buf),
        });
        extracted = res.content;
      } else {
        extracted = (await file.text()).trim();
      }
      if (!extracted) continue;

      if (role === "input" && !rawInput.value.trim() && fileList.length === 1) {
        rawInput.value = extracted;
        notice.value = `已导入「${file.name}」`;
      } else {
        const existingIdx = attachments.value.findIndex(
          (a) => a.filename === file.name && a.role === role,
        );
        const item: RequirementAttachment = {
          filename: file.name,
          role,
          content: extracted,
          char_count: extracted.length,
        };
        if (existingIdx >= 0) attachments.value[existingIdx] = item;
        else attachments.value.push(item);
        added += 1;
      }
    }
    if (added > 0) notice.value = `已导入 ${added} 份文件`;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    parsingFile.value = false;
  }
}

function onInputFileChange(event: Event) {
  const input = event.target as HTMLInputElement;
  void ingestFiles(input.files, "input");
  input.value = "";
}

function onRefFileChange(event: Event) {
  const input = event.target as HTMLInputElement;
  void ingestFiles(input.files, "reference");
  input.value = "";
}

function onDropInput(event: DragEvent) {
  dragOver.value = false;
  void ingestFiles(event.dataTransfer?.files ?? null, "input");
}

function removeAttachment(filename: string, role: "input" | "reference") {
  attachments.value = attachments.value.filter(
    (a) => !(a.filename === filename && a.role === role),
  );
}

async function saveInputOnly() {
  error.value = "";
  notice.value = "";
  try {
    const ws = await api.saveRequirementInput(props.projectId, {
      raw_input: rawInput.value,
      attachments: attachments.value,
      selected_resource_ids: selectedResourceIds.value,
      selected_history_doc_ids: selectedHistoryDocIds.value,
    });
    syncFromWorkspace(ws);
    notice.value = "已保存";
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function runDiagnose() {
  if (diagnosing.value) return;
  if (!rawInput.value.trim() && inputAttachments.value.length === 0) {
    error.value = "请先输入需求或导入文件";
    return;
  }
  diagnosing.value = true;
  error.value = "";
  notice.value = "";
  try {
    const ws = await api.diagnoseRequirements(props.projectId, {
      raw_input: rawInput.value,
      attachments: attachments.value,
      selected_resource_ids: selectedResourceIds.value,
      selected_history_doc_ids: selectedHistoryDocIds.value,
    });
    syncFromWorkspace(ws);
    activeStep.value = "diagnose";
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    diagnosing.value = false;
  }
}

function pickOption(ambId: string, optionText: string) {
  if (!clarifications.value[ambId]) {
    clarifications.value[ambId] = { answer: optionText, deferred: false };
  } else {
    clarifications.value[ambId].answer = optionText;
    clarifications.value[ambId].deferred = false;
  }
}

async function saveClarificationsOnly() {
  error.value = "";
  notice.value = "";
  try {
    const ws = await api.saveRequirementClarifications(props.projectId, clarifications.value);
    syncFromWorkspace(ws);
    notice.value = "已保存澄清";
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function runGenerateDraft() {
  if (generating.value) return;
  if (!rawInput.value.trim() && inputAttachments.value.length === 0) {
    error.value = "请先输入需求或导入文件";
    return;
  }
  generating.value = true;
  error.value = "";
  notice.value = "";
  try {
    await api.saveRequirementInput(props.projectId, {
      raw_input: rawInput.value,
      attachments: attachments.value,
      selected_resource_ids: selectedResourceIds.value,
      selected_history_doc_ids: selectedHistoryDocIds.value,
    });
    const ws = await api.generateRequirementDraft(props.projectId, {
      title: editorTitle.value.trim() || undefined,
      extra_instruction: extraInstruction.value.trim(),
      clarifications: clarifications.value,
    });
    syncFromWorkspace(ws, { selectLatestDoc: true });
    previewMode.value = false;
    activeStep.value = "draft";
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    generating.value = false;
  }
}

async function saveEditedDocument(customNote?: string) {
  if (savingDoc.value || !editorMarkdown.value.trim()) return;
  savingDoc.value = true;
  error.value = "";
  notice.value = "";
  try {
    const ws = await api.saveRequirementDocument(props.projectId, {
      title: editorTitle.value.trim() || `${workspace.value?.project.name ?? "项目"} · 需求规格说明书`,
      content_markdown: editorMarkdown.value,
      note: customNote || "人工修订",
    });
    syncFromWorkspace(ws, { selectLatestDoc: true });
    notice.value = `已保存 v${ws.documents[0]?.version_no ?? ""}`;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    savingDoc.value = false;
  }
}

async function confirmActiveDocument() {
  if (confirmingDoc.value) return;
  error.value = "";
  notice.value = "";
  try {
    confirmingDoc.value = true;
    let targetDocId = activeDoc.value?.doc_id ?? "";
    if (!targetDocId || (activeDoc.value && activeDoc.value.content_markdown !== editorMarkdown.value)) {
      const savedWs = await api.saveRequirementDocument(props.projectId, {
        title: editorTitle.value.trim() || `${workspace.value?.project.name ?? "项目"} · 需求规格说明书`,
        content_markdown: editorMarkdown.value,
        note: "定稿前自动保存",
      });
      syncFromWorkspace(savedWs, { selectLatestDoc: true });
      targetDocId = savedWs.documents[0]?.doc_id ?? "";
    }
    if (!targetDocId) return;
    const ws = await api.confirmRequirementDocument(props.projectId, targetDocId);
    syncFromWorkspace(ws);
    if (ws.confirmed_document) {
      emit("confirmed", ws.confirmed_document);
    }
    notice.value = `已定稿 v${ws.confirmed_document?.version_no ?? ""}`;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    confirmingDoc.value = false;
  }
}

function exportMarkdown() {
  if (!editorMarkdown.value.trim()) return;
  const blob = new Blob([editorMarkdown.value], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  const safeName = (editorTitle.value || "requirements-draft")
    .replace(/[\\/:*?"<>|]+/g, "-")
    .trim();
  const ver = activeDoc.value ? `-v${activeDoc.value.version_no}` : "";
  a.href = url;
  a.download = `${safeName}${ver}.md`;
  a.click();
  URL.revokeObjectURL(url);
}

async function sendChat(overrideText?: string) {
  const msg = (overrideText ?? chatInput.value).trim();
  if (!msg || chatting.value) return;
  chatting.value = true;
  error.value = "";
  if (!overrideText) chatInput.value = "";
  try {
    const ws = await api.chatRequirementAssistant(props.projectId, {
      message: msg,
      current_markdown: editorMarkdown.value || undefined,
    });
    const prevMd = editorMarkdown.value;
    const prevTitle = editorTitle.value;
    syncFromWorkspace(ws);
    if (prevMd) editorMarkdown.value = prevMd;
    if (prevTitle) editorTitle.value = prevTitle;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    chatting.value = false;
  }
}

async function applySuggestedMarkdown(markdown: string) {
  editorMarkdown.value = markdown;
  previewMode.value = false;
  activeStep.value = "draft";
  await saveEditedDocument("应用 AI 对话修订");
}

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

const renderedPreviewHtml = computed(() => {
  const lines = escapeHtml(editorMarkdown.value || "").split("\n");
  const out: string[] = [];
  let inList = false;
  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) {
      if (inList) { out.push("</ul>"); inList = false; }
      continue;
    }
    if (/^###\s+/.test(trimmed)) {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(`<h4>${trimmed.replace(/^###\s+/, "")}</h4>`);
    } else if (/^##\s+/.test(trimmed)) {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(`<h3>${trimmed.replace(/^##\s+/, "")}</h3>`);
    } else if (/^#\s+/.test(trimmed)) {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(`<h2>${trimmed.replace(/^#\s+/, "")}</h2>`);
    } else if (/^[-*]\s+/.test(trimmed)) {
      if (!inList) { out.push("<ul>"); inList = true; }
      const item = trimmed
        .replace(/^[-*]\s+/, "")
        .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
        .replace(/`([^`]+)`/g, "<code>$1</code>");
      out.push(`<li>${item}</li>`);
    } else {
      if (inList) { out.push("</ul>"); inList = false; }
      const formatted = trimmed
        .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
        .replace(/`([^`]+)`/g, "<code>$1</code>");
      out.push(`<p>${formatted}</p>`);
    }
  }
  if (inList) out.push("</ul>");
  return out.join("\n");
});
</script>

<template>
  <div class="req-wb">
    <!-- Single sleek step-tab bar + AI chat toggle (zero redundant title / model name) -->
    <div class="step-nav">
      <div class="step-tabs">
        <button
          type="button"
          :class="['step-tab', activeStep === 'input' ? 'active' : '']"
          @click="activeStep = 'input'"
        >
          <span class="dot">1</span>
          <span>原始需求</span>
          <span v-if="rawInput.trim() || inputAttachments.length" class="mini-ok">✓</span>
        </button>

        <button
          type="button"
          :class="['step-tab', activeStep === 'diagnose' ? 'active' : '']"
          @click="activeStep = 'diagnose'"
        >
          <span class="dot">2</span>
          <span>查漏与边界</span>
          <span v-if="workspace?.session.ambiguities.length" class="mini-count">
            {{ workspace.session.ambiguities.length }}
          </span>
        </button>

        <button
          type="button"
          :class="['step-tab', activeStep === 'draft' ? 'active' : '']"
          @click="activeStep = 'draft'"
        >
          <span class="dot">3</span>
          <span>需求初稿</span>
          <span v-if="workspace?.confirmed_document" class="mini-confirmed">
            已定稿 v{{ workspace.confirmed_document.version_no }}
          </span>
          <span v-else-if="workspace?.documents.length" class="mini-count">
            v{{ workspace.documents[0].version_no }}
          </span>
        </button>
      </div>

      <button
        type="button"
        :class="['chat-toggle', chatOpen ? 'primary' : '']"
        @click="chatOpen = !chatOpen"
      >
        {{ chatOpen ? "收起对话" : `AI 对话${workspace?.messages.length ? ` (${workspace.messages.length})` : ""}` }}
      </button>
    </div>

    <p v-if="workspace && !workspace.llm_available" class="warn-strip">
      外部大模型未配置，AI 诊断与生成功能暂不可用。
    </p>
    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="notice" class="notice">{{ notice }}</p>
    <p v-if="loading && !workspace" class="muted small">加载中…</p>

    <div v-if="workspace" :class="['wb-layout', chatOpen ? 'with-chat' : '']">
      <!-- Focused active step panel -->
      <div class="wb-pane">
        <!-- STEP 1: Raw Input -->
        <div v-if="activeStep === 'input'" class="card pane-card">
          <div
            class="drop-strip"
            :class="{ over: dragOver }"
            @dragover.prevent="dragOver = true"
            @dragleave.prevent="dragOver = false"
            @drop.prevent="onDropInput"
          >
            <span class="muted small">
              {{ parsingFile ? "正在解析文件…" : "拖拽或导入 .md / .txt / .docx" }}
            </span>
            <label class="file-btn small-btn">
              导入文件
              <input
                type="file"
                accept=".md,.markdown,.txt,.docx"
                multiple
                :disabled="parsingFile"
                @change="onInputFileChange"
              />
            </label>
          </div>

          <div v-if="inputAttachments.length" class="chip-bar">
            <span v-for="att in inputAttachments" :key="att.filename" class="att-pill">
              {{ att.filename }}
              <button type="button" class="pill-x" @click="removeAttachment(att.filename, 'input')">×</button>
            </span>
          </div>

          <textarea
            v-model="rawInput"
            rows="10"
            placeholder="输入需求描述、会议纪要或粘贴文档内容…"
          ></textarea>

          <!-- Compact collapsed references drawer -->
          <details class="ref-bar">
            <summary>
              参考依据（阶段资源 {{ selectedResourceIds.length }}/{{ workspace.available_stage_resources.length }} · 历史定稿 {{ selectedHistoryDocIds.length }}/{{ workspace.available_history_docs.length }} · 临时参考 {{ refAttachments.length }}）
            </summary>
            <div class="ref-grid">
              <div>
                <div class="ref-title">阶段资源</div>
                <div v-if="workspace.available_stage_resources.length === 0" class="muted small">
                  使用内置检查清单与标准模板
                </div>
                <label
                  v-for="res in workspace.available_stage_resources"
                  :key="res.resource_id"
                  class="ref-item"
                >
                  <input
                    type="checkbox"
                    :checked="selectedResourceIds.includes(res.resource_id)"
                    @change="toggleResource(res.resource_id)"
                  />
                  <span><span class="kind-pill">{{ res.kind }}</span>{{ res.name }}</span>
                </label>
              </div>
              <div>
                <div class="ref-title">历史定稿需求</div>
                <div v-if="workspace.available_history_docs.length === 0" class="muted small">暂无</div>
                <label
                  v-for="doc in workspace.available_history_docs"
                  :key="doc.doc_id"
                  class="ref-item"
                >
                  <input
                    type="checkbox"
                    :checked="selectedHistoryDocIds.includes(doc.doc_id)"
                    @change="toggleHistoryDoc(doc.doc_id)"
                  />
                  <span>
                    {{ doc.project_name }} (v{{ doc.version_no }})
                    <span v-if="doc.relevance_score > 0" class="score-pill">{{ Math.round(doc.relevance_score * 100) }}%</span>
                  </span>
                </label>
                <div class="row" style="gap: 6px; margin-top: 6px; flex-wrap: wrap">
                  <label class="file-btn small-btn">
                    + 参考文件
                    <input type="file" accept=".md,.markdown,.txt,.docx,.json,.yaml,.yml" multiple @change="onRefFileChange" />
                  </label>
                  <span v-for="att in refAttachments" :key="att.filename" class="att-pill">
                    {{ att.filename }}
                    <button type="button" class="pill-x" @click="removeAttachment(att.filename, 'reference')">×</button>
                  </span>
                </div>
              </div>
            </div>
          </details>

          <div class="action-bar">
            <button
              v-if="can('workflow:manage')"
              type="button"
              class="primary"
              :disabled="diagnosing || !workspace.llm_available"
              @click="runDiagnose"
            >
              {{ diagnosing ? "诊断中…" : "开始查漏与边界诊断" }}
            </button>
            <button
              v-if="can('workflow:manage')"
              type="button"
              :disabled="generating || !workspace.llm_available"
              @click="runGenerateDraft"
            >
              {{ generating ? "生成中…" : "直接生成初稿" }}
            </button>
            <button v-if="can('workflow:manage')" type="button" @click="saveInputOnly">保存</button>
          </div>
        </div>

        <!-- STEP 2: Checklist Gaps + Ambiguity Clarification -->
        <div v-else-if="activeStep === 'diagnose'" class="card pane-card">
          <div v-if="!hasDiagnosis" class="empty-box">
            <span class="muted small">尚未运行诊断</span>
            <button
              v-if="can('workflow:manage')"
              type="button"
              class="primary small-btn"
              :disabled="diagnosing || !workspace.llm_available"
              @click="runDiagnose"
            >
              {{ diagnosing ? "诊断中…" : "立即诊断" }}
            </button>
          </div>

          <template v-else>
            <div class="diag-top">
              <p v-if="workspace.session.diagnosis_summary" class="diag-summary">
                {{ workspace.session.diagnosis_summary }}
              </p>
              <div class="row" style="gap: 6px; flex-shrink: 0">
                <span class="status-pill missing">缺失 {{ checklistStats.missing }}</span>
                <span class="status-pill partial">待补充 {{ checklistStats.partial }}</span>
                <span class="status-pill covered">已覆盖 {{ checklistStats.covered }}</span>
              </div>
            </div>

            <!-- Gaps first (covered collapsed cleanly) -->
            <div v-if="checklistGapItems.length" class="block">
              <div class="block-title">遗漏与待补充检查项</div>
              <div class="chk-list">
                <div v-for="item in checklistGapItems" :key="item.id" :class="['chk-row', item.status]">
                  <div class="row" style="justify-content: space-between; gap: 8px; align-items: center">
                    <strong>{{ item.category }}</strong>
                    <span :class="['status-pill', item.status]">
                      {{ item.status === "missing" ? "缺失" : "待补充" }}
                    </span>
                  </div>
                  <div class="small" style="margin-top: 3px">{{ item.finding }}</div>
                  <div v-if="item.suggestion" class="muted small" style="margin-top: 2px">
                    建议：{{ item.suggestion }}
                  </div>
                </div>
              </div>
            </div>

            <details v-if="checklistCoveredItems.length" class="covered-fold">
              <summary>已覆盖检查项（{{ checklistCoveredItems.length }}）</summary>
              <div class="chk-list" style="margin-top: 8px">
                <div v-for="item in checklistCoveredItems" :key="item.id" class="chk-row covered">
                  <strong>{{ item.category }}</strong>
                  <span class="muted small"> — {{ item.finding }}</span>
                </div>
              </div>
            </details>

            <!-- Ambiguities clarification form -->
            <div v-if="workspace.session.ambiguities.length" class="block">
              <div class="block-title">待确认边界（{{ workspace.session.ambiguities.length }}）</div>
              <div v-for="amb in workspace.session.ambiguities" :key="amb.id" class="amb-row">
                <div class="row" style="justify-content: space-between; gap: 8px; align-items: center; flex-wrap: wrap">
                  <div class="row" style="gap: 6px; align-items: center">
                    <span :class="['sev-pill', amb.severity]">
                      {{ amb.severity === "high" ? "高" : amb.severity === "medium" ? "中" : "低" }}
                    </span>
                    <strong>{{ amb.topic }}</strong>
                  </div>
                  <label class="defer-check small muted">
                    <input
                      v-if="clarifications[amb.id]"
                      v-model="clarifications[amb.id].deferred"
                      type="checkbox"
                    />
                    暂定
                  </label>
                </div>
                <div class="small" style="margin: 4px 0">{{ amb.question }}</div>
                <div v-if="amb.suggested_options.length" class="opt-row">
                  <button
                    v-for="opt in amb.suggested_options"
                    :key="opt"
                    type="button"
                    class="opt-chip"
                    @click="pickOption(amb.id, opt)"
                  >
                    {{ opt }}
                  </button>
                </div>
                <input
                  v-if="clarifications[amb.id]"
                  v-model="clarifications[amb.id].answer"
                  :disabled="clarifications[amb.id].deferred"
                  :placeholder="amb.default_suggestion || '填写确认结果…'"
                  style="margin-top: 6px"
                />
              </div>
            </div>

            <div class="action-bar" style="margin-top: 12px">
              <input
                v-model="extraInstruction"
                placeholder="补充要求（可选）…"
                style="flex: 1; min-width: 180px"
              />
              <button
                v-if="can('workflow:manage')"
                type="button"
                class="primary"
                :disabled="generating || !workspace.llm_available"
                @click="runGenerateDraft"
              >
                {{ generating ? "生成中…" : "生成需求初稿" }}
              </button>
              <button v-if="can('workflow:manage')" type="button" @click="saveClarificationsOnly">
                保存澄清
              </button>
            </div>
          </template>
        </div>

        <!-- STEP 3: Markdown Draft Editor & Confirmation -->
        <div v-else class="card pane-card">
          <div class="draft-toolbar">
            <input
              v-model="editorTitle"
              placeholder="需求文档标题"
              style="flex: 1; min-width: 200px"
            />
            <select
              v-if="workspace.documents.length > 0"
              :value="activeDocId"
              style="width: auto; min-width: 160px"
              @change="selectVersion(($event.target as HTMLSelectElement).value)"
            >
              <option v-for="doc in workspace.documents" :key="doc.doc_id" :value="doc.doc_id">
                v{{ doc.version_no }} · {{ doc.status === "confirmed" ? "已定稿" : doc.status === "superseded" ? "历史" : "草稿" }} ({{ formatDateTime(doc.created_at) }})
              </option>
            </select>
            <button type="button" class="small-btn" @click="previewMode = !previewMode">
              {{ previewMode ? "编辑" : "预览" }}
            </button>
          </div>

          <textarea
            v-if="!previewMode"
            v-model="editorMarkdown"
            rows="20"
            class="md-editor"
            placeholder="点击「生成需求初稿」或直接编写 Markdown…"
          ></textarea>
          <div v-else class="md-preview" v-html="renderedPreviewHtml"></div>

          <div class="action-bar">
            <button
              v-if="can('workflow:manage')"
              type="button"
              class="primary"
              :disabled="confirmingDoc || !editorMarkdown.trim()"
              @click="confirmActiveDocument"
            >
              {{ confirmingDoc ? "定稿中…" : activeDoc?.status === "confirmed" ? "已定稿 ✓" : "确认定稿" }}
            </button>
            <button
              v-if="can('workflow:manage')"
              type="button"
              :disabled="savingDoc || !editorMarkdown.trim()"
              @click="saveEditedDocument()"
            >
              {{ savingDoc ? "保存中…" : "保存新版本" }}
            </button>
            <button type="button" :disabled="!editorMarkdown.trim()" @click="exportMarkdown">
              导出 .md
            </button>
            <button
              v-if="can('workflow:manage')"
              type="button"
              :disabled="generating || !workspace.llm_available"
              @click="runGenerateDraft"
            >
              {{ generating ? "生成中…" : "重新生成" }}
            </button>
          </div>
        </div>
      </div>

      <!-- Collapsible right-hand context-aware side chat -->
      <aside v-if="chatOpen" class="card chat-drawer">
        <div class="row" style="justify-content: space-between; align-items: center">
          <strong>AI 联动对话</strong>
          <button type="button" class="small-btn" @click="chatOpen = false">×</button>
        </div>

        <div class="quick-chips">
          <button
            v-for="q in QUICK_PROMPTS"
            :key="q"
            type="button"
            class="opt-chip"
            :disabled="chatting || !workspace.llm_available"
            @click="sendChat(q)"
          >
            {{ q }}
          </button>
        </div>

        <div class="chat-messages">
          <div v-if="workspace.messages.length === 0" class="muted small" style="padding: 8px 0">
            随时针对当前需求或初稿提问。
          </div>
          <div
            v-for="msg in workspace.messages"
            :key="msg.message_id"
            :class="['chat-msg', msg.role]"
          >
            <div class="chat-meta">
              <strong>{{ msg.role === "user" ? "我" : "AI" }}</strong>
              <span class="muted small">{{ formatDateTime(msg.created_at) }}</span>
            </div>
            <div class="chat-text">{{ msg.content }}</div>
            <div v-if="msg.suggested_markdown" class="chat-patch">
              <button
                v-if="can('workflow:manage')"
                type="button"
                class="primary small-btn"
                @click="applySuggestedMarkdown(msg.suggested_markdown!)"
              >
                应用到初稿
              </button>
            </div>
          </div>
        </div>

        <div class="chat-compose">
          <textarea
            v-model="chatInput"
            rows="3"
            placeholder="提问或要求修改某章节（Ctrl+Enter 发送）…"
            :disabled="chatting || !workspace.llm_available"
            @keydown.ctrl.enter="sendChat()"
          ></textarea>
          <button
            type="button"
            class="primary"
            style="width: 100%; margin-top: 6px"
            :disabled="chatting || !chatInput.trim() || !workspace.llm_available"
            @click="sendChat()"
          >
            {{ chatting ? "思考中…" : "发送" }}
          </button>
        </div>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.req-wb {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.step-nav {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.step-tabs {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.step-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--surface-1);
  color: var(--text-2);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}
.step-tab.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
}
.dot {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--surface-3);
  color: var(--text-2);
  font-size: 11px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.step-tab.active .dot {
  background: var(--accent);
  color: var(--accent-fg);
}
.mini-ok {
  color: var(--ok);
  font-weight: 700;
}
.mini-count {
  padding: 0 6px;
  border-radius: 999px;
  background: var(--surface-3);
  color: var(--text-1);
  font-size: 11px;
}
.mini-confirmed {
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--ok-soft);
  color: var(--ok);
  font-size: 11px;
}
.chat-toggle {
  white-space: nowrap;
  font-size: 13px;
}
.warn-strip {
  margin: 0;
  padding: 7px 12px;
  border-radius: var(--radius-sm);
  background: var(--warn-soft);
  color: var(--warn);
  font-size: 12.5px;
}
.wb-layout {
  display: grid;
  grid-template-columns: 1fr;
  gap: 12px;
  align-items: start;
}
.wb-layout.with-chat {
  grid-template-columns: minmax(0, 1fr) 360px;
}
@media (max-width: 1080px) {
  .wb-layout.with-chat {
    grid-template-columns: 1fr;
  }
}
.wb-pane {
  min-width: 0;
}
.pane-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.drop-strip {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  padding: 8px 12px;
  border: 1.5px dashed var(--border-strong);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}
.drop-strip.over {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.file-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 4px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--accent);
  background: var(--surface-1);
  color: var(--accent);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  margin: 0;
}
.file-btn input[type="file"] {
  display: none;
}
.chip-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.att-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 12px;
}
.pill-x {
  border: none;
  background: transparent;
  color: inherit;
  padding: 0 2px;
  cursor: pointer;
  font-weight: 700;
}
.ref-bar {
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
}
.ref-bar summary {
  cursor: pointer;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--text-2);
}
.ref-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-top: 8px;
  padding-top: 8px;
  border-top: 1px dashed var(--border-subtle);
}
@media (max-width: 720px) {
  .ref-grid {
    grid-template-columns: 1fr;
  }
}
.ref-title {
  font-size: 12px;
  font-weight: 700;
  color: var(--text-2);
  margin-bottom: 6px;
}
.ref-item {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 400;
  margin: 4px 0;
  cursor: pointer;
}
.ref-item input {
  width: auto;
  margin: 0;
}
.action-bar {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}
.empty-box {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 12px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}
.diag-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}
.diag-summary {
  margin: 0;
  font-size: 13.5px;
  color: var(--text-1);
  flex: 1;
  min-width: 220px;
}
.block {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.block-title {
  font-size: 13px;
  font-weight: 700;
  color: var(--text-1);
}
.chk-list {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}
@media (max-width: 820px) {
  .chk-list {
    grid-template-columns: 1fr;
  }
}
.chk-row {
  padding: 9px 11px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
}
.chk-row.missing {
  border-left: 3px solid var(--danger);
}
.chk-row.partial {
  border-left: 3px solid var(--warn);
}
.chk-row.covered {
  border-left: 3px solid var(--ok);
}
.covered-fold {
  font-size: 12.5px;
  color: var(--text-2);
}
.covered-fold summary {
  cursor: pointer;
  font-weight: 600;
}
.amb-row {
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
}
.defer-check {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  margin: 0;
  font-weight: 400;
}
.defer-check input {
  width: auto;
  margin: 0;
}
.opt-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.opt-chip {
  font-size: 12px;
  padding: 3px 9px;
  border-radius: 999px;
  border: 1px solid var(--border-strong);
  background: var(--surface-1);
  color: var(--text-1);
  cursor: pointer;
  text-align: left;
}
.opt-chip:hover:not(:disabled) {
  border-color: var(--accent);
  color: var(--accent);
}
.draft-toolbar {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}
.md-editor {
  font-family: var(--font-mono);
  font-size: 12.5px;
  line-height: 1.65;
}
.md-preview {
  padding: 14px 16px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  font-size: 13.5px;
  line-height: 1.65;
  max-height: 600px;
  overflow-y: auto;
}
.md-preview :deep(h2),
.md-preview :deep(h3),
.md-preview :deep(h4) {
  margin: 12px 0 6px;
}
.md-preview :deep(ul) {
  margin: 4px 0 8px;
  padding-left: 20px;
}
.chat-drawer {
  display: flex;
  flex-direction: column;
  gap: 10px;
  position: sticky;
  top: 12px;
  max-height: calc(100vh - 110px);
}
.quick-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
}
.chat-messages {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-height: 180px;
  max-height: 460px;
}
.chat-msg {
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
}
.chat-msg.user {
  background: var(--accent-soft);
  border-color: rgba(184, 83, 50, 0.25);
}
.chat-meta {
  display: flex;
  justify-content: space-between;
  font-size: 11.5px;
  margin-bottom: 4px;
}
.chat-text {
  font-size: 12.5px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}
.chat-patch {
  margin-top: 6px;
}
.status-pill,
.sev-pill {
  display: inline-block;
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  white-space: nowrap;
}
.status-pill.covered {
  background: var(--ok-soft);
  color: var(--ok);
}
.status-pill.partial,
.sev-pill.medium {
  background: var(--warn-soft);
  color: var(--warn);
}
.status-pill.missing,
.sev-pill.high {
  background: var(--danger-soft);
  color: var(--danger);
}
.sev-pill.low {
  background: var(--surface-3);
  color: var(--text-2);
}
.kind-pill {
  display: inline-block;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 11px;
  font-family: var(--font-mono);
  margin-right: 4px;
}
.score-pill {
  background: var(--ok-soft);
  color: var(--ok);
  padding: 0 5px;
  border-radius: 999px;
  font-size: 11px;
  margin-left: 4px;
}
.notice {
  background: var(--ok-soft);
  color: var(--ok);
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  margin: 0;
}
.small-btn {
  padding: 4px 10px;
  font-size: 12px;
  white-space: nowrap;
}
.small {
  font-size: 12.5px;
}
</style>
