<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRoute } from "vue-router";
import { getToken, setToken } from "./api/client";
import { useCapabilities } from "./composables/useCapabilities";

const route = useRoute();
const token = ref(getToken() ?? "");
const saved = ref(!!getToken());

const { identity, load, reset } = useCapabilities();

const roleType = computed<"admin" | "engineer" | "readonly">(() => {
  const roles = identity.value?.governance_roles ?? [];
  if (roles.includes("admin") || roles.includes("publisher") || roles.includes("reviewer")) {
    return "admin";
  }
  if (roles.includes("engineer") || roles.includes("owner")) {
    return "engineer";
  }
  return "readonly";
});

const roleLabel = computed(() => {
  if (roleType.value === "admin") return "管理员";
  if (roleType.value === "engineer") return "工程师";
  return "只读";
});

const avatarInitial = computed(() => {
  if (roleType.value === "admin") return "管";
  if (roleType.value === "engineer") return "工";
  return "访";
});

const PAGE_TITLES: Record<string, string> = {
  "/standard-flow": "标准研发流程",
  "/workflows": "工作流模板",
  "/projects": "项目管理",
  "/discovery": "搜索资源",
  "/find": "AI 找资源",
  "/resources": "全部资源",
  "/register": "手动上传",
  "/register/draft": "AI 上传",
  "/jobs": "任务监控",
  "/audit": "审计日志",
};

const currentTitle = computed(() => {
  const path = route.path;
  if (PAGE_TITLES[path]) return PAGE_TITLES[path];
  if (path.startsWith("/resources/")) return "资源详情";
  return "控制台";
});

function switchQuickRole(presetToken: string) {
  token.value = presetToken;
  save();
}

function save() {
  setToken(token.value.trim());
  saved.value = !!token.value.trim();
  // Capabilities belong to the previous token. Clearing them before the reload
  // guarantees a stale set can never authorize the UI for the new caller.
  reset();
  window.location.reload();
}

onMounted(() => {
  if (getToken()) void load();
});
</script>

<template>
  <div class="app-shell">
    <aside class="sidebar">
      <div class="brand-box">
        <div class="brand-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
            <polygon points="12 2 2 7 12 12 22 7 12 2" />
            <polyline points="2 17 12 22 22 17" />
            <polyline points="2 12 12 17 22 12" />
          </svg>
        </div>
        <div>
          <h1 class="brand-title">SuperCoder</h1>
          <p class="brand-sub">AI 研发资源平台</p>
        </div>
      </div>

      <nav>
        <div class="nav-section">
          <div class="nav-section-label">工作流</div>
          <router-link to="/standard-flow">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
            <span>标准研发流程</span>
          </router-link>
          <router-link to="/workflows">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/></svg>
            <span>工作流模板</span>
          </router-link>
          <router-link to="/projects">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>
            <span>项目管理</span>
          </router-link>
        </div>

        <div class="nav-section">
          <div class="nav-section-label">资源库</div>
          <router-link to="/discovery">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
            <span>搜索资源</span>
          </router-link>
          <router-link to="/find">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m12 3-1.912 5.813a2 2 0 0 1-1.275 1.275L3 12l5.813 1.912a2 2 0 0 1 1.275 1.275L12 21l1.912-5.813a2 2 0 0 1 1.275-1.275L21 12l-5.813-1.912a2 2 0 0 1-1.275-1.275L12 3Z"/></svg>
            <span>AI 找资源</span>
          </router-link>
          <router-link to="/resources">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/></svg>
            <span>全部资源</span>
          </router-link>
          <router-link to="/register/draft">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.121 2.121 0 0 1 3 3L7 19l-4 1 1-4L16.5 3.5z"/></svg>
            <span>AI 上传</span>
          </router-link>
          <router-link to="/register">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/></svg>
            <span>手动上传</span>
          </router-link>
        </div>

        <div class="nav-section">
          <div class="nav-section-label">系统</div>
          <router-link to="/jobs">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
            <span>任务监控</span>
          </router-link>
          <router-link to="/audit">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>
            <span>审计日志</span>
          </router-link>
        </div>
      </nav>

      <div class="sidebar-footer">
        <div class="identity-card">
          <div class="identity-head">
            <div class="avatar-dot">{{ avatarInitial }}</div>
            <div style="min-width: 0">
              <div style="font-size: 12.5px; font-weight: 600; color: var(--text-1); white-space: nowrap; overflow: hidden; text-overflow: ellipsis">
                {{ identity?.display_name ?? "未登录" }}
              </div>
              <div class="faint" style="font-size: 11px">{{ roleLabel }}身份</div>
            </div>
          </div>
          <div class="role-switch">
            <button
              type="button"
              :class="{ 'active-role': roleType === 'engineer' }"
              @click="switchQuickRole('dev-engineer-token')"
            >
              工程师
            </button>
            <button
              type="button"
              :class="{ 'active-role': roleType === 'admin' }"
              @click="switchQuickRole('dev-admin-token')"
            >
              管理员
            </button>
          </div>
          <details style="margin-top: 8px">
            <summary class="faint" style="font-size: 11px">自定义 Token</summary>
            <input v-model="token" placeholder="dev-engineer-token" style="margin-top: 6px; padding: 5px 8px; font-size: 12px" />
            <div class="row" style="margin-top: 6px">
              <button style="padding: 4px 10px; font-size: 12px" @click="save">应用</button>
              <span v-if="saved" class="faint" style="font-size: 11px">已保存</span>
            </div>
          </details>
        </div>
      </div>
    </aside>

    <div class="main-wrap">
      <header class="topbar">
        <div class="topbar-title">
          <span class="topbar-crumb">SuperCoder</span>
          <span class="topbar-crumb">/</span>
          <span>{{ currentTitle }}</span>
        </div>
        <div class="row" style="gap: 8px">
          <span v-if="identity" class="badge approved">{{ identity.display_name }} · {{ roleLabel }}</span>
          <span v-else class="badge draft">未选择身份（只读）</span>
        </div>
      </header>
      <main class="main">
        <router-view />
      </main>
    </div>
  </div>
</template>
