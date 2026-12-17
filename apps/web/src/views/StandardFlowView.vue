<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { api } from "../api/client";
import type {
  DesignDocument,
  DevWorkspace,
  ProjectInstanceItem,
  RequirementDocument,
  ResourceSummary,
  StageDepositedResource,
  StageSearchHit,
  TestDocument,
  WorkflowTemplateItem,
} from "../api/types";
import DesignWorkbench from "../components/DesignWorkbench.vue";
import DevWorkbench from "../components/DevWorkbench.vue";
import MarkdownMermaidPreview from "../components/MarkdownMermaidPreview.vue";
import RequirementWorkbench from "../components/RequirementWorkbench.vue";
import TestWorkbench from "../components/TestWorkbench.vue";
import { useCapabilities } from "../composables/useCapabilities";
import { formatDateTime } from "../utils/time";

const route = useRoute();
const router = useRouter();
const { can } = useCapabilities();

const standardFlow = ref<WorkflowTemplateItem | null>(null);
const projects = ref<ProjectInstanceItem[]>([]);
const selectedProject = ref<ProjectInstanceItem | null>(null);
const selectedStageId = ref<string>("");
const stagePool = ref<StageDepositedResource[]>([]);
const publishedResources = ref<ResourceSummary[]>([]);

// Direct create project form
const showCreate = ref(false);
const formName = ref("");
const formDescription = ref("");
const creating = ref(false);
const confirmDelete = ref(false);
const deletingProject = ref(false);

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

// Stage-1 / Stage-2 / Stage-3 / Stage-4 view toggle & confirmed upstream deliverable references
const reqViewTab = ref<"workbench" | "resources">("workbench");
const designViewTab = ref<"workbench" | "resources">("workbench");
const devViewTab = ref<"workbench" | "resources">("workbench");
const testViewTab = ref<"workbench" | "resources">("workbench");
const confirmedReqDoc = ref<RequirementDocument | null>(null);
const confirmedDesignDoc = ref<DesignDocument | null>(null);
const upstreamDevWs = ref<DevWorkspace | null>(null);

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

