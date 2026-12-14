<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { api } from "../api/client";
import type {
  ProjectInstanceItem,
  ResourceSummary,
  StageDepositedResource,
  StageSearchHit,
  WorkflowTemplateItem,
} from "../api/types";
import { useCapabilities } from "../composables/useCapabilities";

const router = useRouter();
const { can } = useCapabilities();

const standardFlow = ref<WorkflowTemplateItem | null>(null);
const projects = ref<ProjectInstanceItem[]>([]);
const selectedProject = ref<ProjectInstanceItem | null>(null);
const selectedStageId = ref<string>("");
const stagePool = ref<StageDepositedResource[]>([]);
const publishedResources = ref<ResourceSummary[]>([]);

// Direct create project form (no template selector needed)
const showCreate = ref(false);
const formName = ref("");
const formDescription = ref("");
const creating = ref(false);

// Stage-priority resource search
const searchQuery = ref("");
const strictStage = ref(false);
const verifiedOnly = ref(false);
const searching = ref(false);
const searchHits = ref<StageSearchHit[]>([]);

// Add published resource to current stage
const depositResourceId = ref("");
const depositNote = ref("");

const error = ref("");
const notice = ref("");

const stages = computed(() => standardFlow.value?.stages ?? []);

const activeStage = computed(() => {
  if (selectedProject.value) {
    return (
      stages.value.find((s) => s.stage_id === selectedProject.value?.current_stage_id) ??
      stages.value[0] ??
      null
    );
  }
  return stages.value.find((s) => s.stage_id === selectedStageId.value) ?? stages.value[0] ?? null;
});

