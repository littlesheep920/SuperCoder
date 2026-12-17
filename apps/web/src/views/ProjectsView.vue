<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api } from "../api/client";
import type {
  ProjectInstanceItem,
  ResourceSummary,
  StageDepositedResource,
  StageSearchHit,
  WorkflowTemplateItem,
} from "../api/types";
import { useCapabilities } from "../composables/useCapabilities";

const route = useRoute();
const router = useRouter();
const { can } = useCapabilities();

const templates = ref<WorkflowTemplateItem[]>([]);
const builtinTemplateId = ref<string>("");
const projects = ref<ProjectInstanceItem[]>([]);
const scopeFilter = ref<"all" | "builtin" | "custom">("all");
const showArchived = ref(false);
const confirmDeleteId = ref<string | null>(null);
const deleting = ref(false);
const selectedProject = ref<ProjectInstanceItem | null>(null);
const stagePool = ref<StageDepositedResource[]>([]);
const publishedResources = ref<ResourceSummary[]>([]);

// Create project form
const showCreate = ref(false);
const formTemplateId = ref("");
const formName = ref("");
const formDescription = ref("");

// Stage-priority search inside current stage
const searchQuery = ref("");
const strictStage = ref(false);
const verifiedOnly = ref(false);
const searching = ref(false);
const searchHits = ref<StageSearchHit[]>([]);
const searchDegraded = ref<string[]>([]);

// Deposit a published resource into current stage
const depositResourceId = ref("");
const depositNote = ref("");

const error = ref("");
const notice = ref("");

const activeStages = computed(() => selectedProject.value?.template?.stages ?? []);
const currentStage = computed(
  () => activeStages.value.find((s) => s.stage_id === selectedProject.value?.current_stage_id) ?? activeStages.value[0] ?? null,
);

function isBuiltinProject(p: ProjectInstanceItem | null | undefined): boolean {
  if (!p) return false;
  if (builtinTemplateId.value && p.template_id === builtinTemplateId.value) return true;
  return p.template?.category === "builtin_fixed" || p.template_name === "标准研发流程";
}

const visibleProjects = computed(() =>
  showArchived.value ? projects.value : projects.value.filter((p) => p.status !== "archived"),
);

const archivedCount = computed(() => projects.value.filter((p) => p.status === "archived").length);

const filteredProjects = computed(() => {
  if (scopeFilter.value === "builtin") return visibleProjects.value.filter((p) => isBuiltinProject(p));
  if (scopeFilter.value === "custom") return visibleProjects.value.filter((p) => !isBuiltinProject(p));
  return visibleProjects.value;
});

const builtinCount = computed(() => visibleProjects.value.filter((p) => isBuiltinProject(p)).length);
const customCount = computed(() => visibleProjects.value.filter((p) => !isBuiltinProject(p)).length);

function goStandardFlow(projectId: string) {
  void router.push({ path: "/standard-flow", query: { project_id: projectId } });
}

