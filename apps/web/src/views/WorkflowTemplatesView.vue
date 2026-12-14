<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { api } from "../api/client";
import type { ResourceSummary, StageDepositedResource, WorkflowTemplateItem } from "../api/types";
import { useCapabilities } from "../composables/useCapabilities";

const router = useRouter();
const { can } = useCapabilities();

const templates = ref<WorkflowTemplateItem[]>([]);
const selected = ref<WorkflowTemplateItem | null>(null);
const selectedStageId = ref<string>("");
const stageResources = ref<StageDepositedResource[]>([]);
const publishedResources = ref<ResourceSummary[]>([]);

const loading = ref(false);
const error = ref("");
const notice = ref("");

// Self-service template builder state
const showCreator = ref(false);
const newName = ref("");
const newDescription = ref("");
const newStages = ref<{ title: string; description: string }[]>([
  { title: "需求分析与验收定义", description: "拆解业务需求、边界条件与验收标准" },
  { title: "架构与接口设计", description: "确认数据模型、API 契约与技术选型" },
  { title: "编码与单测实现", description: "按规范编码并补充单元测试" },
  { title: "代码审查与上线检查", description: "安全、性能与可维护性复核" },
]);

// Quick bind existing published resource to stage
const bindResourceId = ref("");
const bindNote = ref("");

const currentStage = computed(
  () => selected.value?.stages.find((s) => s.stage_id === selectedStageId.value) ?? null,
);

