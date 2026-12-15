<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { api } from "../api/client";
import type {
  DevExtractedAsset,
  DevTaskItem,
  DevTaskStatus,
  DevWorkspace,
  RequirementAttachment,
} from "../api/types";
import { useCapabilities } from "../composables/useCapabilities";
import { formatDateTime } from "../utils/time";

const props = defineProps<{
  projectId: string;
}>();

const emit = defineEmits<{
  (e: "updated", ws: DevWorkspace): void;
}>();

const router = useRouter();
const { can } = useCapabilities();
const canEdit = computed(() => can("workflow:manage"));

const loading = ref(false);
const workspace = ref<DevWorkspace | null>(null);
const error = ref("");
const notice = ref("");

const activeTab = ref<"tasks" | "assets">("tasks");
const chatOpen = ref(false);

// Context override & stage resource selection
const contextOverride = ref("");
const extraNotes = ref("");
const attachments = ref<RequirementAttachment[]>([]);
const selectedResourceIds = ref<string[]>([]);
const planExtraInstruction = ref("");

// Tasks state
const tasks = ref<DevTaskItem[]>([]);
const statusFilter = ref<"all" | DevTaskStatus>("all");
const editingTaskId = ref<string | null>(null);
const openBriefTaskId = ref<string | null>(null);
const copiedTaskId = ref<string>("");

// Extracted assets local editable state
const assetCards = ref<DevExtractedAsset[]>([]);
const assetTagsText = ref<Record<string, string>>({});

// Side chat
const chatInput = ref("");

// Action loading flags
const planning = ref(false);
const savingTasks = ref(false);
const briefLoadingId = ref<string | null>(null);
const extracting = ref(false);
const creatingDraftId = ref<string | null>(null);
const chatting = ref(false);
const uploadingFile = ref(false);

const statusLabels: Record<DevTaskStatus, string> = {
  todo: "待开始",
  in_progress: "进行中",
  done: "已完成",
  skipped: "已跳过",
};

const filteredTasks = computed(() => {
  if (statusFilter.value === "all") return tasks.value;
  return tasks.value.filter((t) => t.status === statusFilter.value);
});

const progressPct = computed(() => {
  const active = tasks.value.filter((t) => t.status !== "skipped");
  if (!active.length) return 0;
  const done = active.filter((t) => t.status === "done").length;
  return Math.round((done / active.length) * 100);
});

const notesCount = computed(() => tasks.value.filter((t) => t.notes.trim()).length);

const hasUpstreamContext = computed(() => {
  if (!workspace.value) return false;
  return (
    workspace.value.upstream_requirement.source !== "none" ||
    workspace.value.upstream_design.source !== "none"
  );
});

function syncFromWorkspace(ws: DevWorkspace) {
  workspace.value = ws;
  contextOverride.value = ws.session.context_override || "";
  extraNotes.value = ws.session.extra_notes || "";
  attachments.value = [...(ws.session.attachments || [])];
  selectedResourceIds.value = [...(ws.session.selected_resource_ids || [])];
  tasks.value = (ws.session.tasks || []).map((t) => ({ ...t }));
  assetCards.value = (ws.session.extracted_assets || []).map((a) => ({ ...a, tags: [...(a.tags || [])] }));
  const nextTags: Record<string, string> = {};
  for (const a of assetCards.value) {
    nextTags[a.id] = (a.tags || []).join(", ");
  }
  assetTagsText.value = nextTags;
  emit("updated", ws);
}