async function loadAll() {
  error.value = "";
  try {
    const [builtinRes, tplRes, projRes, resRes] = await Promise.all([
      api.listWorkflowTemplates({ category: "builtin_fixed" }),
      api.listWorkflowTemplates(),
      api.listProjects({ scope: "all" }),
      api.listResources({ status: "published", limit: "100" }),
    ]);
    const builtinTpl = builtinRes.items[0] ?? null;
    builtinTemplateId.value = builtinTpl?.template_id ?? "";
    templates.value = builtinTpl
      ? [builtinTpl, ...tplRes.items.filter((t) => t.template_id !== builtinTpl.template_id)]
      : tplRes.items;
    projects.value = projRes.items;
    publishedResources.value = resRes.items;

    const queryTpl = typeof route.query.template_id === "string" ? route.query.template_id : "";
    if (queryTpl) {
      formTemplateId.value = queryTpl;
      showCreate.value = true;
    } else if (!formTemplateId.value && templates.value.length) {
      formTemplateId.value = templates.value[0].template_id;
    }

    if (selectedProject.value) {
      const exists = projRes.items.find((p) => p.project_id === selectedProject.value?.project_id);
      if (exists) {
        await openProject(exists.project_id);
        return;
      }
    }
    if (filteredProjects.value.length) {
      await openProject(filteredProjects.value[0].project_id);
    } else if (projRes.items.length) {
      await openProject(projRes.items[0].project_id);
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function openProject(projectId: string) {
  error.value = "";
  try {
    selectedProject.value = await api.getProject(projectId);
    await loadCurrentStageResources();
    await runStageSearch();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function loadCurrentStageResources() {
  if (!selectedProject.value || !currentStage.value) {
    stagePool.value = [];
    return;
  }
  const res = await api.listStageResources(
    selectedProject.value.template_id,
    currentStage.value.stage_id,
  );
  stagePool.value = res.items;
}

async function createProject() {
  error.value = "";
  notice.value = "";
  if (!formTemplateId.value || !formName.value.trim()) {
    error.value = "请选择工作流模板并填写项目名称。";
    return;
  }
  try {
    const created = await api.createProject({
      template_id: formTemplateId.value,
      name: formName.value.trim(),
      description: formDescription.value.trim(),
    });
    showCreate.value = false;
    formName.value = "";
    formDescription.value = "";
    notice.value = `已创建项目「${created.name}」。`;
    await loadAll();
    await openProject(created.project_id);
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function moveToStage(stageId: string) {
  if (!selectedProject.value) return;
  error.value = "";
  try {
    selectedProject.value = await api.advanceProjectStage(selectedProject.value.project_id, {
      current_stage_id: stageId,
    });
    await loadCurrentStageResources();
    await runStageSearch();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function runStageSearch() {
  if (!selectedProject.value || !currentStage.value) {
    searchHits.value = [];
    return;
  }
  searching.value = true;
  error.value = "";
  try {
    const res = await api.searchStageResources({
      query: searchQuery.value.trim() || currentStage.value.title,
      workflow_template_id: selectedProject.value.template_id,
      workflow_stage_id: currentStage.value.stage_id,
      verified_only: verifiedOnly.value,
      strict_stage: strictStage.value,
      stage_boost: true,
      limit: 12,
    });
    searchHits.value = res.items;
    searchDegraded.value = res.degraded;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    searching.value = false;
  }
}

async function exportAndUseResource(resourceId: string, versionId: string, name: string) {
  if (!selectedProject.value || !currentStage.value) return;
  error.value = "";
  notice.value = "";
  try {
    let exportedFile = "";
    try {
      const dl = await api.exportVersion(versionId, "claude-code");
      api.saveDownload(dl);
      exportedFile = dl.filename;
    } catch {
      // Some resource kinds may not have a zip export target; still record usage cleanly.
    }
    const ev = await api.recordStageReuse(
      selectedProject.value.project_id,
      currentStage.value.stage_id,
      { resource_id: resourceId, version_id: versionId, feedback: "adopted" },
    );
    notice.value = exportedFile
      ? `已导出「${name}」（${exportedFile}），并记录在「${currentStage.value.title}」阶段使用（累计已用 ${ev.resource_reuse_count} 次）。`
      : `已记录在「${currentStage.value.title}」阶段使用「${name}」（累计已用 ${ev.resource_reuse_count} 次）。`;
    await openProject(selectedProject.value.project_id);
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function depositToStage() {
  if (!selectedProject.value || !currentStage.value || !depositResourceId.value) return;
  error.value = "";
  notice.value = "";
  try {
    await api.bindStageResource(selectedProject.value.template_id, currentStage.value.stage_id, {
      resource_id: depositResourceId.value,
      source_project_id: selectedProject.value.project_id,
      note: depositNote.value.trim(),
    });
    notice.value = `已将资源添加到模板的「${currentStage.value.title}」阶段，后续同类项目到达本阶段即可直接搜到使用。`;
    depositResourceId.value = "";
    depositNote.value = "";
    await loadCurrentStageResources();
    await runStageSearch();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function toggleArchiveProject() {
  if (!selectedProject.value) return;
  error.value = "";
  notice.value = "";
  const nextStatus = selectedProject.value.status === "archived" ? "active" : "archived";
  try {
    selectedProject.value = await api.advanceProjectStage(selectedProject.value.project_id, {
      status: nextStatus,
    });
    notice.value = nextStatus === "archived" ? "项目已归档" : "项目已恢复为进行中";
    await loadAll();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function confirmAndDeleteProject(projectId: string) {
  error.value = "";
  notice.value = "";
  deleting.value = true;
  try {
    const targetName = selectedProject.value?.name ?? "";
    await api.deleteProject(projectId);
    confirmDeleteId.value = null;
    selectedProject.value = null;
    notice.value = `已删除项目「${targetName}」`;
    await loadAll();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    deleting.value = false;
  }
}

function goCreateNewAsset() {
  void router.push("/register/draft");
}

onMounted(() => void loadAll());
</script>

<template>
  <div>
    <div class="row" style="justify-content: space-between; align-items: center; margin-bottom: 12px; flex-wrap: wrap; gap: 8px">
      <div>
        <h2 style="margin: 0">项目管理</h2>
        <p class="muted small" style="margin: 4px 0 0">
          统一查看和管理全部项目（包含「标准研发流程」与自定义「工作流模板」项目），可切换阶段、复用资源或一键进入标准流程 AI 工作台。
        </p>
      </div>
      <button v-if="can('workflow:manage')" class="primary" @click="showCreate = !showCreate">
        {{ showCreate ? "取消" : "+ 新建项目" }}
      </button>
    </div>

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="notice" class="notice">{{ notice }}</p>

    <div v-if="showCreate" class="card" style="margin-bottom: 14px">
      <h3>基于工作流模板启动新项目</h3>
      <div class="grid-3">
        <div>
          <label>选择工作流模板</label>
          <select v-model="formTemplateId">
            <option v-for="tpl in templates" :key="tpl.template_id" :value="tpl.template_id">
              {{ tpl.name }}（{{ tpl.stages.length }} 阶段）
            </option>
          </select>
        </div>
        <div>
          <label>项目名称</label>
          <input v-model="formName" placeholder="例如：项目 B：订单中心重构" />
        </div>
        <div>
          <label>项目简介</label>
          <input v-model="formDescription" placeholder="简述项目背景" />
        </div>
      </div>
      <div class="row" style="margin-top: 10px; gap: 8px">
        <button class="primary" @click="createProject">创建并进入项目</button>
        <button @click="showCreate = false">取消</button>
      </div>
    </div>

    <div class="layout">
      <!-- Left: Project list -->
      <div class="card">
        <div class="row" style="justify-content: space-between; align-items: center; margin-bottom: 8px; gap: 6px; flex-wrap: wrap">
          <h3 style="margin: 0">全部项目（{{ filteredProjects.length }}）</h3>
          <label v-if="archivedCount > 0" class="muted small" style="display: inline-flex; align-items: center; gap: 4px">
            <input type="checkbox" v-model="showArchived" />
            含已归档 ({{ archivedCount }})
          </label>
        </div>
        <div class="scope-tabs">
          <button
            type="button"
            :class="['scope-pill', scopeFilter === 'all' ? 'active' : '']"
            @click="scopeFilter = 'all'"
          >
            全部 ({{ visibleProjects.length }})
          </button>
          <button
            type="button"
            :class="['scope-pill', scopeFilter === 'builtin' ? 'active' : '']"
            @click="scopeFilter = 'builtin'"
          >
            标准流程 ({{ builtinCount }})
          </button>
          <button
            type="button"
            :class="['scope-pill', scopeFilter === 'custom' ? 'active' : '']"
            @click="scopeFilter = 'custom'"
          >
            自定义 ({{ customCount }})
          </button>
        </div>
        <p v-if="filteredProjects.length === 0" class="muted small">
          当前分类下暂无项目，可点击右上角「+ 新建项目」。
        </p>
        <div
          v-for="p in filteredProjects"
          :key="p.project_id"
          :class="['proj-item', selectedProject?.project_id === p.project_id ? 'active' : '']"
          @click="openProject(p.project_id)"
        >
          <div class="row" style="justify-content: space-between; gap: 6px; align-items: flex-start">
            <strong style="word-break: break-word">{{ p.name }}</strong>
            <span v-if="p.status === 'completed'" class="score-pill">已结项</span>
          </div>
          <div class="row" style="gap: 6px; flex-wrap: wrap; margin: 4px 0">
            <span :class="['kind-pill', isBuiltinProject(p) ? 'builtin-tag' : '']">
              {{ isBuiltinProject(p) ? "标准研发流程" : p.template_name }}
            </span>
          </div>
          <span class="muted small">
            状态：{{ p.status === "completed" ? "已完成" : p.status === "archived" ? "已归档" : "进行中" }} · 创建人 {{ p.created_by }}
          </span>
        </div>
      </div>

      <!-- Right: Active project stage workspace -->
      <div v-if="selectedProject" class="right-col">
        <div class="card">
          <div class="row" style="justify-content: space-between; align-items: flex-start; gap: 10px; flex-wrap: wrap">
            <div>
              <div class="row" style="gap: 8px; flex-wrap: wrap">
                <h3 style="margin: 0">{{ selectedProject.name }}</h3>
                <span v-if="selectedProject.status === 'completed'" class="score-pill">已结项</span>
              </div>
              <p class="muted small" style="margin: 4px 0">
                套用模板：<strong>{{ selectedProject.template_name }}</strong>
                <span v-if="selectedProject.description"> · {{ selectedProject.description }}</span>
              </p>
            </div>
            <div class="row" style="gap: 6px; flex-wrap: wrap">
              <button
                v-if="isBuiltinProject(selectedProject)"
                type="button"
                class="primary small-btn"
                @click="goStandardFlow(selectedProject.project_id)"
              >
                进入标准研发 AI 工作台 →
              </button>
              <button
                v-if="can('workflow:manage')"
                type="button"
                class="small-btn"
                @click="toggleArchiveProject"
              >
                {{ selectedProject.status === "archived" ? "取消归档" : "归档" }}
              </button>
              <template v-if="can('workflow:manage')">
                <template v-if="confirmDeleteId === selectedProject.project_id">
                  <button
                    type="button"
                    class="small-btn danger-btn"
                    :disabled="deleting"
                    @click="confirmAndDeleteProject(selectedProject.project_id)"
                  >
                    {{ deleting ? "删除中…" : "确认删除" }}
                  </button>
                  <button type="button" class="small-btn" @click="confirmDeleteId = null">
                    取消
                  </button>
                </template>
                <button
                  v-else
                  type="button"
                  class="small-btn danger-outline"
                  @click="confirmDeleteId = selectedProject.project_id"
                >
                  删除
                </button>
              </template>
            </div>
          </div>

          <!-- Stage progress bar -->
          <div class="stage-bar">
            <button
              v-for="st in activeStages"
              :key="st.stage_id"
              :class="['stage-step', currentStage?.stage_id === st.stage_id ? 'active' : '']"
              @click="moveToStage(st.stage_id)"
            >
              {{ st.ordinal }}. {{ st.title }}
            </button>
          </div>
        </div>

        <div v-if="currentStage" class="grid-2" style="margin-top: 12px">
          <!-- Left pane: Search & export resources for current stage -->
          <div class="card">
            <h3 style="margin: 0 0 4px">查找本阶段资源</h3>
            <p class="muted small" style="margin: 0 0 10px">
              当前阶段：<strong>{{ currentStage.title }}</strong>（优先推荐本阶段已验证、高评分、常用的资源）
            </p>
            <div class="row" style="gap: 6px; margin-bottom: 8px">
              <input
                v-model="searchQuery"
                :placeholder="`输入本阶段需求，默认按「${currentStage.title}」推荐...`"
                style="flex: 1"
                @keyup.enter="runStageSearch"
              />
              <button class="primary" :disabled="searching" @click="runStageSearch">
                {{ searching ? "搜索中..." : "搜索" }}
              </button>
            </div>
            <div class="row small muted" style="gap: 12px; margin-bottom: 10px">
              <label><input type="checkbox" v-model="strictStage" @change="runStageSearch" /> 只看本阶段</label>
              <label><input type="checkbox" v-model="verifiedOnly" @change="runStageSearch" /> 只看已通过评测</label>
            </div>

            <div v-if="searchHits.length === 0" class="muted small">
              当前条件下暂无匹配资源。可取消勾选「只看本阶段」在全库中搜索。
            </div>
            <div v-for="hit in searchHits" :key="hit.version_id" class="hit-card">
              <div class="hit-top-row">
                <div class="hit-title-group">
                  <span class="kind-pill">{{ hit.kind }}</span>
                  <router-link :to="`/resources/${hit.resource_id}`" class="link">
                    <strong>{{ hit.name }}</strong>
                  </router-link>
                  <span class="muted small"> v{{ hit.version }}</span>
                </div>
                <button
                  v-if="can('workflow:manage')"
                  class="primary small-btn"
                  @click="exportAndUseResource(hit.resource_id, hit.version_id, hit.name)"
                >
                  导出
                </button>
              </div>
              <div class="row" style="gap: 6px; margin-top: 6px; flex-wrap: wrap">
                <span v-if="hit.stage_matched" class="stage-pill">本阶段</span>
                <span v-if="hit.verification_passed" class="score-pill">评测 {{ hit.verification_score }} 分</span>
                <span v-if="hit.reuse_count > 0" class="reuse-pill">已用 {{ hit.reuse_count }} 次</span>
                <span class="muted small">相关度 {{ hit.score.toFixed(3) }}</span>
              </div>
              <p class="small" style="margin: 6px 0 0">{{ hit.description }}</p>
            </div>
          </div>

          <!-- Right pane: Add proven resource from this project into current stage -->
          <div class="card">
            <h3 style="margin: 0 0 4px">添加资源到本阶段</h3>
            <p class="muted small" style="margin: 0 0 10px">
              把在「{{ selectedProject.name }}」的「{{ currentStage.title }}」阶段验证好用的资源添加到模板，方便下个同类项目使用。
            </p>

            <div class="deposit-box">
              <label>选择已发布资源</label>
              <select v-model="depositResourceId" style="width: 100%; margin-top: 4px">
                <option value="">请选择已发布资源...</option>
                <option v-for="r in publishedResources" :key="r.resource_id" :value="r.resource_id">
                  [{{ r.kind }}] {{ r.selected_version?.name ?? r.slug }} ({{ r.slug }})
                </option>
              </select>
              <input
                v-model="depositNote"
                placeholder="写一句使用说明或注意事项（可选）"
                style="width: 100%; margin-top: 6px"
              />
              <div class="row" style="gap: 8px; margin-top: 8px">
                <button
                  v-if="can('workflow:manage')"
                  class="primary"
                  :disabled="!depositResourceId"
                  @click="depositToStage"
                >
                  添加到本阶段
                </button>
                <button @click="goCreateNewAsset">去上传新资源 →</button>
              </div>
            </div>

            <div style="margin-top: 14px">
              <h4 style="margin: 0 0 6px">本阶段已关联资源（{{ stagePool.length }}）</h4>
              <p v-if="stagePool.length === 0" class="muted small">当前阶段还没有关联任何资源。</p>
              <div v-for="item in stagePool" :key="item.binding_id" class="pool-row">
                <div>
                  <span class="kind-pill">{{ item.kind }}</span>
                  <router-link :to="`/resources/${item.resource_id}`" class="link">{{ item.name }}</router-link>
                  <span v-if="item.source_project_name" class="muted small"> · 来自 {{ item.source_project_name }}</span>
                </div>
                <span class="reuse-pill">已用 {{ item.reuse_count }} 次</span>
              </div>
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
  grid-template-columns: 248px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}
.grid-2 {
  display: grid;
  grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}
.grid-3 {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 12px;
}
.proj-item {
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  border-radius: var(--radius-md);
  padding: 12px 14px;
  margin-bottom: 8px;
  cursor: pointer;
  transition: border-color 120ms ease, background 120ms ease;
}
.proj-item:hover {
  border-color: var(--border-strong);
  background: var(--surface-3);
}
.proj-item.active {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.stage-bar {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 12px;
}
.stage-step {
  padding: 7px 14px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  color: var(--text-2);
  cursor: pointer;
}
.stage-step:hover {
  border-color: var(--border-strong);
  color: var(--text-1);
}
.stage-step.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent-text);
  font-weight: 600;
}
.hit-card {
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  border-radius: var(--radius-md);
  padding: 12px 14px;
  margin-bottom: 10px;
  transition: border-color 120ms ease;
}
.hit-card:hover {
  border-color: var(--border-strong);
}
.hit-top-row {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
}
.hit-title-group {
  min-width: 0;
  line-height: 1.45;
}
.pool-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  padding: 8px 0;
  border-bottom: 1px solid var(--border-subtle);
  font-size: 13px;
}
.deposit-box {
  padding: 14px;
  border: 1px dashed var(--border-strong);
  background: var(--surface-2);
  border-radius: var(--radius-md);
}
.kind-pill,
.stage-pill,
.score-pill,
.reuse-pill {
  font-size: 11px;
  font-weight: 500;
  padding: 2px 8px;
  border-radius: 999px;
  white-space: nowrap;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
}
.kind-pill {
  background: var(--surface-3);
  color: var(--text-2);
  border: 1px solid var(--border-strong);
}
.stage-pill {
  background: var(--purple-soft);
  color: var(--purple);
  border: 1px solid rgba(192, 132, 252, 0.35);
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
.link {
  color: var(--accent-text);
  text-decoration: none;
  margin-left: 6px;
}
.link:hover {
  text-decoration: underline;
}
.small-btn {
  font-size: 12px;
  padding: 4px 10px;
  white-space: nowrap;
  flex-shrink: 0;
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
.scope-tabs {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.scope-pill {
  padding: 3px 9px;
  font-size: 12px;
  border-radius: 999px;
  background: var(--surface-2);
  color: var(--text-2);
}
.scope-pill.active {
  background: var(--accent-soft);
  border-color: var(--accent);
  color: var(--accent);
  font-weight: 600;
}
.builtin-tag {
  background: var(--accent-soft);
  color: var(--accent);
  border-color: var(--accent);
}
button.danger-outline {
  color: var(--danger);
  border-color: rgba(185, 28, 28, 0.45);
}
button.danger-btn {
  background: var(--danger);
  border-color: var(--danger);
  color: #ffffff;
}
@media (max-width: 1240px) {
  .grid-2 {
    grid-template-columns: 1fr;
  }
}
@media (max-width: 960px) {
  .layout,
  .grid-3 {
    grid-template-columns: 1fr;
  }
}
</style>
