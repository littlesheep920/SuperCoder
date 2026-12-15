<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { api } from "../api/client";
import type {
  RequirementAttachment,
  RequirementClarificationAnswer,
  TestCoverageStatus,
  TestDocument,
  TestWorkspace,
} from "../api/types";
import { useCapabilities } from "../composables/useCapabilities";
import { formatDateTime } from "../utils/time";
import MarkdownMermaidPreview from "./MarkdownMermaidPreview.vue";

const props = defineProps<{
  projectId: string;
}>();

const emit = defineEmits<{
  (e: "confirmed", payload: { doc: TestDocument; projectStatus: string }): void;
}>();

const { can } = useCapabilities();
const canEdit = computed(() => can("workflow:manage"));

const loading = ref(false);
const workspace = ref<TestWorkspace | null>(null);
const error = ref("");
const notice = ref("");

const activeStep = ref<"input" | "audit" | "report">("input");
const chatOpen = ref(false);

// Step 1 form
const rawTestInput = ref("");
const environmentNotes = ref("");
const attachments = ref<RequirementAttachment[]>([]);
const selectedResourceIds = ref<string[]>([]);
const selectedHistoryIds = ref<string[]>([]);

// Step 2 answers
const answers = ref<Record<string, RequirementClarificationAnswer>>({});
const extraInstruction = ref("");

// Step 3 report state
const selectedDocId = ref<string>("");
const docTitle = ref("");
const docMarkdown = ref("");
const docVerdict = ref<"go" | "conditional_go" | "no_go">("conditional_go");
const docViewMode = ref<"preview" | "edit">("preview");
const completeProjectOnConfirm = ref(true);

// Side chat
const chatInput = ref("");

// Loading flags
const savingInput = ref(false);
const analyzing = ref(false);
const generating = ref(false);
const savingDoc = ref(false);
const confirming = ref(false);
const chatting = ref(false);
const uploadingFile = ref(false);

const activeDoc = computed<TestDocument | null>(() => {
  if (!workspace.value?.documents.length) return null;
  return (
    workspace.value.documents.find((d) => d.doc_id === selectedDocId.value) ??
    workspace.value.documents[0]
  );
});

const verdictMeta: Record<string, { label: string; cls: string }> = {
  go: { label: "建议放行（Go）", cls: "verdict-go" },
  conditional_go: { label: "有条件放行（Conditional Go）", cls: "verdict-cond" },
  no_go: { label: "建议拦截（No-Go）", cls: "verdict-nogo" },
  pending: { label: "待判定", cls: "verdict-cond" },
};

const covStatusLabel: Record<TestCoverageStatus, string> = {
  passed: "已通过",
  failed: "失败",
  partial: "部分覆盖",
  not_tested: "未测",
};

function syncFromWorkspace(ws: TestWorkspace, pickStep = false) {
  workspace.value = ws;
  rawTestInput.value = ws.session.raw_test_input || "";
  environmentNotes.value = ws.session.environment_notes || "";
  attachments.value = [...(ws.session.attachments || [])];
  selectedResourceIds.value = [...(ws.session.selected_resource_ids || [])];
  selectedHistoryIds.value = [...(ws.session.selected_history_doc_ids || [])];

  const nextAns: Record<string, RequirementClarificationAnswer> = {};
  for (const f of ws.session.followups || []) {
    const prev = ws.session.followup_answers?.[f.id];
    nextAns[f.id] = {
      answer: prev?.answer ?? "",
      deferred: Boolean(prev?.deferred ?? false),
    };
  }
  answers.value = nextAns;

  if (ws.documents.length) {
    const target = ws.documents.find((d) => d.doc_id === selectedDocId.value) ?? ws.documents[0];
    selectedDocId.value = target.doc_id;
    docTitle.value = target.title;
    docMarkdown.value = target.content_markdown;
    docVerdict.value = target.verdict;
  } else {
    selectedDocId.value = "";
    docTitle.value = `${ws.project.name} · 集成测试验收报告`;
    docMarkdown.value = "";
    docVerdict.value =
      ws.session.verdict_recommendation === "go" ||
      ws.session.verdict_recommendation === "no_go"
        ? ws.session.verdict_recommendation
        : "conditional_go";
  }

  if (pickStep) {
    if (ws.documents.length) activeStep.value = "report";
    else if (ws.session.coverage_items.length) activeStep.value = "audit";
    else activeStep.value = "input";
  }
}