async function loadAll() {
  loading.value = true;
  error.value = "";
  try {
    const [tplRes, resList] = await Promise.all([
      api.listWorkflowTemplates(),
      api.listResources({ status: "published", limit: "100" }),
    ]);
    templates.value = tplRes.items;
    publishedResources.value = resList.items;
    if (selected.value) {
      const stillExists = tplRes.items.find((t) => t.template_id === selected.value?.template_id);
      if (stillExists) {
        await selectTemplate(stillExists.template_id);
        return;
      }
    }
    if (tplRes.items.length > 0) {
      await selectTemplate(tplRes.items[0].template_id);
    } else {
      selected.value = null;
      stageResources.value = [];
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
}

async function selectTemplate(templateId: string) {
  error.value = "";
  try {
    const detail = await api.getWorkflowTemplate(templateId);
    selected.value = detail;
    if (detail.stages.length > 0) {
      const keep = detail.stages.find((s) => s.stage_id === selectedStageId.value);
      const targetStage = keep ?? detail.stages[0];
      selectedStageId.value = targetStage.stage_id;
      stageResources.value = targetStage.resources ?? [];
    } else {
      selectedStageId.value = "";
      stageResources.value = [];
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function selectStage(stageId: string) {
  selectedStageId.value = stageId;
  if (!selected.value) return;
  try {
    const res = await api.listStageResources(selected.value.template_id, stageId);
    stageResources.value = res.items;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

function addDraftStage() {
  newStages.value.push({ title: `阶段 ${newStages.value.length + 1}`, description: "" });
}

function removeDraftStage(idx: number) {
  if (newStages.value.length <= 1) return;
  newStages.value.splice(idx, 1);
}

function moveDraftStage(idx: number, delta: number) {
  const target = idx + delta;
  if (target < 0 || target >= newStages.value.length) return;
  const copy = [...newStages.value];
  const [item] = copy.splice(idx, 1);
  copy.splice(target, 0, item);
  newStages.value = copy;
}

async function createTemplate() {
  error.value = "";
  notice.value = "";
  const validStages = newStages.value.filter((s) => s.title.trim().length > 0);
  if (!newName.value.trim() || validStages.length === 0) {
    error.value = "请填写工作流模板名称，并至少定义一个阶段。";
    return;
  }
  try {
    const created = await api.createWorkflowTemplate({
      name: newName.value.trim(),
      description: newDescription.value.trim(),
      stages: validStages.map((s) => ({
        title: s.title.trim(),
        description: s.description.trim(),
      })),
    });
    notice.value = `已创建工作流模板「${created.name}」（共 ${created.stages.length} 个阶段）。`;
    showCreator.value = false;
    newName.value = "";
    newDescription.value = "";
    await loadAll();
    await selectTemplate(created.template_id);
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function bindResource() {
  if (!selected.value || !selectedStageId.value || !bindResourceId.value) return;
  error.value = "";
  notice.value = "";
  try {
    await api.bindStageResource(selected.value.template_id, selectedStageId.value, {
      resource_id: bindResourceId.value,
      note: bindNote.value.trim(),
    });
    notice.value = "已将已发布资源沉淀挂载到当前阶段。";
    bindResourceId.value = "";
    bindNote.value = "";
    await selectStage(selectedStageId.value);
    await loadAll();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function unbindResource(resourceId: string) {
  if (!selected.value || !selectedStageId.value) return;
  try {
    await api.unbindStageResource(selected.value.template_id, selectedStageId.value, resourceId);
    await selectStage(selectedStageId.value);
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

function startProjectWithTemplate() {
  if (!selected.value) return;
  void router.push({ path: "/projects", query: { template_id: selected.value.template_id } });
}

onMounted(() => void loadAll());
</script>

<template>
  <div>
    <div class="row" style="justify-content: space-between; align-items: center; margin-bottom: 12px; flex-wrap: wrap; gap: 8px">
      <div>
        <h2 style="margin: 0">工作流模板与阶段资产池</h2>
        <p class="muted small" style="margin: 4px 0 0">
          自由定义研发工作流的各个标准阶段；项目推进过程中沉淀的好用资源会自动汇聚到对应阶段，供后续同类项目复用。
        </p>
      </div>
      <div class="row" style="gap: 8px">
        <button v-if="can('workflow:manage')" class="primary" @click="showCreator = !showCreator">
          {{ showCreator ? "取消新建" : "+ 自建工作流模板" }}
        </button>
        <button v-if="selected" @click="startProjectWithTemplate">用当前模板启动新项目 →</button>
      </div>
    </div>

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="notice" class="notice">{{ notice }}</p>

    <!-- Self-service template creator -->
    <div v-if="showCreator" class="card" style="margin-bottom: 14px">
      <h3>新建自定义工作流模板</h3>
      <div class="grid-2">
        <div>
          <label>模板名称</label>
          <input v-model="newName" placeholder="例如：后端微服务功能研发 / 前端性能治理" />
        </div>
        <div>
          <label>模板说明</label>
          <input v-model="newDescription" placeholder="描述适用哪类工程任务" />
        </div>
      </div>

      <div style="margin-top: 12px">
        <div class="row" style="justify-content: space-between; align-items: center">
          <label>自定义工作阶段（按执行顺序）</label>
          <button type="button" @click="addDraftStage">+ 添加阶段</button>
        </div>
        <div v-for="(st, idx) in newStages" :key="idx" class="stage-edit-row">
          <span class="stage-num">{{ idx + 1 }}</span>
          <input v-model="st.title" placeholder="阶段名称" style="flex: 1" />
          <input v-model="st.description" placeholder="阶段目标与产出说明" style="flex: 2" />
          <button type="button" :disabled="idx === 0" @click="moveDraftStage(idx, -1)">↑</button>
          <button type="button" :disabled="idx === newStages.length - 1" @click="moveDraftStage(idx, 1)">↓</button>
          <button type="button" :disabled="newStages.length <= 1" @click="removeDraftStage(idx)">删</button>
        </div>
      </div>

      <div class="row" style="margin-top: 12px; gap: 8px">
        <button class="primary" @click="createTemplate">保存工作流模板</button>
        <button @click="showCreator = false">取消</button>
      </div>
    </div>

    <div class="layout">
      <!-- Left: Template list -->
      <div class="card">
        <h3>模板列表（{{ templates.length }}）</h3>
        <p v-if="loading" class="muted small">加载中...</p>
        <p v-else-if="templates.length === 0" class="muted small">
          还没有工作流模板，点击右上角「+ 自建工作流模板」创建第一个吧。
        </p>
        <div
          v-for="tpl in templates"
          :key="tpl.template_id"
          :class="['tpl-item', selected?.template_id === tpl.template_id ? 'active' : '']"
          @click="selectTemplate(tpl.template_id)"
        >
          <strong>{{ tpl.name }}</strong>
          <p class="muted small" style="margin: 4px 0">{{ tpl.description }}</p>
          <span class="muted small">{{ tpl.stages.length }} 个阶段 · 创建人 {{ tpl.created_by }}</span>
        </div>
      </div>

      <!-- Right: Stages & deposited resources -->
      <div class="card" v-if="selected">
        <div class="row" style="justify-content: space-between; align-items: center">
          <div>
            <h3 style="margin: 0">{{ selected.name }}</h3>
            <p class="muted small" style="margin: 4px 0">{{ selected.description }}</p>
          </div>
          <span class="muted small">Slug: {{ selected.slug }}</span>
        </div>

        <!-- Stage stepper -->
        <div class="stage-bar">
          <button
            v-for="st in selected.stages"
            :key="st.stage_id"
            :class="['stage-tab', selectedStageId === st.stage_id ? 'active' : '']"
            @click="selectStage(st.stage_id)"
          >
            <span>{{ st.ordinal }}. {{ st.title }}</span>
            <span class="count-badge">{{ st.resource_count ?? 0 }}</span>
          </button>
        </div>

        <div v-if="currentStage" style="margin-top: 14px">
          <h4 style="margin: 0 0 4px">阶段 {{ currentStage.ordinal }}：{{ currentStage.title }}</h4>
          <p class="muted small" style="margin: 0 0 12px">{{ currentStage.description || "暂无阶段说明" }}</p>

          <!-- Deposited resources -->
          <div v-if="stageResources.length === 0" class="muted small" style="padding: 12px 0">
            该阶段尚未沉淀资源。可以在项目推进中沉淀，或直接从下方选择已通过实测发布的资源挂载到此阶段。
          </div>
          <div v-for="res in stageResources" :key="res.binding_id" class="res-card">
            <div class="row" style="justify-content: space-between; align-items: flex-start; gap: 8px">
              <div>
                <span class="kind-pill">{{ res.kind }}</span>
                <router-link :to="`/resources/${res.resource_id}`" class="res-link">
                  <strong>{{ res.name }}</strong>
                </router-link>
                <span class="muted small"> v{{ res.version }}</span>
              </div>
              <div class="row" style="gap: 6px; align-items: center">
                <span v-if="res.verification_passed" class="score-pill">实测 {{ res.verification_score }} 分</span>
                <span class="reuse-pill">已复用 {{ res.reuse_count }} 次</span>
                <button v-if="can('workflow:manage')" class="small-btn" @click="unbindResource(res.resource_id)">
                  移出
                </button>
              </div>
            </div>
            <p class="small" style="margin: 6px 0">{{ res.description }}</p>
            <p class="muted small" style="margin: 0">
              <span v-if="res.source_project_name">沉淀自项目：<strong>{{ res.source_project_name }}</strong> · </span>
              <span v-if="res.note">备注：{{ res.note }} · </span>
              挂载人：{{ res.bound_by }}
            </p>
          </div>

          <!-- Quick bind form -->
          <div v-if="can('workflow:manage')" class="bind-box">
            <h4 style="margin: 0 0 8px">将已发布资源挂载到本阶段</h4>
            <div class="row" style="gap: 8px; flex-wrap: wrap">
              <select v-model="bindResourceId" style="flex: 2; min-width: 220px">
                <option value="">选择已发布（published）资源...</option>
                <option v-for="r in publishedResources" :key="r.resource_id" :value="r.resource_id">
                  [{{ r.kind }}] {{ r.selected_version?.name ?? r.slug }} ({{ r.slug }})
                </option>
              </select>
              <input v-model="bindNote" placeholder="适用场景说明（可选）" style="flex: 2; min-width: 180px" />
              <button class="primary" :disabled="!bindResourceId" @click="bindResource">挂载到此阶段</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.layout {
  display: grid;
  grid-template-columns: 310px 1fr;
  gap: 16px;
  align-items: start;
}
.grid-2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}
.tpl-item {
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  border-radius: var(--radius-md);
  padding: 12px 14px;
  margin-bottom: 8px;
  cursor: pointer;
  transition: border-color 120ms ease, background 120ms ease;
}
.tpl-item:hover {
  border-color: var(--border-strong);
  background: var(--surface-3);
}
.tpl-item.active {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.stage-edit-row {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-top: 8px;
}
.stage-num {
  width: 24px;
  height: 24px;
  border-radius: 999px;
  background: var(--surface-3);
  color: var(--accent-text);
  font-size: 12px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.stage-bar {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 14px;
  padding-bottom: 12px;
  border-bottom: 1px solid var(--border-subtle);
}
.stage-tab {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 7px 13px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  color: var(--text-2);
  cursor: pointer;
}
.stage-tab:hover {
  border-color: var(--border-strong);
  color: var(--text-1);
}
.stage-tab.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent-text);
  font-weight: 600;
}
.count-badge {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.08);
  font-family: var(--font-mono);
}
.res-card {
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  border-radius: var(--radius-md);
  padding: 12px 14px;
  margin-bottom: 10px;
  transition: border-color 120ms ease;
}
.res-card:hover {
  border-color: var(--border-strong);
}
.res-link {
  color: var(--accent-text);
  text-decoration: none;
  margin-left: 6px;
}
.res-link:hover {
  text-decoration: underline;
}
.kind-pill,
.score-pill,
.reuse-pill {
  font-size: 11px;
  font-weight: 500;
  padding: 2px 8px;
  border-radius: 999px;
}
.kind-pill {
  background: var(--surface-3);
  color: var(--text-2);
  border: 1px solid var(--border-strong);
}
.score-pill {
  background: var(--ok-soft);
  color: var(--ok);
  border: 1px solid rgba(74, 222, 128, 0.35);
}
.reuse-pill {
  background: var(--info-soft);
  color: var(--info);
  border: 1px solid rgba(96, 165, 250, 0.35);
}
.bind-box {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid var(--border-subtle);
}
.small-btn {
  font-size: 11.5px;
  padding: 3px 9px;
}
.notice {
  color: var(--ok);
  background: var(--ok-soft);
  border: 1px solid rgba(74, 222, 128, 0.35);
  padding: 8px 12px;
  border-radius: var(--radius-md);
  font-size: 13px;
}
.small {
  font-size: 12.5px;
}
@media (max-width: 860px) {
  .layout,
  .grid-2 {
    grid-template-columns: 1fr;
  }
}
</style>