async function loadAll() {
  error.value = "";
  try {
    const [flowRes, projRes, resRes] = await Promise.all([
      api.listWorkflowTemplates({ category: "builtin_fixed" }),
      api.listProjects({ scope: "builtin" }),
      api.listResources({ status: "published", limit: "100" }),
    ]);
    standardFlow.value = flowRes.items[0] ?? null;
    projects.value = projRes.items;
    publishedResources.value = resRes.items;

    if (!selectedStageId.value && standardFlow.value?.stages.length) {
      selectedStageId.value = standardFlow.value.stages[0].stage_id;
    }

    if (selectedProject.value) {
      const stillExists = projRes.items.find((p) => p.project_id === selectedProject.value?.project_id);
      if (stillExists) {
        await openProject(stillExists.project_id);
        return;
      }
    }
    if (projRes.items.length > 0) {
      await openProject(projRes.items[0].project_id);
    } else {
      selectedProject.value = null;
      await loadActiveStageResources();
      await runStageSearch();
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function openProject(projectId: string) {
  error.value = "";
  try {
    selectedProject.value = await api.getProject(projectId);
    if (selectedProject.value.current_stage_id) {
      selectedStageId.value = selectedProject.value.current_stage_id;
    }
    await loadActiveStageResources();
    await runStageSearch();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function createProject() {
  error.value = "";
  notice.value = "";
  if (!standardFlow.value) {
    error.value = "标准研发流程尚未就绪，请刷新重试。";
    return;
  }
  if (!formName.value.trim()) {
    error.value = "请填写项目名称。";
    return;
  }
  creating.value = true;
  try {
    const created = await api.createProject({
      template_id: standardFlow.value.template_id,
      name: formName.value.trim(),
      description: formDescription.value.trim(),
    });
    showCreate.value = false;
    formName.value = "";
    formDescription.value = "";
    notice.value = `已新建标准研发项目「${created.name}」，当前处于「需求分析」阶段。`;
    await loadAll();
    await openProject(created.project_id);
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    creating.value = false;
  }
}

async function selectOrMoveStage(stageId: string) {
  error.value = "";
  selectedStageId.value = stageId;
  if (selectedProject.value) {
    try {
      selectedProject.value = await api.advanceProjectStage(selectedProject.value.project_id, {
        current_stage_id: stageId,
      });
    } catch (e) {
      error.value = e instanceof Error ? e.message : String(e);
      return;
    }
  }
  await loadActiveStageResources();
  await runStageSearch();
}

async function loadActiveStageResources() {
  if (!standardFlow.value || !activeStage.value) {
    stagePool.value = [];
    return;
  }
  const res = await api.listStageResources(standardFlow.value.template_id, activeStage.value.stage_id);
  stagePool.value = res.items;
}

async function runStageSearch() {
  if (!standardFlow.value || !activeStage.value) {
    searchHits.value = [];
    return;
  }
  searching.value = true;
  error.value = "";
  try {
    const res = await api.searchStageResources({
      query: searchQuery.value.trim() || activeStage.value.title,
      workflow_template_id: standardFlow.value.template_id,
      workflow_stage_id: activeStage.value.stage_id,
      verified_only: verifiedOnly.value,
      strict_stage: strictStage.value,
      stage_boost: true,
      limit: 12,
    });
    searchHits.value = res.items;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    searching.value = false;
  }
}

async function exportAndUseResource(resourceId: string, versionId: string, name: string) {
  if (!activeStage.value) return;
  error.value = "";
  notice.value = "";
  try {
    let exportedFile = "";
    try {
      const dl = await api.exportVersion(versionId, "claude-code");
      api.saveDownload(dl);
      exportedFile = dl.filename;
    } catch {
      // Resource kind without archive target still records usage below.
    }
    if (selectedProject.value) {
      const ev = await api.recordStageReuse(
        selectedProject.value.project_id,
        activeStage.value.stage_id,
        { resource_id: resourceId, version_id: versionId, feedback: "adopted" },
      );
      notice.value = exportedFile
        ? `已导出「${name}」（${exportedFile}），并记录在「${activeStage.value.title}」阶段使用（累计已用 ${ev.resource_reuse_count} 次）。`
        : `已记录在「${activeStage.value.title}」阶段使用「${name}」（累计已用 ${ev.resource_reuse_count} 次）。`;
      await openProject(selectedProject.value.project_id);
    } else {
      notice.value = exportedFile
        ? `已导出「${name}」（${exportedFile}）。`
        : `可新建项目后在「${activeStage.value.title}」阶段跟踪使用记录。`;
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function depositToStage() {
  if (!standardFlow.value || !activeStage.value || !depositResourceId.value) return;
  error.value = "";
  notice.value = "";
  try {
    await api.bindStageResource(standardFlow.value.template_id, activeStage.value.stage_id, {
      resource_id: depositResourceId.value,
      source_project_id: selectedProject.value?.project_id,
      note: depositNote.value.trim(),
    });
    notice.value = `已将资源添加到标准研发流程的「${activeStage.value.title}」阶段，所有标准研发项目均可直接搜到使用。`;
    depositResourceId.value = "";
    depositNote.value = "";
    // Refresh stage resource counts and list
    const flowRes = await api.listWorkflowTemplates({ category: "builtin_fixed" });
    standardFlow.value = flowRes.items[0] ?? standardFlow.value;
    await loadActiveStageResources();
    await runStageSearch();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function unbindResource(resourceId: string) {
  if (!standardFlow.value || !activeStage.value) return;
  error.value = "";
  try {
    await api.unbindStageResource(standardFlow.value.template_id, activeStage.value.stage_id, resourceId);
    const flowRes = await api.listWorkflowTemplates({ category: "builtin_fixed" });
    standardFlow.value = flowRes.items[0] ?? standardFlow.value;
    await loadActiveStageResources();
    await runStageSearch();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

function goUploadResource() {
  void router.push("/register");
}

onMounted(() => void loadAll());
</script>

<template>
  <div class="standard-flow">
    <!-- Top header -->
    <div class="page-head">
      <div>
        <h2 style="margin: 0">标准研发流程</h2>
        <p class="muted small" style="margin: 4px 0 0">
          固定四阶段流程：需求分析 → 系统设计 → 开发实现 → 集成测试。直接新建项目即可推进，无需选择模板。
        </p>
      </div>
      <button v-if="can('workflow:manage')" class="primary" @click="showCreate = !showCreate">
        {{ showCreate ? "取消" : "+ 新建项目" }}
      </button>
    </div>

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="notice" class="notice">{{ notice }}</p>

    <!-- Direct project creation (no template picker) -->
    <div v-if="showCreate" class="card create-box">
      <h3 style="margin: 0 0 10px">新建标准研发项目</h3>
      <div class="create-grid">
        <div>
          <label>项目名称 *</label>
          <input
            v-model="formName"
            placeholder="例如：会员积分系统二期"
            @keyup.enter="createProject"
          />
        </div>
        <div>
          <label>项目简介（可选）</label>
          <input
            v-model="formDescription"
            placeholder="简述业务目标或背景"
            @keyup.enter="createProject"
          />
        </div>
      </div>
      <div class="row" style="margin-top: 12px; gap: 8px">
        <button class="primary" :disabled="creating || !formName.trim()" @click="createProject">
          {{ creating ? "创建中…" : "创建并进入需求分析" }}
        </button>
        <button @click="showCreate = false">取消</button>
      </div>
    </div>

    <!-- Fixed 4-stage pipeline bar -->
    <div class="card pipeline-card">
      <div class="pipeline-head">
        <span class="muted small">
          {{ selectedProject ? `当前项目「${selectedProject.name}」— 点击阶段切换项目进度` : "固定研发四阶段 — 点击阶段查看或管理该阶段共享资源" }}
        </span>
      </div>
      <div class="pipeline-steps">
        <button
          v-for="st in stages"
          :key="st.stage_id"
          type="button"
          :class="['pipe-step', activeStage?.stage_id === st.stage_id ? 'active' : '']"
          @click="selectOrMoveStage(st.stage_id)"
        >
          <div class="pipe-step-top">
            <span class="pipe-num">{{ st.ordinal }}</span>
            <span class="pipe-title">{{ st.title }}</span>
            <span class="pipe-count">{{ st.resource_count ?? 0 }} 资源</span>
          </div>
          <div class="pipe-desc">{{ st.description }}</div>
        </button>
      </div>
    </div>

    <!-- Main two-column workspace -->
    <div class="layout">
      <!-- Left: Projects under standard R&D flow -->
      <div class="card">
        <h3 style="margin: 0 0 10px">项目列表（{{ projects.length }}）</h3>
        <div v-if="projects.length === 0" class="empty-proj">
          <p class="muted small" style="margin: 0 0 10px">
            还没有标准研发项目。点击右上角「+ 新建项目」即可直接开始，无需选择模板。
          </p>
          <button
            v-if="can('workflow:manage')"
            class="primary small-btn"
            @click="showCreate = true"
          >
            + 立即新建项目
          </button>
        </div>
        <div
          v-for="p in projects"
          :key="p.project_id"
          :class="['proj-item', selectedProject?.project_id === p.project_id ? 'active' : '']"
          @click="openProject(p.project_id)"
        >
          <div class="proj-title-row">
            <strong>{{ p.name }}</strong>
            <span class="stage-tag">
              {{ stages.find((s) => s.stage_id === p.current_stage_id)?.title ?? "需求分析" }}
            </span>
          </div>
          <p v-if="p.description" class="muted small" style="margin: 4px 0">{{ p.description }}</p>
          <span class="muted small">创建人：{{ p.created_by }}</span>
        </div>
      </div>

      <!-- Right: Active stage search & resource management -->
      <div v-if="activeStage" class="right-col">
        <div class="grid-2">
          <!-- Left pane: Search & export resources -->
          <div class="card">
            <h3 style="margin: 0 0 4px">查找本阶段资源</h3>
            <p class="muted small" style="margin: 0 0 10px">
              当前阶段：<strong>{{ activeStage.title }}</strong>（优先推荐本阶段已关联、高评分、常用的资源）
            </p>
            <div class="row" style="gap: 6px; margin-bottom: 8px">
              <input
                v-model="searchQuery"
                :placeholder="`搜索「${activeStage.title}」相关资源…`"
                style="flex: 1"
                @keyup.enter="runStageSearch"
              />
              <button class="primary" :disabled="searching" @click="runStageSearch">
                {{ searching ? "搜索中…" : "搜索" }}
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
              <div class="hit-badges">
                <span v-if="hit.stage_matched" class="stage-pill">本阶段</span>
                <span v-if="hit.verification_passed" class="score-pill">评测 {{ hit.verification_score }} 分</span>
                <span v-if="hit.reuse_count > 0" class="reuse-pill">已用 {{ hit.reuse_count }} 次</span>
              </div>
              <p class="small" style="margin: 6px 0 4px">{{ hit.description }}</p>
              <div class="muted small">
                匹配分：{{ hit.score.toFixed(3) }}
                <span v-if="hit.stage_labels.length"> · 阶段：{{ hit.stage_labels.join(" / ") }}</span>
              </div>
            </div>
          </div>

          <!-- Right pane: Add resource & list bound stage resources -->
          <div class="card">
            <h3 style="margin: 0 0 4px">添加资源到本阶段</h3>
            <p class="muted small" style="margin: 0 0 10px">
              把在「{{ activeStage.title }}」阶段验证好用的 Prompt / Skill / Tool / MCP 添加进来，后续所有标准研发项目都能直接搜到。
            </p>
            <div v-if="can('workflow:manage')" class="deposit-box">
              <label>选择已发布资源</label>
              <select v-model="depositResourceId">
                <option value="">请选择已发布资源…</option>
                <option v-for="r in publishedResources" :key="r.resource_id" :value="r.resource_id">
                  [{{ r.kind }}] {{ r.selected_version?.name ?? r.slug }} ({{ r.slug }})
                </option>
              </select>
              <label style="margin-top: 8px">适用说明（可选）</label>
              <input v-model="depositNote" placeholder="例如：需求评审时用来自动生成验收清单" />
              <div class="row" style="margin-top: 10px; gap: 8px; flex-wrap: wrap">
                <button class="primary" :disabled="!depositResourceId" @click="depositToStage">
                  添加到本阶段
                </button>
                <button @click="goUploadResource">去上传新资源 →</button>
              </div>
            </div>

            <h4 style="margin: 16px 0 8px">
              「{{ activeStage.title }}」已关联资源（{{ stagePool.length }}）
            </h4>
            <div v-if="stagePool.length === 0" class="muted small">
              该阶段尚未关联资源，可在上方直接添加已发布的优质资源。
            </div>
            <div v-for="res in stagePool" :key="res.binding_id" class="pool-item">
              <div class="row" style="justify-content: space-between; align-items: center; gap: 6px">
                <div>
                  <span class="kind-pill">{{ res.kind }}</span>
                  <router-link :to="`/resources/${res.resource_id}`" class="link">
                    <strong>{{ res.name }}</strong>
                  </router-link>
                </div>
                <div class="row" style="gap: 6px; align-items: center">
                  <span class="reuse-pill">已用 {{ res.reuse_count }} 次</span>
                  <button
                    v-if="can('workflow:manage')"
                    class="small-btn"
                    @click="unbindResource(res.resource_id)"
                  >
                    移出
                  </button>
                </div>
              </div>
              <p class="muted small" style="margin: 4px 0 0">
                <span v-if="res.source_project_name">来自项目：{{ res.source_project_name }} · </span>
                <span v-if="res.note">{{ res.note }}</span>
              </p>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.standard-flow {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.page-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.create-box {
  border-color: var(--accent);
}
.create-grid {
  display: grid;
  grid-template-columns: 1fr 1.4fr;
  gap: 12px;
}
@media (max-width: 720px) {
  .create-grid {
    grid-template-columns: 1fr;
  }
}
.pipeline-card {
  padding: 14px 16px;
}
.pipeline-head {
  margin-bottom: 10px;
}
.pipeline-steps {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
}
@media (max-width: 960px) {
  .pipeline-steps {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
.pipe-step {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: flex-start;
  gap: 6px;
  width: 100%;
  padding: 12px 14px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  text-align: left;
  cursor: pointer;
  transition: border-color 140ms ease, background 140ms ease;
}
.pipe-step:hover {
  border-color: var(--border-strong);
  background: var(--surface-1);
}
.pipe-step.active {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.pipe-step-top {
  display: flex;
  align-items: center;
  gap: 6px;
  width: 100%;
}
.pipe-num {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: var(--surface-3);
  color: var(--text-1);
  font-size: 11px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.pipe-step.active .pipe-num {
  background: var(--accent);
  color: var(--accent-fg);
}
.pipe-title {
  font-weight: 700;
  font-size: 14px;
  color: var(--text-1);
  white-space: nowrap;
}
.pipe-step.active .pipe-title {
  color: var(--accent);
}
.pipe-count {
  margin-left: auto;
  font-size: 11px;
  color: var(--text-3);
  white-space: nowrap;
}
.pipe-desc {
  font-size: 12px;
  line-height: 1.45;
  color: var(--text-2);
  white-space: normal;
  text-align: left;
}
.layout {
  display: grid;
  grid-template-columns: 270px 1fr;
  gap: 14px;
  align-items: start;
}
@media (max-width: 960px) {
  .layout {
    grid-template-columns: 1fr;
  }
}
.grid-2 {
  display: grid;
  grid-template-columns: 1.25fr 1fr;
  gap: 12px;
}
@media (max-width: 1080px) {
  .grid-2 {
    grid-template-columns: 1fr;
  }
}
.empty-proj {
  padding: 12px;
  border-radius: var(--radius-md);
  background: var(--surface-2);
  border: 1px dashed var(--border-strong);
}
.proj-item {
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  border-radius: var(--radius-md);
  padding: 10px 12px;
  margin-bottom: 8px;
  cursor: pointer;
  transition: border-color 140ms ease, background 140ms ease;
}
.proj-item:hover {
  border-color: var(--border-strong);
}
.proj-item.active {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.proj-title-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 6px;
}
.stage-tag {
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 999px;
  background: var(--surface-1);
  border: 1px solid var(--border-subtle);
  color: var(--text-2);
  white-space: nowrap;
}
.hit-card,
.pool-item {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  padding: 10px 12px;
  margin-bottom: 8px;
  background: var(--surface-2);
}
.hit-top-row {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 8px;
}
.hit-title-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  min-width: 0;
  flex: 1;
}
.hit-badges {
  display: flex;
  flex-wrap: wrap;
  gap: 5px;
  margin-top: 6px;
}
.deposit-box {
  background: var(--surface-2);
  padding: 12px;
  border-radius: var(--radius-md);
  border: 1px dashed var(--border-strong);
}
.kind-pill {
  display: inline-block;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 11px;
  font-family: var(--font-mono);
  margin-right: 4px;
}
.stage-pill {
  background: var(--info-soft);
  color: var(--info);
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
}
.score-pill {
  background: var(--ok-soft);
  color: var(--ok);
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
}
.reuse-pill {
  background: var(--warn-soft);
  color: var(--warn);
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
}
.small-btn {
  padding: 4px 10px;
  font-size: 12px;
  white-space: nowrap;
}
.notice {
  background: var(--ok-soft);
  color: var(--ok);
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid rgba(46, 125, 86, 0.3);
  margin: 0;
}
.link {
  color: var(--accent);
  text-decoration: none;
}
.link:hover {
  text-decoration: underline;
}
.small {
  font-size: 12.5px;
}
</style>