async function loadWorkspace(pickStep = true) {
  if (!props.projectId) return;
  loading.value = true;
  error.value = "";
  try {
    const ws = await api.getTestWorkspace(props.projectId);
    syncFromWorkspace(ws, pickStep);
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
}

function selectDocument(docId: string) {
  if (!workspace.value) return;
  const found = workspace.value.documents.find((d) => d.doc_id === docId);
  if (!found) return;
  selectedDocId.value = found.doc_id;
  docTitle.value = found.title;
  docMarkdown.value = found.content_markdown;
  docVerdict.value = found.verdict;
}

function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const str = String(reader.result || "");
      const idx = str.indexOf(",");
      resolve(idx >= 0 ? str.slice(idx + 1) : str);
    };
    reader.onerror = () => reject(new Error("读取本地文件失败"));
    reader.readAsDataURL(file);
  });
}

async function handleFileUpload(ev: Event, role: "input" | "reference") {
  const input = ev.target as HTMLInputElement;
  const files = input.files;
  if (!files || !files.length) return;
  uploadingFile.value = true;
  error.value = "";
  notice.value = "";
  try {
    for (const file of Array.from(files)) {
      const b64 = await readFileAsBase64(file);
      const parsed = await api.parseTestFile(props.projectId, {
        filename: file.name,
        content_base64: b64,
      });
      attachments.value.push({
        filename: parsed.filename,
        role,
        content: parsed.content,
        char_count: parsed.char_count,
      });
    }
    notice.value = `已导入 ${files.length} 个文件`;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    uploadingFile.value = false;
    input.value = "";
  }
}

function removeAttachment(idx: number) {
  attachments.value.splice(idx, 1);
}

function toggleId(arr: string[], id: string) {
  const idx = arr.indexOf(id);
  if (idx >= 0) arr.splice(idx, 1);
  else arr.push(id);
}

async function saveInputOnly() {
  error.value = "";
  notice.value = "";
  savingInput.value = true;
  try {
    const ws = await api.saveTestInput(props.projectId, {
      raw_test_input: rawTestInput.value,
      environment_notes: environmentNotes.value,
      attachments: attachments.value,
      selected_resource_ids: selectedResourceIds.value,
      selected_history_doc_ids: selectedHistoryIds.value,
    });
    syncFromWorkspace(ws, false);
    notice.value = "测试数据已暂存";
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    savingInput.value = false;
  }
}

async function runAnalyze() {
  error.value = "";
  notice.value = "";
  analyzing.value = true;
  try {
    const ws = await api.analyzeTestResults(props.projectId, {
      raw_test_input: rawTestInput.value,
      environment_notes: environmentNotes.value,
      attachments: attachments.value,
      selected_resource_ids: selectedResourceIds.value,
      selected_history_doc_ids: selectedHistoryIds.value,
    });
    syncFromWorkspace(ws, false);
    activeStep.value = "audit";
    notice.value = `核对完成：${ws.metrics.passed} 项通过，${ws.metrics.failed} 项失败，${ws.metrics.not_tested} 项未测`;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    analyzing.value = false;
  }
}

async function runGenerateReport(fromInputDirectly = false) {
  error.value = "";
  notice.value = "";
  generating.value = true;
  try {
    const payload = fromInputDirectly
      ? {
          raw_test_input: rawTestInput.value,
          environment_notes: environmentNotes.value,
          attachments: attachments.value,
          selected_resource_ids: selectedResourceIds.value,
          selected_history_doc_ids: selectedHistoryIds.value,
          extra_instruction: extraInstruction.value,
        }
      : {
          followup_answers: answers.value,
          extra_instruction: extraInstruction.value,
        };
    const ws = await api.generateTestReport(props.projectId, payload);
    if (ws.latest_document) {
      selectedDocId.value = ws.latest_document.doc_id;
    }
    syncFromWorkspace(ws, false);
    activeStep.value = "report";
    docViewMode.value = "preview";
    notice.value = `已生成验收报告 v${ws.documents[0]?.version_no ?? 1}`;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    generating.value = false;
  }
}

async function saveManualRevision() {
  error.value = "";
  notice.value = "";
  savingDoc.value = true;
  try {
    const ws = await api.saveTestDocument(props.projectId, {
      title: docTitle.value.trim() || `${workspace.value?.project.name ?? ""} · 集成测试验收报告`,
      content_markdown: docMarkdown.value,
      verdict: docVerdict.value,
      note: "人工修订",
    });
    if (ws.latest_document) selectedDocId.value = ws.latest_document.doc_id;
    syncFromWorkspace(ws, false);
    notice.value = `已保存为 v${ws.documents[0]?.version_no ?? 1}`;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    savingDoc.value = false;
  }
}