async function loadWorkspace() {
  if (!props.projectId) return;
  loading.value = true;
  error.value = "";
  try {
    const ws = await api.getDevWorkspace(props.projectId);
    syncFromWorkspace(ws);
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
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

async function handleFileUpload(ev: Event) {
  const input = ev.target as HTMLInputElement;
  const files = input.files;
  if (!files || !files.length) return;
  uploadingFile.value = true;
  error.value = "";
  notice.value = "";
  try {
    for (const file of Array.from(files)) {
      const b64 = await readFileAsBase64(file);
      const parsed = await api.parseDevFile(props.projectId, {
        filename: file.name,
        content_base64: b64,
      });
      attachments.value.push({
        filename: parsed.filename,
        role: "input",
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

function toggleResource(id: string) {
  const i = selectedResourceIds.value.indexOf(id);
  if (i >= 0) selectedResourceIds.value.splice(i, 1);
  else selectedResourceIds.value.push(id);
}

async function runGeneratePlan() {
  error.value = "";
  notice.value = "";
  planning.value = true;
  try {
    const ws = await api.generateDevPlan(props.projectId, {
      context_override: contextOverride.value,
      attachments: attachments.value,
      selected_resource_ids: selectedResourceIds.value,
      extra_instruction: planExtraInstruction.value,
    });
    syncFromWorkspace(ws);
    statusFilter.value = "all";
    notice.value = `已拆解 ${ws.session.tasks.length} 项开发任务`;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    planning.value = false;
  }
}

async function persistTasks(silent = false) {
  error.value = "";
  if (!silent) notice.value = "";
  savingTasks.value = true;
  try {
    const ws = await api.saveDevTasks(props.projectId, tasks.value);
    syncFromWorkspace(ws);
    if (!silent) notice.value = "进度对照表已保存";
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    savingTasks.value = false;
  }
}

function addManualTask() {
  const newId = `task-${Date.now().toString(36)}`;
  const item: DevTaskItem = {
    id: newId,
    module: "自定义模块",
    title: "新开发任务",
    description: "",
    design_ref: "",
    dod: "",
    priority: "P1",
    status: "todo",
    notes: "",
    agent_brief: "",
    agent_brief_updated_at: null,
  };
  tasks.value.push(item);
  statusFilter.value = "all";
  editingTaskId.value = newId;
}

async function deleteTask(taskId: string) {
  tasks.value = tasks.value.filter((t) => t.id !== taskId);
  if (editingTaskId.value === taskId) editingTaskId.value = null;
  if (openBriefTaskId.value === taskId) openBriefTaskId.value = null;
  await persistTasks(true);
}

async function moveTask(taskId: string, delta: -1 | 1) {
  const idx = tasks.value.findIndex((t) => t.id === taskId);
  const target = idx + delta;
  if (idx < 0 || target < 0 || target >= tasks.value.length) return;
  const [moved] = tasks.value.splice(idx, 1);
  tasks.value.splice(target, 0, moved);
  await persistTasks(true);
}

async function openOrGenerateBrief(task: DevTaskItem, force = false) {
  error.value = "";
  notice.value = "";
  if (!force && openBriefTaskId.value === task.id && task.agent_brief) {
    openBriefTaskId.value = null;
    return;
  }
  openBriefTaskId.value = task.id;
  if (task.agent_brief && !force) return;

  // Ensure any unsaved local task edits (e.g. manual task) exist server-side first
  briefLoadingId.value = task.id;
  try {
    await api.saveDevTasks(props.projectId, tasks.value);
    const ws = await api.generateDevTaskBrief(props.projectId, task.id, {
      force_regenerate: force,
    });
    syncFromWorkspace(ws);
    openBriefTaskId.value = task.id;
    notice.value = `已生成「${task.title}」的外部 Agent 执行指令`;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    briefLoadingId.value = null;
  }
}

async function copyBrief(task: DevTaskItem) {
  if (!task.agent_brief) return;
  try {
    await navigator.clipboard.writeText(task.agent_brief);
    copiedTaskId.value = task.id;
    setTimeout(() => {
      if (copiedTaskId.value === task.id) copiedTaskId.value = "";
    }, 1800);
  } catch {
    error.value = "复制失败，请手动选中文本框内容复制";
  }
}

function exportChecklistMarkdown() {
  if (!workspace.value || !tasks.value.length) return;
  const lines = [
    `# ${workspace.value.project.name} · 开发进度对照表`,
    "",
    workspace.value.session.plan_summary || "",
    "",
    `| 序号 | 状态 | 优先级 | 模块 | 任务 | 关联设计 | 验收标准 (DoD) | 开发备注 |`,
    `| --- | --- | --- | --- | --- | --- | --- | --- |`,
    ...tasks.value.map((t, i) => {
      const esc = (s: string) => (s || "").replace(/\|/g, "\\|").replace(/\n/g, " ");
      return `| ${i + 1} | ${statusLabels[t.status]} | ${t.priority} | ${esc(t.module)} | ${esc(t.title)} | ${esc(t.design_ref)} | ${esc(t.dod)} | ${esc(t.notes)} |`;
    }),
  ];
  const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${workspace.value.project.name.replace(/[\\/:*?"<>|]+/g, "-")}-开发进度对照表.md`;
  a.click();
  URL.revokeObjectURL(url);
}

async function runExtractAssets() {
  error.value = "";
  notice.value = "";
  extracting.value = true;
  try {
    await api.saveDevTasks(props.projectId, tasks.value);
    const ws = await api.extractDevAssets(props.projectId, {
      extra_notes: extraNotes.value,
    });
    syncFromWorkspace(ws);
    notice.value = `已提炼 ${ws.session.extracted_assets.length} 条可复用候选资产`;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    extracting.value = false;
  }
}

async function createResourceDraft(asset: DevExtractedAsset) {
  error.value = "";
  notice.value = "";
  creatingDraftId.value = asset.id;
  try {
    const parsedTags = (assetTagsText.value[asset.id] || "")
      .split(/[,，\s]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    const ws = await api.createDraftFromDevAsset(props.projectId, asset.id, {
      kind: asset.kind,
      slug: asset.slug,
      name: asset.name,
      description: asset.description,
      tags: parsedTags.length ? parsedTags : asset.tags,
      body: asset.body,
      eval_cases: asset.eval_cases,
    });
    syncFromWorkspace(ws);
    notice.value = `已保存为平台资源草稿「${asset.name}」，可前往运行自动测试并发布`;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    creatingDraftId.value = null;
  }
}

function goResourceDetail(resourceId: string) {
  void router.push(`/resources/${resourceId}`);
}

async function sendChat() {
  const msg = chatInput.value.trim();
  if (!msg) return;
  error.value = "";
  chatting.value = true;
  try {
    const ws = await api.chatDevAssistant(props.projectId, { message: msg });
    syncFromWorkspace(ws);
    chatInput.value = "";
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    chatting.value = false;
  }
}

watch(
  () => props.projectId,
  () => {
    editingTaskId.value = null;
    openBriefTaskId.value = null;
    void loadWorkspace();
  },
);

onMounted(() => void loadWorkspace());
</script>

<template>
  <div class="dev-wb">
    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="notice" class="notice">{{ notice }}</p>

    <div v-if="loading && !workspace" class="card muted">加载开发工作台…</div>

    <template v-else-if="workspace">
      <!-- Top focused tab bar + progress summary + side chat toggle -->
      <div class="wb-bar card">
        <div class="step-tabs">
          <button
            type="button"
            :class="['step-tab', activeTab === 'tasks' ? 'active' : '']"
            @click="activeTab = 'tasks'"
          >
            <span class="num">1</span>
            进度对照表
            <span v-if="tasks.length" class="mini-pill">
              {{ workspace.progress_stats.done }}/{{ tasks.length }}
            </span>
          </button>
          <button
            type="button"
            :class="['step-tab', activeTab === 'assets' ? 'active' : '']"
            @click="activeTab = 'assets'"
          >
            <span class="num">2</span>
            经验提炼
            <span v-if="assetCards.length" class="mini-pill">{{ assetCards.length }}</span>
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
        <!-- Main focused area -->
        <div class="wb-main">
          <!-- TAB 1: Editable Progress Table & Per-Task Agent Briefs -->
          <div v-if="activeTab === 'tasks'" class="card panel">
            <div class="top-action-row">
              <div class="upstream-chips">
                <span :class="['src-chip', workspace.upstream_requirement.source !== 'none' ? 'ok' : '']">
                  需求：{{
                    workspace.upstream_requirement.source === "confirmed"
                      ? `已定稿 v${workspace.upstream_requirement.version_no}`
                      : workspace.upstream_requirement.source === "draft"
                        ? `草稿 v${workspace.upstream_requirement.version_no}`
                        : "未填写"
                  }}
                </span>
                <span :class="['src-chip', workspace.upstream_design.source !== 'none' ? 'ok' : '']">
                  设计：{{
                    workspace.upstream_design.source === "confirmed"
                      ? `已定稿 v${workspace.upstream_design.version_no}`
                      : workspace.upstream_design.source === "draft"
                        ? `草稿 v${workspace.upstream_design.version_no}`
                        : "未填写"
                  }}
                </span>
              </div>

              <div class="row" style="gap: 8px; flex-wrap: wrap">
                <button
                  v-if="canEdit"
                  class="primary"
                  :disabled="planning || !workspace.llm_available"
                  @click="runGeneratePlan"
                >
                  {{ planning ? "拆解中…" : tasks.length ? "重新拆解任务" : "AI 拆解开发任务" }}
                </button>
                <button v-if="canEdit" type="button" @click="addManualTask">+ 新增任务</button>
                <button v-if="tasks.length" type="button" @click="exportChecklistMarkdown">
                  导出进度表 .md
                </button>
              </div>
            </div>

            <!-- Collapsible override / stage-3 resource context -->
            <details class="ref-drawer" :open="!hasUpstreamContext && !tasks.length">
              <summary>
                <span>补充开发目标 / 注入外部 Agent 的阶段规范（已选 {{ selectedResourceIds.length }} 项）</span>
              </summary>
              <div class="ref-body">
                <div class="row between" style="margin-bottom: 6px">
                  <span class="small muted">补充说明（可选，跳过前两阶段时直接在此粘贴或导入文档）</span>
                  <label v-if="canEdit" class="file-btn">
                    <input type="file" multiple accept=".md,.txt,.docx" @change="handleFileUpload" />
                    {{ uploadingFile ? "解析中…" : "+ 导入文档" }}
                  </label>
                </div>
                <textarea
                  v-model="contextOverride"
                  rows="3"
                  placeholder="补充本次开发目标、仓库现状约束或拆分要求…"
                  :disabled="!canEdit"
                ></textarea>

                <div v-if="attachments.length" class="chip-row">
                  <span v-for="(att, idx) in attachments" :key="att.filename + idx" class="att-chip">
                    {{ att.filename }}
                    <button v-if="canEdit" type="button" class="x-btn" @click="removeAttachment(idx)">×</button>
                  </span>
                </div>

                <div v-if="workspace.available_stage_resources.length" style="margin-top: 8px">
                  <div class="small muted" style="margin-bottom: 4px">
                    生成外部 Agent 指令时自动融合以下阶段 3 规范资源：
                  </div>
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
                        @change="toggleResource(r.resource_id)"
                      />
                      <span class="kind-pill">{{ r.kind }}</span>
                      <span>{{ r.name }}</span>
                    </label>
                  </div>
                </div>

                <input
                  v-if="canEdit"
                  v-model="planExtraInstruction"
                  placeholder="拆解额外要求（可选，如：按前后端拆分、每项控制在半天内）"
                  style="margin-top: 8px"
                />
              </div>
            </details>

            <!-- Progress overview bar & filter -->
            <template v-if="tasks.length">
              <div class="progress-block">
                <div class="progress-head">
                  <span class="small">
                    完成进度 <strong>{{ progressPct }}%</strong>（已完成 {{ workspace.progress_stats.done }} · 进行中
                    {{ workspace.progress_stats.in_progress }} · 待开始 {{ workspace.progress_stats.todo }}）
                  </span>
                  <button
                    v-if="canEdit"
                    type="button"
                    class="small-btn"
                    :disabled="savingTasks"
                    @click="persistTasks(false)"
                  >
                    {{ savingTasks ? "保存中…" : "保存进度表" }}
                  </button>
                </div>
                <div class="progress-track">
                  <div class="progress-fill" :style="{ width: `${progressPct}%` }"></div>
                </div>
                <p v-if="workspace.session.plan_summary" class="plan-summary">
                  {{ workspace.session.plan_summary }}
                </p>
              </div>

              <div class="filter-row">
                <button
                  type="button"
                  :class="['filter-pill', statusFilter === 'all' ? 'active' : '']"
                  @click="statusFilter = 'all'"
                >
                  全部 ({{ tasks.length }})
                </button>
                <button
                  v-for="st in (['todo', 'in_progress', 'done', 'skipped'] as DevTaskStatus[])"
                  :key="st"
                  type="button"
                  :class="['filter-pill', statusFilter === st ? 'active' : '']"
                  @click="statusFilter = st"
                >
                  {{ statusLabels[st] }} ({{ tasks.filter((t) => t.status === st).length }})
                </button>
              </div>

              <!-- Task list -->
              <div class="task-list">
                <div
                  v-for="task in filteredTasks"
                  :key="task.id"
                  :class="['task-card', `st-${task.status}`]"
                >
                  <div class="task-top">
                    <div class="task-left">
                      <select
                        v-model="task.status"
                        class="status-select"
                        :disabled="!canEdit"
                        @change="persistTasks(true)"
                      >
                        <option value="todo">待开始</option>
                        <option value="in_progress">进行中</option>
                        <option value="done">已完成</option>
                        <option value="skipped">已跳过</option>
                      </select>
                      <span :class="['prio-pill', `prio-${task.priority.toLowerCase()}`]">{{ task.priority }}</span>
                      <span class="mod-pill">{{ task.module }}</span>
                      <strong class="task-title">{{ task.title }}</strong>
                    </div>

                    <div class="task-actions">
                      <button
                        type="button"
                        :class="['small-btn', task.agent_brief ? 'brief-ready' : 'primary']"
                        :disabled="briefLoadingId === task.id"
                        @click="openOrGenerateBrief(task, false)"
                      >
                        {{
                          briefLoadingId === task.id
                            ? "生成中…"
                            : task.agent_brief
                              ? openBriefTaskId === task.id
                                ? "收起指令"
                                : "查看 / 复制指令"
                              : "生成 Agent 指令"
                        }}
                      </button>
                      <button
                        v-if="canEdit"
                        type="button"
                        class="small-btn"
                        @click="editingTaskId = editingTaskId === task.id ? null : task.id"
                      >
                        {{ editingTaskId === task.id ? "完成" : "编辑" }}
                      </button>
                      <button v-if="canEdit" type="button" class="icon-btn" title="上移" @click="moveTask(task.id, -1)">
                        ↑
                      </button>
                      <button v-if="canEdit" type="button" class="icon-btn" title="下移" @click="moveTask(task.id, 1)">
                        ↓
                      </button>
                      <button v-if="canEdit" type="button" class="icon-btn danger-txt" title="删除" @click="deleteTask(task.id)">
                        ×
                      </button>
                    </div>
                  </div>

                  <!-- Inline editor when editing -->
                  <div v-if="editingTaskId === task.id" class="task-editor">
                    <div class="edit-grid">
                      <input v-model="task.module" placeholder="所属模块" />
                      <input v-model="task.title" placeholder="任务标题" />
                      <select v-model="task.priority">
                        <option value="P0">P0</option>
                        <option value="P1">P1</option>
                        <option value="P2">P2</option>
                      </select>
                    </div>
                    <input v-model="task.description" placeholder="具体实现内容与边界" />
                    <div class="edit-grid-2">
                      <input v-model="task.design_ref" placeholder="关联需求/设计章节" />
                      <input v-model="task.dod" placeholder="完成定义（DoD）" />
                    </div>
                    <div class="row" style="justify-content: flex-end">
                      <button type="button" class="primary small-btn" @click="editingTaskId = null; persistTasks(false)">
                        保存任务改动
                      </button>
                    </div>
                  </div>

                  <!-- Read view -->
                  <div v-else class="task-meta">
                    <div v-if="task.description" class="task-desc">{{ task.description }}</div>
                    <div class="meta-line">
                      <span v-if="task.design_ref"><strong>关联设计：</strong>{{ task.design_ref }}</span>
                      <span v-if="task.dod"><strong>验收标准：</strong>{{ task.dod }}</span>
                    </div>
                  </div>

                  <!-- Developer notes / pitfall input -->
                  <div class="note-row">
                    <input
                      v-model="task.notes"
                      class="note-input"
                      placeholder="随手记录开发备注、方案微调或踩坑点（自动流转阶段 4 并用于经验提炼）…"
                      :disabled="!canEdit"
                      @blur="persistTasks(true)"
                    />
                  </div>

                  <!-- Per-task External Agent Brief Drawer -->
                  <div v-if="openBriefTaskId === task.id" class="brief-box">
                    <div class="brief-head">
                      <span class="small">
                        <strong>外部 Agent 执行指令</strong>
                        <span v-if="task.agent_brief_updated_at" class="muted">
                          · 更新于 {{ formatDateTime(task.agent_brief_updated_at) }}
                        </span>
                      </span>
                      <div class="row" style="gap: 6px">
                        <button
                          type="button"
                          class="primary small-btn"
                          :disabled="!task.agent_brief"
                          @click="copyBrief(task)"
                        >
                          {{ copiedTaskId === task.id ? "已复制 ✓" : "一键复制给外部 Agent" }}
                        </button>
                        <button
                          v-if="canEdit"
                          type="button"
                          class="small-btn"
                          :disabled="savingTasks"
                          @click="persistTasks(false)"
                        >
                          保存微调
                        </button>
                        <button
                          v-if="canEdit"
                          type="button"
                          class="small-btn"
                          :disabled="briefLoadingId === task.id"
                          @click="openOrGenerateBrief(task, true)"
                        >
                          重新生成
                        </button>
                      </div>
                    </div>
                    <div v-if="briefLoadingId === task.id" class="muted small" style="padding: 12px 0">
                      正在从需求、系统设计与阶段 3 规范中裁剪本任务指令…
                    </div>
                    <textarea
                      v-else
                      v-model="task.agent_brief"
                      rows="10"
                      class="brief-textarea"
                      :disabled="!canEdit"
                    ></textarea>
                  </div>
                </div>
              </div>
            </template>

            <div v-else class="empty-box muted">
              点击上方「AI 拆解开发任务」按需求与系统设计生成进度对照表，或点「+ 新增任务」手动建立。
            </div>
          </div>

          <!-- TAB 2: Reusable Asset Extraction -->
          <div v-else class="card panel">
            <div class="extract-top">
              <div class="small muted">
                已收集本阶段上下文：<strong>{{ notesCount }}</strong> 条任务备注 ·
                <strong>{{ workspace.messages.length }}</strong> 条侧边对话
              </div>
              <button
                v-if="canEdit"
                class="primary"
                :disabled="extracting || !workspace.llm_available"
                @click="runExtractAssets"
              >
                {{ extracting ? "提炼中…" : assetCards.length ? "重新提炼资产" : "AI 提炼可复用资产" }}
              </button>
            </div>

            <textarea
              v-model="extraNotes"
              rows="4"
              placeholder="补充开发踩坑记录、通用排查经验或调通的高效 Prompt（可选，将连同任务备注与侧边对话一起提炼）…"
              :disabled="!canEdit"
              style="margin-bottom: 12px"
            ></textarea>

            <div v-if="assetCards.length" class="asset-list">
              <div v-for="asset in assetCards" :key="asset.id" class="asset-card">
                <div class="asset-head">
                  <div class="row" style="gap: 8px; flex-wrap: wrap">
                    <select v-model="asset.kind" class="kind-select" :disabled="!canEdit || !!asset.created_resource_id">
                      <option value="skill">Skill 规范</option>
                      <option value="prompt">Prompt 提示词</option>
                      <option value="tool">Tool 脚本</option>
                    </select>
                    <input
                      v-model="asset.name"
                      class="asset-name-input"
                      :disabled="!canEdit || !!asset.created_resource_id"
                    />
                  </div>
                  <div class="row" style="gap: 8px">
                    <button
                      v-if="asset.created_resource_id"
                      type="button"
                      class="primary small-btn"
                      @click="goResourceDetail(asset.created_resource_id)"
                    >
                      已建草稿 · 去跑自动测试与发布 →
                    </button>
                    <button
                      v-else-if="canEdit"
                      type="button"
                      class="primary small-btn"
                      :disabled="creatingDraftId === asset.id || !workspace.draft_commit_available"
                      @click="createResourceDraft(asset)"
                    >
                      {{ creatingDraftId === asset.id ? "入库中…" : "保存为资源草稿" }}
                    </button>
                  </div>
                </div>

                <div v-if="asset.source_rationale" class="small muted" style="margin: 6px 0">
                  复用价值：{{ asset.source_rationale }}
                </div>

                <div class="edit-grid-2" style="margin-bottom: 8px">
                  <input
                    v-model="asset.slug"
                    placeholder="slug（英文连字符）"
                    :disabled="!canEdit || !!asset.created_resource_id"
                  />
                  <input
                    v-model="assetTagsText[asset.id]"
                    placeholder="标签（逗号分隔）"
                    :disabled="!canEdit || !!asset.created_resource_id"
                  />
                </div>
                <input
                  v-model="asset.description"
                  placeholder="一句话描述适用场景"
                  style="margin-bottom: 8px"
                  :disabled="!canEdit || !!asset.created_resource_id"
                />
                <textarea
                  v-model="asset.body"
                  rows="8"
                  class="brief-textarea"
                  :disabled="!canEdit || !!asset.created_resource_id"
                ></textarea>
              </div>
            </div>

            <div v-else class="empty-box muted">
              填写任务备注、与侧边 AI 讨论排障或在上方贴入踩坑经验后，点击「AI 提炼可复用资产」，一键转化为平台资源草稿。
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
              可随时结合需求、系统设计与当前进度表讨论实现难点或方案微调。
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
            </div>
          </div>
          <div class="chat-input-box">
            <textarea
              v-model="chatInput"
              rows="2"
              placeholder="输入开发问题、报错思路或方案微调（Ctrl+Enter 发送）…"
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
.dev-wb {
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
.top-action-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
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
.ref-drawer {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  padding: 8px 12px;
  margin-bottom: 14px;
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
.file-btn {
  display: inline-flex;
  align-items: center;
  padding: 4px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--surface-1);
  font-size: 12px;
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
  background: var(--surface-1);
  border: 1px solid var(--border-subtle);
  font-size: 12px;
}
.res-list {
  display: flex;
  gap: 10px;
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
.progress-block {
  margin-bottom: 12px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
}
.progress-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.progress-track {
  height: 7px;
  border-radius: 999px;
  background: var(--surface-1);
  border: 1px solid var(--border-subtle);
  overflow: hidden;
}
.progress-fill {
  height: 100%;
  background: var(--ok);
  transition: width 0.25s ease;
}
.plan-summary {
  margin: 8px 0 0;
  font-size: 13px;
  color: var(--text-2);
}
.filter-row {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.filter-pill {
  padding: 4px 10px;
  font-size: 12px;
  border-radius: 999px;
  background: var(--surface-2);
  color: var(--text-2);
}
.filter-pill.active {
  background: var(--accent-soft);
  border-color: var(--accent);
  color: var(--accent);
  font-weight: 600;
}
.task-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.task-card {
  border: 1px solid var(--border-subtle);
  border-left: 3px solid var(--border-strong);
  border-radius: var(--radius-sm);
  padding: 12px 14px;
  background: var(--surface-1);
}
.task-card.st-done {
  border-left-color: var(--ok);
  background: var(--surface-2);
}
.task-card.st-in_progress {
  border-left-color: var(--accent);
}
.task-card.st-skipped {
  opacity: 0.72;
}
.task-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.task-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  flex: 1;
  min-width: 240px;
}
.status-select {
  width: auto;
  padding: 3px 8px;
  font-size: 12px;
}
.prio-pill {
  font-size: 11px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
}
.prio-p0 {
  background: var(--danger-soft);
  color: var(--danger);
}
.prio-p1 {
  background: var(--warn-soft);
  color: var(--warn);
}
.prio-p2 {
  background: var(--surface-2);
  color: var(--text-2);
}
.mod-pill {
  font-size: 11.5px;
  padding: 1px 8px;
  border-radius: 999px;
  background: var(--surface-2);
  color: var(--text-2);
  border: 1px solid var(--border-subtle);
}
.task-title {
  font-size: 14px;
  color: var(--text-1);
}
.task-actions {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.brief-ready {
  background: var(--accent-soft);
  border-color: var(--accent);
  color: var(--accent);
}
.small-btn {
  padding: 4px 10px;
  font-size: 12px;
  white-space: nowrap;
}
.icon-btn {
  padding: 3px 7px;
  font-size: 12px;
  line-height: 1.2;
}
.danger-txt {
  color: var(--danger);
}
.task-meta {
  margin-top: 8px;
  font-size: 13px;
  color: var(--text-2);
}
.task-desc {
  margin-bottom: 4px;
}
.meta-line {
  display: flex;
  gap: 16px;
  flex-wrap: wrap;
  font-size: 12.5px;
}
.task-editor {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 10px;
  padding: 10px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}
.edit-grid {
  display: grid;
  grid-template-columns: 160px minmax(0, 1fr) 90px;
  gap: 8px;
}
.edit-grid-2 {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 8px;
}
.note-row {
  margin-top: 8px;
}
.note-input {
  width: 100%;
  font-size: 12.5px;
  padding: 6px 10px;
  background: var(--surface-2);
}
.brief-box {
  margin-top: 10px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--accent);
  background: var(--surface-2);
}
.brief-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 8px;
}
.brief-textarea {
  width: 100%;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  font-size: 12.5px;
  line-height: 1.55;
  background: var(--surface-1);
}
.extract-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.asset-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.asset-card {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 12px 14px;
  background: var(--surface-2);
}
.asset-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.kind-select {
  width: auto;
  font-size: 12.5px;
}
.asset-name-input {
  min-width: 220px;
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