const isRequirementsStage = computed(
  () => activeStage.value?.stage_key === "requirements" || activeStage.value?.ordinal === 1,
);
const isDesignStage = computed(
  () => activeStage.value?.stage_key === "system-design" || activeStage.value?.ordinal === 2,
);
const isDevStage = computed(
  () => activeStage.value?.stage_key === "development" || activeStage.value?.ordinal === 3,
);
const isTestStage = computed(
  () => activeStage.value?.stage_key === "integration-testing" || activeStage.value?.ordinal === 4,
);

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

    const queryProj = typeof route.query.project_id === "string" ? route.query.project_id : "";
    if (queryProj) {
      const matched = projRes.items.find((p) => p.project_id === queryProj);
      if (matched) {
        await openProject(matched.project_id);
        return;
      }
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
      confirmedReqDoc.value = null;
      confirmedDesignDoc.value = null;
      upstreamDevWs.value = null;
      await loadActiveStageResources();
      await runStageSearch();
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function loadUpstreamConfirmedDocs(projectId: string) {
  const [reqRes, desRes, devRes] = await Promise.allSettled([
    api.getRequirementWorkspace(projectId),
    api.getDesignWorkspace(projectId),
    api.getDevWorkspace(projectId),
  ]);
  confirmedReqDoc.value = reqRes.status === "fulfilled" ? reqRes.value.confirmed_document : null;
  confirmedDesignDoc.value = desRes.status === "fulfilled" ? desRes.value.confirmed_document : null;
  upstreamDevWs.value = devRes.status === "fulfilled" ? devRes.value : null;
}

function onRequirementConfirmed(doc: RequirementDocument) {
  confirmedReqDoc.value = doc;
}

function onDesignConfirmed(doc: DesignDocument) {
  confirmedDesignDoc.value = doc;
}

function onDevUpdated(ws: DevWorkspace) {
  upstreamDevWs.value = ws;
}

function onTestConfirmed(payload: { doc: TestDocument; projectStatus: string }) {
  if (selectedProject.value && payload.projectStatus) {
    selectedProject.value = { ...selectedProject.value, status: payload.projectStatus as ProjectInstanceItem["status"] };
    const idx = projects.value.findIndex((p) => p.project_id === selectedProject.value?.project_id);
    if (idx >= 0) {
      projects.value[idx] = { ...projects.value[idx], status: payload.projectStatus as ProjectInstanceItem["status"] };
    }
  }
}

function exportMarkdownDoc(doc: { title: string; version_no: number; content_markdown: string } | null) {
  if (!doc) return;
  const blob = new Blob([doc.content_markdown], { type: "text/markdown;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `${doc.title.replace(/[\\/:*?"<>|]+/g, "-")}-v${doc.version_no}.md`;
  a.click();
  URL.revokeObjectURL(url);
}

async function openProject(projectId: string) {
  if (!projectId) return;
  error.value = "";
  try {
    selectedProject.value = await api.getProject(projectId);
    if (selectedProject.value.current_stage_id) {
      selectedStageId.value = selectedProject.value.current_stage_id;
    }
    await Promise.all([
      loadActiveStageResources(),
      runStageSearch(),
      loadUpstreamConfirmedDocs(projectId),
    ]);
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function createProject() {
  error.value = "";
  notice.value = "";
  if (!standardFlow.value) return;
  if (!formName.value.trim()) {
    error.value = "请填写项目名称";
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
    reqViewTab.value = "workbench";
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
      // Resource kind without archive target still records usage.
    }
    if (selectedProject.value) {
      const ev = await api.recordStageReuse(
        selectedProject.value.project_id,
        activeStage.value.stage_id,
        { resource_id: resourceId, version_id: versionId, feedback: "adopted" },
      );
      notice.value = exportedFile
        ? `已导出「${name}」（已用 ${ev.resource_reuse_count} 次）`
        : `已记录使用「${name}」（已用 ${ev.resource_reuse_count} 次）`;
      await openProject(selectedProject.value.project_id);
    } else if (exportedFile) {
      notice.value = `已导出「${name}」`;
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
    notice.value = `已添加到「${activeStage.value.title}」`;
    depositResourceId.value = "";
    depositNote.value = "";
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

async function deleteCurrentProject() {
  if (!selectedProject.value) return;
  error.value = "";
  notice.value = "";
  deletingProject.value = true;
  try {
    const targetId = selectedProject.value.project_id;
    const targetName = selectedProject.value.name;
    await api.deleteProject(targetId);
    confirmDelete.value = false;
    selectedProject.value = null;
    notice.value = `已删除项目「${targetName}」`;
    await loadAll();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    deletingProject.value = false;
  }
}

onMounted(() => void loadAll());
</script>

<template>
  <div class="std-flow">
    <!-- Top compact bar: Title + Project switcher + New project -->
    <div class="top-bar">
      <div class="top-left">
        <h2 style="margin: 0">标准研发流程</h2>
        <select
          v-if="projects.length > 0"
          :value="selectedProject?.project_id ?? ''"
          class="proj-select"
          @change="openProject(($event.target as HTMLSelectElement).value)"
        >
          <option v-for="p in projects" :key="p.project_id" :value="p.project_id">
            {{ p.name }}{{ p.status === "completed" ? "（已完成）" : "" }}
          </option>
        </select>
        <span v-else class="muted small">暂无项目</span>
        <span v-if="selectedProject?.status === 'completed'" class="score-pill">已结项</span>
      </div>
      <div class="row" style="gap: 8px; flex-wrap: wrap">
        <template v-if="can('workflow:manage') && selectedProject">
          <template v-if="confirmDelete">
            <button
              type="button"
              class="small-btn danger-btn"
              :disabled="deletingProject"
              @click="deleteCurrentProject"
            >
              {{ deletingProject ? "删除中…" : "确认删除" }}
            </button>
            <button type="button" class="small-btn" @click="confirmDelete = false">取消</button>
          </template>
          <button v-else type="button" class="small-btn danger-outline" @click="confirmDelete = true">
            删除项目
          </button>
        </template>
        <button v-if="can('workflow:manage')" class="primary" @click="showCreate = !showCreate">
          {{ showCreate ? "取消" : "+ 新建项目" }}
        </button>
      </div>
    </div>

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="notice" class="notice">{{ notice }}</p>

    <!-- Inline new project bar -->
    <div v-if="showCreate" class="card create-bar">
      <input
        v-model="formName"
        placeholder="项目名称 *"
        style="flex: 1; min-width: 180px"
        @keyup.enter="createProject"
      />
      <input
        v-model="formDescription"
        placeholder="简介（可选）"
        style="flex: 1.4; min-width: 200px"
        @keyup.enter="createProject"
      />
      <button class="primary" :disabled="creating || !formName.trim()" @click="createProject">
        {{ creating ? "创建中…" : "创建" }}
      </button>
    </div>

    <!-- Compact single-row 4-stage stepper + Stage 1 view switch -->
    <div class="stepper-bar card">
      <div class="stepper-steps">
        <template v-for="(st, idx) in stages" :key="st.stage_id">
          <button
            type="button"
            :title="st.description"
            :class="['step-pill', activeStage?.stage_id === st.stage_id ? 'active' : '']"
            @click="selectOrMoveStage(st.stage_id)"
          >
            <span class="step-idx">{{ st.ordinal }}</span>
            <span class="step-label">{{ st.title }}</span>
            <span v-if="(st.resource_count ?? 0) > 0" class="step-badge">{{ st.resource_count }}</span>
          </button>
          <span v-if="idx < stages.length - 1" class="step-arrow">→</span>
        </template>
      </div>

      <div v-if="isRequirementsStage && selectedProject" class="mode-switch">
        <button
          type="button"
          :class="['mode-btn', reqViewTab === 'workbench' ? 'active' : '']"
          @click="reqViewTab = 'workbench'"
        >
          AI 需求工作台
        </button>
        <button
          type="button"
          :class="['mode-btn', reqViewTab === 'resources' ? 'active' : '']"
          @click="reqViewTab = 'resources'"
        >
          阶段资源（{{ stagePool.length }}）
        </button>
      </div>

      <div v-else-if="isDesignStage && selectedProject" class="mode-switch">
        <button
          type="button"
          :class="['mode-btn', designViewTab === 'workbench' ? 'active' : '']"
          @click="designViewTab = 'workbench'"
        >
          AI 设计工作台
        </button>
        <button
          type="button"
          :class="['mode-btn', designViewTab === 'resources' ? 'active' : '']"
          @click="designViewTab = 'resources'"
        >
          阶段资源（{{ stagePool.length }}）
        </button>
      </div>

      <div v-else-if="isDevStage && selectedProject" class="mode-switch">
        <button
          type="button"
          :class="['mode-btn', devViewTab === 'workbench' ? 'active' : '']"
          @click="devViewTab = 'workbench'"
        >
          AI 开发工作台
        </button>
        <button
          type="button"
          :class="['mode-btn', devViewTab === 'resources' ? 'active' : '']"
          @click="devViewTab = 'resources'"
        >
          阶段资源（{{ stagePool.length }}）
        </button>
      </div>

      <div v-else-if="isTestStage && selectedProject" class="mode-switch">
        <button
          type="button"
          :class="['mode-btn', testViewTab === 'workbench' ? 'active' : '']"
          @click="testViewTab = 'workbench'"
        >
          AI 测试工作台
        </button>
        <button
          type="button"
          :class="['mode-btn', testViewTab === 'resources' ? 'active' : '']"
          @click="testViewTab = 'resources'"
        >
          阶段资源（{{ stagePool.length }}）
        </button>
      </div>
    </div>

    <!-- Main workspace (100% full width — no left project sidebar) -->
    <template v-if="activeStage">
      <!-- Stage 1: AI Requirement Workbench -->
      <RequirementWorkbench
        v-if="isRequirementsStage && selectedProject && reqViewTab === 'workbench'"
        :project-id="selectedProject.project_id"
        @confirmed="onRequirementConfirmed"
      />

      <!-- Stage 2: AI System Design Workbench -->
      <DesignWorkbench
        v-else-if="isDesignStage && selectedProject && designViewTab === 'workbench'"
        :project-id="selectedProject.project_id"
        @confirmed="onDesignConfirmed"
      />

      <!-- Empty project prompt on any stage when no project exists -->
      <div
        v-else-if="(isRequirementsStage || isDesignStage || isDevStage || isTestStage) && !selectedProject"
        class="card empty-cta"
      >
        <span class="muted">先新建一个项目即可进入 AI 工作台</span>
        <button v-if="can('workflow:manage')" class="primary" @click="showCreate = true">
          + 新建项目
        </button>
      </div>

      <!-- Downstream stages (开发实现 / 集成测试): collapsible confirmed upstream PRD, System Design & Stage 3 Dev Progress -->
      <template v-if="!isRequirementsStage && !isDesignStage && selectedProject">
        <details v-if="confirmedReqDoc" class="card upstream-prd">
          <summary>
            <span class="upstream-title">
              上游需求定稿：<strong>{{ confirmedReqDoc.title }}</strong>（v{{ confirmedReqDoc.version_no }} · {{ formatDateTime(confirmedReqDoc.confirmed_at) }}）
            </span>
            <button
              type="button"
              class="small-btn"
              style="flex-shrink: 0"
              @click.stop="exportMarkdownDoc(confirmedReqDoc)"
            >
              导出 .md
            </button>
          </summary>
          <pre class="upstream-prd-body">{{ confirmedReqDoc.content_markdown }}</pre>
        </details>

        <details v-if="confirmedDesignDoc" class="card upstream-prd">
          <summary>
            <span class="upstream-title">
              上游系统设计定稿：<strong>{{ confirmedDesignDoc.title }}</strong>（v{{ confirmedDesignDoc.version_no }} · {{ formatDateTime(confirmedDesignDoc.confirmed_at) }}）
            </span>
            <button
              type="button"
              class="small-btn"
              style="flex-shrink: 0"
              @click.stop="exportMarkdownDoc(confirmedDesignDoc)"
            >
              导出 .md
            </button>
          </summary>
          <div style="margin-top: 10px">
            <MarkdownMermaidPreview :markdown="confirmedDesignDoc.content_markdown" />
          </div>
        </details>

        <details
          v-if="isTestStage && upstreamDevWs && upstreamDevWs.session.tasks.length"
          class="card upstream-prd"
        >
          <summary>
            <span class="upstream-title">
              上游开发进度与备注：已完成 <strong>{{ upstreamDevWs.progress_stats.done }}/{{ upstreamDevWs.progress_stats.total }}</strong> 项（含 {{ upstreamDevWs.progress_stats.notes_count }} 条开发备注）
            </span>
          </summary>
          <div class="upstream-dev-list">
            <div v-for="t in upstreamDevWs.session.tasks" :key="t.id" class="upstream-dev-row">
              <span class="kind-pill">{{ t.status === "done" ? "已完成" : t.status === "in_progress" ? "进行中" : t.status === "skipped" ? "已跳过" : "待开始" }}</span>
              <strong>[{{ t.module }}] {{ t.title }}</strong>
              <span v-if="t.notes" class="muted small"> · 备注：{{ t.notes }}</span>
            </div>
          </div>
        </details>
      </template>

      <!-- Stage 3: AI Development Workbench -->
      <DevWorkbench
        v-if="isDevStage && selectedProject && devViewTab === 'workbench'"
        :project-id="selectedProject.project_id"
        @updated="onDevUpdated"
      />

      <!-- Stage 4: AI Integration Testing Report Workbench -->
      <TestWorkbench
        v-if="isTestStage && selectedProject && testViewTab === 'workbench'"
        :project-id="selectedProject.project_id"
        @confirmed="onTestConfirmed"
      />

      <!-- Stage resource search & management -->
      <div
        v-if="
          (!isRequirementsStage && !isDesignStage && !isDevStage && !isTestStage) ||
          !selectedProject ||
          (isRequirementsStage && reqViewTab === 'resources') ||
          (isDesignStage && designViewTab === 'resources') ||
          (isDevStage && devViewTab === 'resources') ||
          (isTestStage && testViewTab === 'resources')
        "
        class="grid-2"
      >
        <div class="card">
          <h3 style="margin: 0 0 10px">查找本阶段资源</h3>
          <div class="row" style="gap: 6px; margin-bottom: 8px">
            <input
              v-model="searchQuery"
              :placeholder="`搜索「${activeStage.title}」资源…`"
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

          <div v-if="searchHits.length === 0" class="muted small">暂无匹配资源</div>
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
            <p class="small" style="margin: 6px 0 0">{{ hit.description }}</p>
          </div>
        </div>

        <div class="card">
          <h3 style="margin: 0 0 10px">阶段资源（{{ stagePool.length }}）</h3>
          <div v-if="can('workflow:manage')" class="deposit-box">
            <select v-model="depositResourceId">
              <option value="">选择已发布资源添加到本阶段…</option>
              <option v-for="r in publishedResources" :key="r.resource_id" :value="r.resource_id">
                [{{ r.kind }}] {{ r.selected_version?.name ?? r.slug }}
              </option>
            </select>
            <input v-model="depositNote" placeholder="适用说明（可选）" style="margin-top: 6px" />
            <div class="row" style="margin-top: 8px; gap: 8px; flex-wrap: wrap">
              <button class="primary small-btn" :disabled="!depositResourceId" @click="depositToStage">
                添加
              </button>
              <button class="small-btn" @click="goUploadResource">上传新资源 →</button>
            </div>
          </div>

          <div v-if="stagePool.length === 0" class="muted small" style="margin-top: 10px">
            尚未关联资源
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
            <p v-if="res.note" class="muted small" style="margin: 4px 0 0">{{ res.note }}</p>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.std-flow {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.top-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.top-left {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
.proj-select {
  width: auto;
  min-width: 240px;
  max-width: 420px;
  font-weight: 600;
}
.create-bar {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
  padding: 12px 14px;
  border-color: var(--accent);
}
.stepper-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 8px 12px;
}
.stepper-steps {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.step-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 12px;
  border-radius: 999px;
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  color: var(--text-2);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}
.step-pill:hover {
  border-color: var(--border-strong);
  color: var(--text-1);
}
.step-pill.active {
  border-color: var(--accent);
  background: var(--accent-soft);
  color: var(--accent);
}
.step-idx {
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--surface-3);
  color: var(--text-2);
  font-size: 11px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}
.step-pill.active .step-idx {
  background: var(--accent);
  color: var(--accent-fg);
}
.step-badge {
  padding: 0 5px;
  border-radius: 999px;
  background: var(--surface-1);
  font-size: 11px;
  color: var(--text-3);
}
.step-arrow {
  color: var(--text-3);
  font-size: 12px;
  user-select: none;
}
.mode-switch {
  display: inline-flex;
  padding: 2px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
  gap: 2px;
}
.mode-btn {
  padding: 4px 10px;
  border-radius: calc(var(--radius-sm) - 2px);
  border: none;
  background: transparent;
  color: var(--text-2);
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
  white-space: nowrap;
}
.mode-btn.active {
  background: var(--accent);
  color: var(--accent-fg);
}
.empty-cta {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 14px 16px;
}
.upstream-prd {
  border-color: var(--ok);
  padding: 9px 14px;
}
.upstream-prd summary {
  cursor: pointer;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  font-size: 13px;
}
.upstream-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.upstream-prd-body {
  margin: 10px 0 0;
  padding: 12px 14px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
  white-space: pre-wrap;
  word-break: break-word;
  font-family: var(--font-mono);
  font-size: 12.5px;
  line-height: 1.55;
  max-height: 360px;
  overflow-y: auto;
}
.grid-2 {
  display: grid;
  grid-template-columns: 1.25fr 1fr;
  gap: 12px;
}
@media (max-width: 960px) {
  .grid-2 {
    grid-template-columns: 1fr;
  }
}
.hit-card,
.pool-item {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  padding: 10px 12px;
  margin-top: 8px;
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
  margin-top: 5px;
}
.deposit-box {
  background: var(--surface-2);
  padding: 10px;
  border-radius: var(--radius-sm);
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
.notice {
  background: var(--ok-soft);
  color: var(--ok);
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  margin: 0;
}
.link {
  color: var(--accent);
  text-decoration: none;
}
.link:hover {
  text-decoration: underline;
}
.small-btn {
  padding: 4px 10px;
  font-size: 12px;
  white-space: nowrap;
}
.small {
  font-size: 12.5px;
}
.upstream-dev-list {
  margin-top: 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.upstream-dev-row {
  padding: 6px 10px;
  border-radius: var(--radius-sm);
  background: var(--surface-2);
  font-size: 12.5px;
  line-height: 1.5;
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
</style>