async function confirmCurrentDoc() {
  if (!activeDoc.value) return;
  error.value = "";
  notice.value = "";
  confirming.value = true;
  try {
    const ws = await api.confirmTestDocument(props.projectId, activeDoc.value.doc_id, {
      complete_project: completeProjectOnConfirm.value,
    });
    syncFromWorkspace(ws, false);
    if (ws.confirmed_document) {
      emit("confirmed", {
        doc: ws.confirmed_document,
        projectStatus: ws.project.status,
      });
    }
    notice.value = completeProjectOnConfirm.value
      ? `报告 v${activeDoc.value.version_no} 已定稿沉淀，项目已标记为「已完成」`
      : `报告 v${activeDoc.value.version_no} 已定稿并沉淀进历史参考库`;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    confirming.value = false;
  }
}

function exportCurrentReport() {
  if (!docMarkdown.value.trim()) return;
  const blob = new Blob([docMarkdown.value], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  const ver = activeDoc.value?.version_no ?? 1;
  a.href = url;
  a.download = `${(docTitle.value || "集成测试验收报告").replace(/[\\/:*?"<>|]+/g, "-")}-v${ver}.md`;
  a.click();
  URL.revokeObjectURL(url);
}

async function sendChat() {
  const msg = chatInput.value.trim();
  if (!msg) return;
  error.value = "";
  chatting.value = true;
  try {
    const ws = await api.chatTestAssistant(props.projectId, {
      message: msg,
      current_markdown: docMarkdown.value || undefined,
    });
    syncFromWorkspace(ws, false);
    chatInput.value = "";
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    chatting.value = false;
  }
}

async function applySuggestedMarkdown(md: string) {
  docMarkdown.value = md;
  activeStep.value = "report";
  await saveManualRevision();
}

watch(
  () => props.projectId,
  () => {
    selectedDocId.value = "";
    void loadWorkspace(true);
  },
);

onMounted(() => void loadWorkspace(true));
</script>

<template>
  <div class="test-wb">
    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="notice" class="notice">{{ notice }}</p>

    <div v-if="loading && !workspace" class="card muted">加载测试报告工作台…</div>

    <template v-else-if="workspace">
      <!-- Top 3-step focused switcher + side chat toggle -->
      <div class="wb-bar card">
        <div class="step-tabs">
          <button
            type="button"
            :class="['step-tab', activeStep === 'input' ? 'active' : '']"
            @click="activeStep = 'input'"
          >
            <span class="num">1</span>
            测试数据
          </button>
          <button
            type="button"
            :class="['step-tab', activeStep === 'audit' ? 'active' : '']"
            @click="activeStep = 'audit'"
          >
            <span class="num">2</span>
            核对与补全
            <span v-if="workspace.session.coverage_items.length" class="mini-pill">
              {{ workspace.metrics.passed }}/{{ workspace.metrics.total_items }}
            </span>
          </button>
          <button
            type="button"
            :class="['step-tab', activeStep === 'report' ? 'active' : '']"
            @click="activeStep = 'report'"
          >
            <span class="num">3</span>
            验收报告
            <span v-if="workspace.documents.length" class="mini-pill">v{{ workspace.documents[0].version_no }}</span>
          </button>
        </div>

        <button
          type="button"
          :class="['chat-toggle', chatOpen ? 'open' : '']"
          @click="chatOpen = !chatOpen"
        >
          AI 对话<span v-if="workspace.messages.length" class="chat-cnt">{{ workspace.messages.length }}</span>
        </button>
      </div>

      <div :class="['wb-body', chatOpen ? 'with-chat' : '']">
        <div class="wb-main">
          <!-- STEP 1: Natural-language test data & multi-format upload -->
          <div v-if="activeStep === 'input'" class="card panel">
            <div class="top-row">
              <div class="upstream-chips">
                <span :class="['src-chip', workspace.upstream_summary.requirement_source !== 'none' ? 'ok' : '']">
                  需求：{{
                    workspace.upstream_summary.requirement_source === "confirmed"
                      ? `定稿 v${workspace.upstream_summary.requirement_version}`
                      : workspace.upstream_summary.requirement_source === "draft"
                        ? `草稿 v${workspace.upstream_summary.requirement_version}`
                        : "未填写"
                  }}
                </span>
                <span :class="['src-chip', workspace.upstream_summary.design_source !== 'none' ? 'ok' : '']">
                  设计：{{
                    workspace.upstream_summary.design_source === "confirmed"
                      ? `定稿 v${workspace.upstream_summary.design_version}`
                      : workspace.upstream_summary.design_source === "draft"
                        ? `草稿 v${workspace.upstream_summary.design_version}`
                        : "未填写"
                  }}
                </span>
                <span :class="['src-chip', workspace.upstream_summary.dev_total_tasks > 0 ? 'ok' : '']">
                  开发：{{ workspace.upstream_summary.dev_done_tasks }}/{{ workspace.upstream_summary.dev_total_tasks }}
                </span>
              </div>

              <label v-if="canEdit" class="file-btn">
                <input
                  type="file"
                  multiple
                  accept=".md,.txt,.log,.csv,.json,.docx"
                  @change="handleFileUpload($event, 'input')"
                />
                {{ uploadingFile ? "解析中…" : "+ 上传测试数据 / 日志" }}
              </label>
            </div>

            <textarea
              v-model="rawTestInput"
              rows="8"
              placeholder="直接用自然语言描述本次测试过程、实测数据、通过/失败项和异常现象，或点击右上角上传 .log / .csv / .json / .md / .docx 测试文件…"
              :disabled="!canEdit"
            ></textarea>

            <div v-if="attachments.filter((a) => a.role !== 'reference').length" class="chip-row">
              <span
                v-for="(att, idx) in attachments"
                v-show="att.role !== 'reference'"
                :key="att.filename + idx"
                class="att-chip"
              >
                {{ att.filename }}（{{ att.char_count }} 字）
                <button v-if="canEdit" type="button" class="x-btn" @click="removeAttachment(idx)">×</button>
              </span>
            </div>

            <input
              v-model="environmentNotes"
              placeholder="测试环境 / 固件或代码版本 / 样本量（可选，例：固件 v1.2.0-rc1，温箱 -20℃~25℃，样机 5 台）"
              style="margin-top: 10px"
              :disabled="!canEdit"
            />

            <!-- Collapsed references drawer -->
            <details class="ref-drawer">
              <summary>
                <span>
                  参考依据（规范 {{ selectedResourceIds.length }} · 历史测试报告 {{ selectedHistoryIds.length }}）
                </span>
              </summary>
              <div class="ref-body">
                <div v-if="workspace.available_stage_resources.length" style="margin-bottom: 10px">
                  <div class="small muted" style="margin-bottom: 4px">阶段 4 测试规范资源</div>
                  <div class="res-list">
                    <label
                      v-for="r in workspace.available_stage_resources"
                      :key="r.resource_id"
                      class="res-opt"
                    >
                      <input
                        type="checkbox"
                        :checked="selectedResourceIds.includes(r.resource_id)"
                        :disabled="!canEdit"
                        @change="toggleId(selectedResourceIds, r.resource_id)"
                      />
                      <span class="kind-pill">{{ r.kind }}</span>
                      <span>{{ r.name }}</span>
                    </label>
                  </div>
                </div>

                <div v-if="workspace.available_history_docs.length" style="margin-bottom: 10px">
                  <div class="small muted" style="margin-bottom: 4px">过往同类项目已定稿测试报告</div>
                  <div class="res-list">
                    <label
                      v-for="h in workspace.available_history_docs"
                      :key="h.doc_id"
                      class="res-opt"
                    >
                      <input
                        type="checkbox"
                        :checked="selectedHistoryIds.includes(h.doc_id)"
                        :disabled="!canEdit"
                        @change="toggleId(selectedHistoryIds, h.doc_id)"
                      />
                      <span>{{ h.project_name }} · v{{ h.version_no }}（相关度 {{ Math.round(h.relevance_score * 100) }}%）</span>
                    </label>
                  </div>
                </div>

                <div class="row" style="gap: 8px; flex-wrap: wrap">
                  <label v-if="canEdit" class="file-btn">
                    <input
                      type="file"
                      multiple
                      accept=".md,.txt,.docx"
                      @change="handleFileUpload($event, 'reference')"
                    />
                    + 附加报告模板参考
                  </label>
                  <span
                    v-for="(att, idx) in attachments"
                    v-show="att.role === 'reference'"
                    :key="att.filename + idx"
                    class="att-chip"
                  >
                    参考：{{ att.filename }}
                    <button v-if="canEdit" type="button" class="x-btn" @click="removeAttachment(idx)">×</button>
                  </span>
                </div>
              </div>
            </details>

            <div class="action-row">
              <button
                v-if="canEdit"
                class="primary"
                :disabled="analyzing || !workspace.llm_available || (!rawTestInput.trim() && !attachments.length)"
                @click="runAnalyze"
              >
                {{ analyzing ? "核对中…" : "AI 核对覆盖与漏测" }}
              </button>
              <button
                v-if="canEdit"
                type="button"
                :disabled="generating || !workspace.llm_available || (!rawTestInput.trim() && !attachments.length)"
                @click="runGenerateReport(true)"
              >
                {{ generating ? "生成中…" : "跳过核对直接生成报告" }}
              </button>
              <button v-if="canEdit" type="button" :disabled="savingInput" @click="saveInputOnly">
                {{ savingInput ? "保存中…" : "暂存" }}
              </button>
            </div>
          </div>

          <!-- STEP 2: Coverage Audit, Defects & Follow-ups -->
          <div v-else-if="activeStep === 'audit'" class="card panel">
            <template v-if="workspace.session.coverage_items.length">
              <div class="audit-banner">
                <span :class="['verdict-pill', verdictMeta[workspace.session.verdict_recommendation]?.cls]">
                  {{ verdictMeta[workspace.session.verdict_recommendation]?.label }}
                </span>
                <span class="small">{{ workspace.session.analysis_summary }}</span>
              </div>

              <div class="metric-chips">
                <span class="m-chip ok">已通过 {{ workspace.metrics.passed }}</span>
                <span class="m-chip danger">失败 {{ workspace.metrics.failed }}</span>
                <span class="m-chip warn">部分覆盖 {{ workspace.metrics.partial }}</span>
                <span class="m-chip muted-chip">未测 {{ workspace.metrics.not_tested }}</span>
              </div>

              <!-- Coverage items -->
              <div class="sec-title">验收覆盖核对（{{ workspace.session.coverage_items.length }} 项）</div>
              <div class="cov-list">
                <div
                  v-for="cov in workspace.session.coverage_items"
                  :key="cov.id"
                  :class="['cov-row', `cov-${cov.status}`]"
                >
                  <div class="cov-head">
                    <span :class="['st-badge', `st-${cov.status}`]">{{ covStatusLabel[cov.status] }}</span>
                    <span class="src-tag">{{ cov.source }}</span>
                    <strong>{{ cov.item }}</strong>
                  </div>
                  <div class="cov-detail small muted">
                    <span v-if="cov.evidence">实测：{{ cov.evidence }}</span>
                    <span v-if="cov.note"> · {{ cov.note }}</span>
                  </div>
                </div>
              </div>

              <!-- Defects -->
              <template v-if="workspace.session.defects.length">
                <div class="sec-title" style="margin-top: 14px">
                  已识别缺陷与风险（{{ workspace.session.defects.length }} 项）
                </div>
                <div class="defect-list">
                  <div
                    v-for="def in workspace.session.defects"
                    :key="def.id"
                    :class="['defect-card', `sev-${def.severity.toLowerCase()}`]"
                  >
                    <div class="row" style="gap: 8px; margin-bottom: 4px">
                      <span :class="['sev-pill', `sev-${def.severity.toLowerCase()}`]">{{ def.severity }}</span>
                      <strong>{{ def.title }}</strong>
                    </div>
                    <div class="small">{{ def.detail }}</div>
                    <div v-if="def.suggestion" class="small muted" style="margin-top: 3px">
                      建议：{{ def.suggestion }}
                    </div>
                  </div>
                </div>
              </template>

              <!-- Follow-ups -->
              <template v-if="workspace.session.followups.length">
                <div class="sec-title" style="margin-top: 14px">
                  待补充信息 / 漏测确认（{{ workspace.session.followups.length }} 项）
                </div>
                <div class="fup-list">
                  <div v-for="f in workspace.session.followups" :key="f.id" class="fup-card">
                    <div class="row between" style="gap: 8px; flex-wrap: wrap; margin-bottom: 4px">
                      <strong>{{ f.topic }}</strong>
                      <label class="small muted">
                        <input
                          type="checkbox"
                          v-model="answers[f.id].deferred"
                          :disabled="!canEdit"
                        />
                        本期暂不测 / 已知风险
                      </label>
                    </div>
                    <div class="small muted" style="margin-bottom: 6px">{{ f.question }}</div>
                    <input
                      v-if="!answers[f.id].deferred"
                      v-model="answers[f.id].answer"
                      :placeholder="`补充实测数据或说明（留空将按「${f.default_note}」记入报告）`"
                      :disabled="!canEdit"
                    />
                  </div>
                </div>
              </template>

              <input
                v-if="canEdit"
                v-model="extraInstruction"
                placeholder="生成报告额外要求（可选，如：突出量产准出风险与压测数据）"
                style="margin-top: 12px"
              />

              <div class="action-row">
                <button
                  v-if="canEdit"
                  class="primary"
                  :disabled="generating || !workspace.llm_available"
                  @click="runGenerateReport(false)"
                >
                  {{ generating ? "生成中…" : "生成集成测试验收报告" }}
                </button>
                <button type="button" @click="activeStep = 'input'">返回补充测试数据</button>
              </div>
            </template>

            <div v-else class="empty-box muted">
              请先在「1 测试数据」输入实测结果并点击「AI 核对覆盖与漏测」。
            </div>
          </div>

          <!-- STEP 3: Integration Test Acceptance Report -->
          <div v-else class="card panel">
            <template v-if="activeDoc || docMarkdown">
              <!-- Verdict & Metrics Banner -->
              <div :class="['verdict-banner', verdictMeta[docVerdict]?.cls]">
                <div class="verdict-left">
                  <strong>{{ verdictMeta[docVerdict]?.label }}</strong>
                  <span v-if="workspace.metrics.total_items" class="small">
                    通过 {{ workspace.metrics.passed }} · 失败 {{ workspace.metrics.failed }} · 部分
                    {{ workspace.metrics.partial }} · 未测 {{ workspace.metrics.not_tested }}
                  </span>
                </div>
                <select
                  v-if="canEdit"
                  v-model="docVerdict"
                  class="verdict-select"
                  title="可手动调整准出结论"
                >
                  <option value="go">建议放行（Go）</option>
                  <option value="conditional_go">有条件放行（Conditional Go）</option>
                  <option value="no_go">建议拦截（No-Go）</option>
                </select>
              </div>

              <!-- Toolbar: Version + Mode switch -->
              <div class="doc-toolbar">
                <div class="row" style="gap: 8px; flex-wrap: wrap">
                  <select
                    v-if="workspace.documents.length"
                    :value="selectedDocId"
                    class="ver-select"
                    @change="selectDocument(($event.target as HTMLSelectElement).value)"
                  >
                    <option v-for="d in workspace.documents" :key="d.doc_id" :value="d.doc_id">
                      v{{ d.version_no }} · {{ d.status === "confirmed" ? "已定稿" : d.status === "superseded" ? "历史定稿" : "草稿" }} · {{ formatDateTime(d.created_at) }}
                    </option>
                  </select>
                  <div class="view-toggle">
                    <button
                      type="button"
                      :class="['vt-btn', docViewMode === 'preview' ? 'active' : '']"
                      @click="docViewMode = 'preview'"
                    >
                      预览（含图表）
                    </button>
                    <button
                      type="button"
                      :class="['vt-btn', docViewMode === 'edit' ? 'active' : '']"
                      @click="docViewMode = 'edit'"
                    >
                      编辑源码
                    </button>
                  </div>
                </div>
              </div>

              <MarkdownMermaidPreview
                v-if="docViewMode === 'preview'"
                :markdown="docMarkdown"
              />

              <template v-else>
                <input
                  v-model="docTitle"
                  placeholder="验收报告标题"
                  style="margin-bottom: 8px"
                  :disabled="!canEdit"
                />
                <textarea
                  v-model="docMarkdown"
                  rows="20"
                  class="md-editor"
                  :disabled="!canEdit"
                ></textarea>
              </template>

              <!-- Confirm & Export bar -->
              <div class="confirm-bar">
                <div class="row" style="gap: 8px; flex-wrap: wrap">
                  <button
                    v-if="canEdit && activeDoc"
                    class="primary"
                    :disabled="confirming"
                    @click="confirmCurrentDoc"
                  >
                    {{
                      confirming
                        ? "定稿中…"
                        : activeDoc.status === "confirmed"
                          ? "已定稿 ✓"
                          : "确认定稿"
                    }}
                  </button>
                  <label
                    v-if="canEdit && activeDoc && workspace.project.status !== 'completed'"
                    class="small complete-check"
                  >
                    <input type="checkbox" v-model="completeProjectOnConfirm" />
                    同步将本项目标记为已完成
                  </label>
                  <span v-else-if="workspace.project.status === 'completed'" class="done-chip">
                    项目已结项 ✓
                  </span>
                </div>

                <div class="row" style="gap: 8px; flex-wrap: wrap">
                  <button v-if="canEdit" type="button" :disabled="savingDoc" @click="saveManualRevision">
                    {{ savingDoc ? "保存中…" : "保存新版本" }}
                  </button>
                  <button type="button" @click="exportCurrentReport">导出 .md</button>
                  <button
                    v-if="canEdit"
                    type="button"
                    :disabled="generating || !workspace.llm_available"
                    @click="runGenerateReport(false)"
                  >
                    {{ generating ? "生成中…" : "重新生成" }}
                  </button>
                </div>
              </div>
            </template>

            <div v-else class="empty-box muted">
              尚未生成验收报告，请在步骤 1 或步骤 2 点击生成。
            </div>
          </div>
        </div>

        <!-- Collapsible right-hand context-aware side chat -->
        <aside v-if="chatOpen" class="card chat-drawer">
          <div class="chat-head">
            <strong>AI 对话</strong>
            <button type="button" class="x-btn" @click="chatOpen = false">×</button>
          </div>
          <div class="chat-list">
            <div v-if="!workspace.messages.length" class="muted small" style="padding: 8px 0">
              可随时补充新测出的数据、讨论失败日志根因或让 AI 改写报告章节。
            </div>
            <div
              v-for="m in workspace.messages"
              :key="m.message_id"
              :class="['msg-bubble', m.role === 'user' ? 'user' : 'assistant']"
            >
              <div class="msg-meta">
                <span>{{ m.role === "user" ? "我" : "AI" }}</span>
                <span class="muted">{{ formatDateTime(m.created_at) }}</span>
              </div>
              <div class="msg-text">{{ m.content }}</div>
              <button
                v-if="m.suggested_markdown && canEdit"
                type="button"
                class="primary small-btn"
                style="margin-top: 8px"
                @click="applySuggestedMarkdown(m.suggested_markdown)"
              >
                应用到报告
              </button>
            </div>
          </div>
          <div class="chat-input-box">
            <textarea
              v-model="chatInput"
              rows="2"
              placeholder="补充测试数据、追问失败根因或要求更新报告（Ctrl+Enter 发送）…"
              :disabled="!canEdit || chatting || !workspace.llm_available"
              @keydown.ctrl.enter="sendChat"
            ></textarea>
            <button
              class="primary"
              :disabled="!canEdit || chatting || !chatInput.trim() || !workspace.llm_available"
              @click="sendChat"
            >
              {{ chatting ? "思考中…" : "发送" }}
            </button>
          </div>
        </aside>
      </div>
    </template>
  </div>
</template>

<style scoped>
.test-wb {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.wb-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 10px 14px;
  flex-wrap: wrap;
}
.step-tabs {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.step-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 14px;
  border-radius: 999px;
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  color: var(--text-2);
  font-size: 13px;
  font-weight: 500;
}
.step-tab .num {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  background: var(--surface-1);
  color: var(--text-2);
}
.step-tab.active {
  background: var(--accent-soft);
  border-color: var(--accent);
  color: var(--accent);
  font-weight: 600;
}
.step-tab.active .num {
  background: var(--accent);
  color: #fff;
}
.mini-pill {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 999px;
  background: var(--surface-1);
  color: var(--text-2);
}
.chat-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 12px;
  font-size: 13px;
}
.chat-toggle.open {
  background: var(--accent-soft);
  border-color: var(--accent);
  color: var(--accent);
}
.chat-cnt {
  font-size: 11px;
  padding: 0 6px;
  border-radius: 999px;
  background: var(--surface-1);
}
.wb-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 12px;
  align-items: start;
}
.wb-body.with-chat {
  grid-template-columns: minmax(0, 1fr) 360px;
}
.panel {
  padding: 16px 18px;
}
.top-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.upstream-chips {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.src-chip {
  font-size: 12px;
  padding: 3px 10px;
  border-radius: 999px;
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
  color: var(--text-2);
}
.src-chip.ok {
  background: var(--ok-soft);
  border-color: var(--ok);
  color: var(--ok);
  font-weight: 500;
}
.file-btn {
  display: inline-flex;
  align-items: center;
  padding: 5px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  font-size: 12.5px;
  cursor: pointer;
}
.file-btn input {
  display: none;
}
.chip-row {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-top: 8px;
}
.att-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
  font-size: 12px;
}
.ref-drawer {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  padding: 8px 12px;
  margin-top: 12px;
}
.ref-drawer summary {
  cursor: pointer;
  font-size: 13px;
  color: var(--text-2);
  font-weight: 500;
}
.ref-body {
  margin-top: 10px;
}
.res-list {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.res-opt {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12.5px;
  padding: 3px 8px;
  border-radius: var(--radius-sm);
  background: var(--surface-1);
  border: 1px solid var(--border-subtle);
}
.kind-pill {
  font-size: 10.5px;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}
.action-row {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 14px;
}
.audit-banner {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
  margin-bottom: 10px;
}
.verdict-pill {
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 700;
}
.verdict-go {
  background: var(--ok-soft);
  color: var(--ok);
  border: 1px solid var(--ok);
}
.verdict-cond {
  background: var(--warn-soft);
  color: var(--warn);
  border: 1px solid var(--warn);
}
.verdict-nogo {
  background: var(--danger-soft);
  color: var(--danger);
  border: 1px solid var(--danger);
}
.metric-chips {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.m-chip {
  font-size: 12px;
  padding: 2px 10px;
  border-radius: 999px;
  font-weight: 600;
}
.m-chip.ok {
  background: var(--ok-soft);
  color: var(--ok);
}
.m-chip.danger {
  background: var(--danger-soft);
  color: var(--danger);
}
.m-chip.warn {
  background: var(--warn-soft);
  color: var(--warn);
}
.m-chip.muted-chip {
  background: var(--surface-2);
  color: var(--text-2);
  border: 1px solid var(--border-subtle);
}
.sec-title {
  font-size: 13.5px;
  font-weight: 600;
  margin-bottom: 8px;
}
.cov-list,
.defect-list,
.fup-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.cov-row {
  padding: 9px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  border-left: 3px solid var(--border-strong);
  background: var(--surface-1);
}
.cov-row.cov-passed {
  border-left-color: var(--ok);
}
.cov-row.cov-failed {
  border-left-color: var(--danger);
}
.cov-row.cov-partial {
  border-left-color: var(--warn);
}
.cov-head {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 3px;
}
.st-badge {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 4px;
  font-weight: 600;
}
.st-passed {
  background: var(--ok-soft);
  color: var(--ok);
}
.st-failed {
  background: var(--danger-soft);
  color: var(--danger);
}
.st-partial {
  background: var(--warn-soft);
  color: var(--warn);
}
.st-not_tested {
  background: var(--surface-2);
  color: var(--text-2);
}
.src-tag {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--surface-2);
  color: var(--text-2);
}
.defect-card {
  padding: 9px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  border-left: 3px solid var(--warn);
  background: var(--surface-2);
}
.defect-card.sev-p0 {
  border-left-color: var(--danger);
}
.sev-pill {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
}
.sev-pill.sev-p0 {
  background: var(--danger-soft);
  color: var(--danger);
}
.sev-pill.sev-p1 {
  background: var(--warn-soft);
  color: var(--warn);
}
.sev-pill.sev-p2 {
  background: var(--info-soft);
  color: var(--info);
}
.fup-card {
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
}
.verdict-banner {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 14px;
  border-radius: var(--radius-sm);
  margin-bottom: 12px;
}
.verdict-left {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.verdict-select {
  width: auto;
  padding: 4px 10px;
  font-size: 12.5px;
  background: var(--surface-1);
}
.doc-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.ver-select {
  width: auto;
  font-size: 12.5px;
  padding: 4px 10px;
}
.view-toggle {
  display: inline-flex;
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  overflow: hidden;
}
.vt-btn {
  border: none;
  border-radius: 0;
  padding: 4px 12px;
  font-size: 12.5px;
  background: var(--surface-2);
  color: var(--text-2);
}
.vt-btn.active {
  background: var(--accent-soft);
  color: var(--accent);
  font-weight: 600;
}
.md-editor {
  width: 100%;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12.5px;
  line-height: 1.55;
}
.confirm-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px solid var(--border-subtle);
}
.complete-check {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--text-2);
}
.done-chip {
  font-size: 12px;
  padding: 3px 10px;
  border-radius: 999px;
  background: var(--ok-soft);
  color: var(--ok);
  font-weight: 600;
}
.empty-box {
  padding: 28px 16px;
  text-align: center;
  font-size: 13px;
  border: 1px dashed var(--border-subtle);
  border-radius: var(--radius-sm);
}
.chat-drawer {
  display: flex;
  flex-direction: column;
  padding: 12px 14px;
  max-height: 760px;
}
.chat-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--border-subtle);
}
.chat-list {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 0;
  min-height: 220px;
}
.msg-bubble {
  padding: 8px 10px;
  border-radius: var(--radius-sm);
  font-size: 13px;
  line-height: 1.55;
  border: 1px solid var(--border-subtle);
}
.msg-bubble.user {
  background: var(--accent-soft);
}
.msg-bubble.assistant {
  background: var(--surface-2);
}
.msg-meta {
  display: flex;
  justify-content: space-between;
  font-size: 11px;
  font-weight: 600;
  margin-bottom: 4px;
}
.msg-text {
  white-space: pre-wrap;
  word-break: break-word;
}
.chat-input-box {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-top: 8px;
  border-top: 1px solid var(--border-subtle);
}
.x-btn {
  border: none;
  background: transparent;
  padding: 0 4px;
  cursor: pointer;
  font-size: 15px;
  color: var(--text-2);
}
.small-btn {
  padding: 4px 10px;
  font-size: 12px;
  white-space: nowrap;
}
.row {
  display: flex;
  align-items: center;
}
.between {
  justify-content: space-between;
}
@media (max-width: 1024px) {
  .wb-body.with-chat {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
