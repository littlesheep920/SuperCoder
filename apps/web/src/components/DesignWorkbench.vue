<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { api } from "../api/client";
import type {
  DesignDecisionSelection,
  DesignDocument,
  DesignWorkspace,
  RequirementAttachment,
} from "../api/types";
import { useCapabilities } from "../composables/useCapabilities";
import { formatDateTime } from "../utils/time";
import MarkdownMermaidPreview from "./MarkdownMermaidPreview.vue";

const props = defineProps<{
  projectId: string;
}>();

const emit = defineEmits<{
  (e: "confirmed", doc: DesignDocument): void;
}>();

const { can } = useCapabilities();

type StepKey = "input" | "options" | "design";

const loading = ref(false);
const workspace = ref<DesignWorkspace | null>(null);
const activeStep = ref<StepKey>("input");
const error = ref("");
const notice = ref("");

// Step 1: Requirement & technical constraints
const requirementOverride = ref("");
const useManualReq = ref(false);
const constraintsInput = ref("");
const attachments = ref<RequirementAttachment[]>([]);
const selectedResourceIds = ref<string[]>([]);
const selectedHistoryDocIds = ref<string[]>([]);
const parsingFile = ref(false);
const dragOver = ref(false);

// Step 2: Architecture option decisions
const analyzing = ref(false);
const selectedDecisions = ref<Record<string, DesignDecisionSelection>>({});
const extraInstruction = ref("");

// Step 3: Design document, Mermaid preview, Review & 1-click Revision
const generating = ref(false);
const reviewing = ref(false);
const revising = ref(false);
const savingDoc = ref(false);
const confirmingDoc = ref(false);
const activeDocId = ref<string>("");
const editorTitle = ref("");
const editorMarkdown = ref("");
const previewMode = ref(false);
const checkedFindingIds = ref<string[]>([]);

// Collapsible side chat
const chatOpen = ref(false);
const chatInput = ref("");
const chatting = ref(false);

const QUICK_PROMPTS = [
  "补充总体架构 Mermaid 图并更新设计稿",
  "细化异常容错与状态机流转",
  "检查接口幂等与安全风险",
  "把设计里的高风险项整理成验证清单",
];

const activeDoc = computed<DesignDocument | null>(() => {
  const docs = workspace.value?.documents ?? [];
  if (!docs.length) return null;
  return docs.find((d) => d.doc_id === activeDocId.value) ?? docs[0] ?? null;
});

const hasEffectiveRequirement = computed(() => {
  if (requirementOverride.value.trim()) return true;
  if ((workspace.value?.upstream_requirement.content_markdown ?? "").trim()) return true;
  return attachments.value.some((a) => a.role === "input");
});

const hasOptions = computed(() => (workspace.value?.session.decisions.length ?? 0) > 0);
const hasReview = computed(
  () =>
    (workspace.value?.session.coverage_items.length ?? 0) > 0 ||
    (workspace.value?.session.review_findings.length ?? 0) > 0,
);

const inputAttachments = computed(() => attachments.value.filter((a) => a.role === "input"));
const refAttachments = computed(() => attachments.value.filter((a) => a.role === "reference"));

const findingCounts = computed(() => {
  const list = workspace.value?.session.review_findings ?? [];
  return {
    p0: list.filter((f) => f.severity === "P0").length,
    p1: list.filter((f) => f.severity === "P1").length,
    p2: list.filter((f) => f.severity === "P2").length,
  };
});

function syncFromWorkspace(
  ws: DesignWorkspace,
  opts?: { selectLatestDoc?: boolean; autoPickStep?: boolean },
) {
  workspace.value = ws;
  requirementOverride.value = ws.session.requirement_override || "";
  useManualReq.value =
    Boolean(ws.session.requirement_override.trim()) ||
    ws.upstream_requirement.source === "none";
  constraintsInput.value = ws.session.constraints_input || "";
  attachments.value = (ws.session.attachments || []).map((a) => ({ ...a }));
  selectedResourceIds.value = [...(ws.session.selected_resource_ids || [])];
  selectedHistoryDocIds.value = [...(ws.session.selected_history_doc_ids || [])];

  const nextDec: Record<string, DesignDecisionSelection> = {};
  for (const dec of ws.session.decisions || []) {
    const existing = ws.session.selected_decisions?.[dec.id];
    nextDec[dec.id] = {
      choice: existing?.choice ?? dec.default_choice ?? "",
      rationale: existing?.rationale ?? "",
      deferred: Boolean(existing?.deferred),
    };
  }
  selectedDecisions.value = nextDec;

  checkedFindingIds.value = (ws.session.review_findings || [])
    .filter((f) => f.severity === "P0" || f.severity === "P1")
    .map((f) => f.id);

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
    editorTitle.value = `${ws.project.name} · 系统设计说明书`;
    editorMarkdown.value = "";
  }

  if (opts?.autoPickStep) {
    if (docs.length > 0) activeStep.value = "design";
    else if (ws.session.decisions.length > 0) activeStep.value = "options";
    else activeStep.value = "input";
  }
}

async function loadWorkspace() {
  if (!props.projectId) return;
  loading.value = true;
  error.value = "";
  try {
    const ws = await api.getDesignWorkspace(props.projectId);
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

function toggleFinding(id: string) {
  const idx = checkedFindingIds.value.indexOf(id);
  if (idx >= 0) checkedFindingIds.value.splice(idx, 1);
  else checkedFindingIds.value.push(id);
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
        const res = await api.parseDesignFile(props.projectId, {
          filename: file.name,
          content_base64: arrayBufferToBase64(buf),
        });
        extracted = res.content;
      } else {
        extracted = (await file.text()).trim();
      }
      if (!extracted) continue;

      if (role === "input" && useManualReq.value && !requirementOverride.value.trim() && fileList.length === 1) {
        requirementOverride.value = extracted;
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
    const ws = await api.saveDesignInput(props.projectId, {
      requirement_override: useManualReq.value ? requirementOverride.value : "",
      constraints_input: constraintsInput.value,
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

async function runAnalyzeOptions() {
  if (analyzing.value) return;
  if (!hasEffectiveRequirement.value) {
    error.value = "请先在阶段 1 完成需求分析，或在当前页输入/导入需求说明";
    return;
  }
  analyzing.value = true;
  error.value = "";
  notice.value = "";
  try {
    const ws = await api.analyzeDesignOptions(props.projectId, {
      requirement_override: useManualReq.value ? requirementOverride.value : "",
      constraints_input: constraintsInput.value,
      attachments: attachments.value,
      selected_resource_ids: selectedResourceIds.value,
      selected_history_doc_ids: selectedHistoryDocIds.value,
    });
    syncFromWorkspace(ws);
    activeStep.value = "options";
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    analyzing.value = false;
  }
}

function chooseOption(decId: string, label: string) {
  if (!selectedDecisions.value[decId]) {
    selectedDecisions.value[decId] = { choice: label, rationale: "", deferred: false };
  } else {
    selectedDecisions.value[decId].choice = label;
    selectedDecisions.value[decId].deferred = false;
  }
}

async function saveDecisionsOnly() {
  error.value = "";
  notice.value = "";
  try {
    const ws = await api.saveDesignDecisions(props.projectId, selectedDecisions.value);
    syncFromWorkspace(ws);
    notice.value = "已保存选型";
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function runGenerateDesign() {
  if (generating.value) return;
  if (!hasEffectiveRequirement.value) {
    error.value = "请先提供需求说明";
    return;
  }
  generating.value = true;
  error.value = "";
  notice.value = "";
  try {
    await api.saveDesignInput(props.projectId, {
      requirement_override: useManualReq.value ? requirementOverride.value : "",
      constraints_input: constraintsInput.value,
      attachments: attachments.value,
      selected_resource_ids: selectedResourceIds.value,
      selected_history_doc_ids: selectedHistoryDocIds.value,
    });
    const ws = await api.generateDesignDraft(props.projectId, {
      title: editorTitle.value.trim() || undefined,
      extra_instruction: extraInstruction.value.trim(),
      selected_decisions: selectedDecisions.value,
    });
    syncFromWorkspace(ws, { selectLatestDoc: true });
    previewMode.value = true;
    activeStep.value = "design";
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    generating.value = false;
  }
}

async function runDesignReview() {
  if (reviewing.value || !editorMarkdown.value.trim()) return;
  reviewing.value = true;
  error.value = "";
  notice.value = "";
  try {
    const ws = await api.reviewDesignDocument(props.projectId, {
      content_markdown: editorMarkdown.value,
    });
    const prevMd = editorMarkdown.value;
    const prevTitle = editorTitle.value;
    syncFromWorkspace(ws);
    editorMarkdown.value = prevMd;
    editorTitle.value = prevTitle;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    reviewing.value = false;
  }
}

async function runReviseFromReview() {
  if (revising.value || !editorMarkdown.value.trim()) return;
  revising.value = true;
  error.value = "";
  notice.value = "";
  try {
    const ws = await api.reviseDesignDocument(props.projectId, {
      current_markdown: editorMarkdown.value,
      finding_ids: checkedFindingIds.value,
    });
    syncFromWorkspace(ws, { selectLatestDoc: true });
    notice.value = `已按评审意见生成修订版 v${ws.documents[0]?.version_no ?? ""}`;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    revising.value = false;
  }
}

async function saveEditedDocument(customNote?: string) {
  if (savingDoc.value || !editorMarkdown.value.trim()) return;
  savingDoc.value = true;
  error.value = "";
  notice.value = "";
  try {
    const ws = await api.saveDesignDocument(props.projectId, {
      title: editorTitle.value.trim() || `${workspace.value?.project.name ?? "项目"} · 系统设计说明书`,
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
      const savedWs = await api.saveDesignDocument(props.projectId, {
        title: editorTitle.value.trim() || `${workspace.value?.project.name ?? "项目"} · 系统设计说明书`,
        content_markdown: editorMarkdown.value,
        note: "定稿前自动保存",
      });
      syncFromWorkspace(savedWs, { selectLatestDoc: true });
      targetDocId = savedWs.documents[0]?.doc_id ?? "";
    }
    if (!targetDocId) return;
    const ws = await api.confirmDesignDocument(props.projectId, targetDocId);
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
  const safeName = (editorTitle.value || "system-design")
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
    const ws = await api.chatDesignAssistant(props.projectId, {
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
  previewMode.value = true;
  activeStep.value = "design";
  await saveEditedDocument("应用 AI 对话修订");
}
</script>

<template>
  <div class="des-wb">
    <!-- Top 3-step focused navigation + AI chat toggle -->
    <div class="step-nav">
      <div class="step-tabs">
        <button
          type="button"
          :class="['step-tab', activeStep === 'input' ? 'active' : '']"
          @click="activeStep = 'input'"
        >
          <span class="dot">1</span>
          <span>需求与约束</span>
          <span v-if="hasEffectiveRequirement" class="mini-ok">✓</span>
        </button>

        <button
          type="button"
          :class="['step-tab', activeStep === 'options' ? 'active' : '']"
          @click="activeStep = 'options'"
        >
          <span class="dot">2</span>
          <span>关键选型</span>
          <span v-if="workspace?.session.decisions.length" class="mini-count">
            {{ workspace.session.decisions.length }}
          </span>
        </button>

        <button
          type="button"
          :class="['step-tab', activeStep === 'design' ? 'active' : '']"
          @click="activeStep = 'design'"
        >
          <span class="dot">3</span>
          <span>设计与评审</span>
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
      外部大模型未配置，AI 选型、设计生成与评审暂不可用。
    </p>
    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="notice" class="notice">{{ notice }}</p>
    <p v-if="loading && !workspace" class="muted small">加载中…</p>

    <div v-if="workspace" :class="['wb-layout', chatOpen ? 'with-chat' : '']">
      <div class="wb-pane">
        <!-- STEP 1: Upstream requirement + technical constraints -->
        <div v-if="activeStep === 'input'" class="card pane-card">
          <!-- Upstream Stage-1 requirement bar -->
          <div v-if="workspace.upstream_requirement.source !== 'none'" class="upstream-box">
            <div class="row" style="justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap">
              <div class="row" style="gap: 6px; align-items: center">
                <span class="status-pill covered">
                  {{ workspace.upstream_requirement.source === "confirmed" ? "阶段 1 定稿" : "阶段 1 草稿" }}
                </span>
                <strong>{{ workspace.upstream_requirement.title }}</strong>
                <span v-if="workspace.upstream_requirement.version_no" class="muted small">
                  v{{ workspace.upstream_requirement.version_no }}
                </span>
              </div>
              <button type="button" class="small-btn" @click="useManualReq = !useManualReq">
                {{ useManualReq ? "改用阶段 1 文档" : "自定义需求输入" }}
              </button>
            </div>
            <details v-if="!useManualReq" style="margin-top: 6px">
              <summary class="muted small" style="cursor: pointer">展开查看上游需求</summary>
              <pre class="mini-pre">{{ workspace.upstream_requirement.content_markdown }}</pre>
            </details>
          </div>

          <!-- Manual / override requirement input -->
          <template v-if="useManualReq || workspace.upstream_requirement.source === 'none'">
            <div
              class="drop-strip"
              :class="{ over: dragOver }"
              @dragover.prevent="dragOver = true"
              @dragleave.prevent="dragOver = false"
              @drop.prevent="onDropInput"
            >
              <span class="muted small">
                {{ parsingFile ? "正在解析文件…" : "拖拽或导入需求文档（.md / .txt / .docx）" }}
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
              v-model="requirementOverride"
              rows="7"
              placeholder="粘贴需求规格说明或业务背景…"
            ></textarea>
          </template>

          <div>
            <label>技术栈 / 硬件平台 / 现有约束（可选）</label>
            <textarea
              v-model="constraintsInput"
              rows="3"
              placeholder="例如：主控 STM32L4 + 8MB SPI Flash + Cat.1 模组；或：Python FastAPI + MySQL 8.0，峰值 500 QPS…"
            ></textarea>
          </div>

          <!-- Collapsed references drawer -->
          <details class="ref-bar">
            <summary>
              参考依据（阶段资源 {{ selectedResourceIds.length }}/{{ workspace.available_stage_resources.length }} · 历史设计 {{ selectedHistoryDocIds.length }}/{{ workspace.available_history_docs.length }} · 临时参考 {{ refAttachments.length }}）
            </summary>
            <div class="ref-grid">
              <div>
                <div class="ref-title">阶段 2 规范与模板</div>
                <div v-if="workspace.available_stage_resources.length === 0" class="muted small">
                  使用通用系统设计骨架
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
                <div class="ref-title">过往定稿系统设计</div>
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
              :disabled="analyzing || !workspace.llm_available"
              @click="runAnalyzeOptions"
            >
              {{ analyzing ? "分析选型中…" : "识别关键技术选型" }}
            </button>
            <button
              v-if="can('workflow:manage')"
              type="button"
              :disabled="generating || !workspace.llm_available"
              @click="runGenerateDesign"
            >
              {{ generating ? "生成中…" : "直接生成设计初稿" }}
            </button>
            <button v-if="can('workflow:manage')" type="button" @click="saveInputOnly">保存</button>
          </div>
        </div>

        <!-- STEP 2: Key Architecture & Tech Option Selection -->
        <div v-else-if="activeStep === 'options'" class="card pane-card">
          <div v-if="!hasOptions" class="empty-box">
            <span class="muted small">尚未识别架构选型</span>
            <button
              v-if="can('workflow:manage')"
              type="button"
              class="primary small-btn"
              :disabled="analyzing || !workspace.llm_available"
              @click="runAnalyzeOptions"
            >
              {{ analyzing ? "分析中…" : "立即识别选型" }}
            </button>
          </div>

          <template v-else>
            <p v-if="workspace.session.analysis_summary" class="diag-summary">
              {{ workspace.session.analysis_summary }}
            </p>

            <div v-for="dec in workspace.session.decisions" :key="dec.id" class="dec-card">
              <div class="row" style="justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap">
                <div class="row" style="gap: 6px; align-items: center">
                  <span :class="['sev-pill', dec.severity]">
                    {{ dec.severity === "high" ? "核心" : dec.severity === "medium" ? "重要" : "常规" }}
                  </span>
                  <strong>{{ dec.topic }}</strong>
                </div>
                <label class="defer-check small muted">
                  <input
                    v-if="selectedDecisions[dec.id]"
                    v-model="selectedDecisions[dec.id].deferred"
                    type="checkbox"
                  />
                  暂定
                </label>
              </div>
              <div v-if="dec.context" class="muted small" style="margin: 3px 0 8px">{{ dec.context }}</div>

              <div class="opt-grid">
                <button
                  v-for="opt in dec.options"
                  :key="opt.label"
                  type="button"
                  :class="[
                    'opt-card',
                    selectedDecisions[dec.id]?.choice === opt.label && !selectedDecisions[dec.id]?.deferred
                      ? 'selected'
                      : '',
                  ]"
                  @click="chooseOption(dec.id, opt.label)"
                >
                  <div class="opt-card-head">
                    <span class="opt-card-title">{{ opt.label }}</span>
                    <span v-if="opt.recommended" class="rec-pill">推荐</span>
                  </div>
                  <div v-if="opt.pros" class="opt-meta">优：{{ opt.pros }}</div>
                  <div v-if="opt.cons" class="opt-meta muted">缺：{{ opt.cons }}</div>
                </button>
              </div>

              <div class="row" style="gap: 8px; margin-top: 8px; flex-wrap: wrap">
                <input
                  v-if="selectedDecisions[dec.id]"
                  v-model="selectedDecisions[dec.id].choice"
                  :disabled="selectedDecisions[dec.id].deferred"
                  placeholder="选定方案（可自定义）"
                  style="flex: 1; min-width: 180px"
                />
                <input
                  v-if="selectedDecisions[dec.id]"
                  v-model="selectedDecisions[dec.id].rationale"
                  :disabled="selectedDecisions[dec.id].deferred"
                  placeholder="补充约束或拍板理由（可选）"
                  style="flex: 1.4; min-width: 200px"
                />
              </div>
            </div>

            <div class="action-bar" style="margin-top: 4px">
              <input
                v-model="extraInstruction"
                placeholder="补充设计要求（可选）…"
                style="flex: 1; min-width: 180px"
              />
              <button
                v-if="can('workflow:manage')"
                type="button"
                class="primary"
                :disabled="generating || !workspace.llm_available"
                @click="runGenerateDesign"
              >
                {{ generating ? "生成设计初稿中…" : "生成系统设计初稿" }}
              </button>
              <button v-if="can('workflow:manage')" type="button" @click="saveDecisionsOnly">
                保存选型
              </button>
            </div>
          </template>
        </div>

        <!-- STEP 3: System Design Document + Mermaid Preview + AI Review & 1-Click Revision -->
        <div v-else class="card pane-card">
          <div class="draft-toolbar">
            <input
              v-model="editorTitle"
              placeholder="系统设计文档标题"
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
              {{ previewMode ? "编辑" : "预览（含图表）" }}
            </button>
            <button
              v-if="can('workflow:manage')"
              type="button"
              class="small-btn"
              :disabled="reviewing || !editorMarkdown.trim() || !workspace.llm_available"
              @click="runDesignReview"
            >
              {{ reviewing ? "评审中…" : "AI 设计评审" }}
            </button>
          </div>

          <textarea
            v-if="!previewMode"
            v-model="editorMarkdown"
            rows="20"
            class="md-editor"
            placeholder="点击「生成系统设计初稿」或直接编写 Markdown / Mermaid…"
          ></textarea>
          <MarkdownMermaidPreview v-else :markdown="editorMarkdown" />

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
              @click="runGenerateDesign"
            >
              {{ generating ? "生成中…" : "重新生成" }}
            </button>
          </div>

          <!-- Structured AI Design Review panel (Coverage + P0/P1/P2 Findings + 1-click Revise) -->
          <div v-if="hasReview" class="review-box">
            <div class="row" style="justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap">
              <strong>AI 设计评审报告</strong>
              <div class="row" style="gap: 6px; align-items: center">
                <span v-if="findingCounts.p0 > 0" class="p-pill p0">P0 {{ findingCounts.p0 }}</span>
                <span v-if="findingCounts.p1 > 0" class="p-pill p1">P1 {{ findingCounts.p1 }}</span>
                <span v-if="findingCounts.p2 > 0" class="p-pill p2">P2 {{ findingCounts.p2 }}</span>
                <button
                  v-if="can('workflow:manage')"
                  type="button"
                  class="primary small-btn"
                  :disabled="revising || !workspace.llm_available"
                  @click="runReviseFromReview"
                >
                  {{ revising ? "修订中…" : `按评审意见一键修订 (${checkedFindingIds.length})` }}
                </button>
              </div>
            </div>

            <p v-if="workspace.session.review_summary" class="small" style="margin: 6px 0 10px">
              {{ workspace.session.review_summary }}
            </p>

            <!-- Findings (checkable for 1-click revision) -->
            <div v-if="workspace.session.review_findings.length" class="finding-list">
              <label
                v-for="f in workspace.session.review_findings"
                :key="f.id"
                :class="['finding-card', f.severity.toLowerCase()]"
              >
                <input
                  type="checkbox"
                  :checked="checkedFindingIds.includes(f.id)"
                  @change="toggleFinding(f.id)"
                />
                <div style="flex: 1; min-width: 0">
                  <div class="row" style="gap: 6px; align-items: center; flex-wrap: wrap">
                    <span :class="['p-pill', f.severity.toLowerCase()]">{{ f.severity }}</span>
                    <strong>{{ f.title }}</strong>
                    <span class="muted small">{{ f.category }}</span>
                  </div>
                  <div class="small" style="margin-top: 3px">{{ f.detail }}</div>
                  <div class="muted small" style="margin-top: 2px">改进：{{ f.suggestion }}</div>
                </div>
              </label>
            </div>

            <!-- Requirement coverage matrix -->
            <details v-if="workspace.session.coverage_items.length" style="margin-top: 10px">
              <summary class="small" style="cursor: pointer; font-weight: 600">
                需求覆盖核对（{{ workspace.session.coverage_items.length }} 项）
              </summary>
              <div class="cov-list">
                <div v-for="c in workspace.session.coverage_items" :key="c.id" class="cov-row">
                  <span :class="['status-pill', c.status]">
                    {{ c.status === "covered" ? "已覆盖" : c.status === "partial" ? "部分" : "遗漏" }}
                  </span>
                  <span class="small"><strong>{{ c.requirement }}</strong></span>
                  <span class="muted small">{{ c.design_ref }} · {{ c.note }}</span>
                </div>
              </div>
            </details>
          </div>
        </div>
      </div>

      <!-- Collapsible right-hand plain-text side chat -->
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
            随时讨论架构方案、接口契约或要求修改设计稿。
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
                应用到设计稿
              </button>
            </div>
          </div>
        </div>

        <div class="chat-compose">
          <textarea
            v-model="chatInput"
            rows="3"
            placeholder="提问或要求补充图表/章节（Ctrl+Enter 发送）…"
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
.des-wb {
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
.upstream-box {
  padding: 9px 12px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
}
.mini-pre {
  margin: 8px 0 0;
  padding: 10px;
  border-radius: var(--radius-sm);
  background: var(--surface-1);
  border: 1px solid var(--border-subtle);
  white-space: pre-wrap;
  word-break: break-word;
  font-family: var(--font-mono);
  font-size: 12px;
  max-height: 220px;
  overflow-y: auto;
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
.diag-summary {
  margin: 0;
  font-size: 13.5px;
  color: var(--text-1);
}
.dec-card {
  padding: 11px 13px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
}
.opt-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 8px;
}
.opt-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: flex-start;
  gap: 4px;
  width: 100%;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--surface-1);
  text-align: left;
  cursor: pointer;
  white-space: normal;
}
.opt-card:hover {
  border-color: var(--border-strong);
}
.opt-card.selected {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.opt-card-head {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
}
.opt-card-title {
  font-weight: 600;
  font-size: 13px;
  color: var(--text-1);
}
.opt-card.selected .opt-card-title {
  color: var(--accent);
}
.rec-pill {
  margin-left: auto;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--ok-soft);
  color: var(--ok);
  font-size: 10.5px;
  font-weight: 600;
  white-space: nowrap;
}
.opt-meta {
  font-size: 12px;
  line-height: 1.4;
  color: var(--text-2);
  text-align: left;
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
.review-box {
  margin-top: 6px;
  padding-top: 12px;
  border-top: 1px solid var(--border-subtle);
}
.finding-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.finding-card {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 9px 11px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  cursor: pointer;
  font-weight: 400;
  margin: 0;
}
.finding-card input {
  width: auto;
  margin-top: 3px;
}
.finding-card.p0 {
  border-left: 3px solid var(--danger);
}
.finding-card.p1 {
  border-left: 3px solid var(--warn);
}
.finding-card.p2 {
  border-left: 3px solid var(--info);
}
.cov-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: 8px;
}
.cov-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 6px 8px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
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
.sev-pill,
.p-pill {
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
.sev-pill.medium,
.p-pill.p1 {
  background: var(--warn-soft);
  color: var(--warn);
}
.status-pill.missing,
.sev-pill.high,
.p-pill.p0 {
  background: var(--danger-soft);
  color: var(--danger);
}
.sev-pill.low,
.p-pill.p2 {
  background: var(--info-soft);
  color: var(--info);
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
