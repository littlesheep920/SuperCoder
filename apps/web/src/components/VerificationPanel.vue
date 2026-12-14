<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { api } from "../api/client";
import type { ResourceVersion, ResourceVersionSummary, VerificationRun } from "../api/types";
import { useCapabilities } from "../composables/useCapabilities";

const props = defineProps<{
  version: ResourceVersion | ResourceVersionSummary | null;
}>();

const emit = defineEmits<{ (event: "changed"): void }>();
const { can } = useCapabilities();

const runs = ref<VerificationRun[]>([]);
const loading = ref(false);
const running = ref(false);
const error = ref("");
const notice = ref("");

const latest = computed<VerificationRun | null>(() => runs.value[0] ?? null);

const DIM_LABELS: Record<string, string> = {
  task_completion: "任务完成度",
  actionability: "可执行性",
  grounding: "事实严谨性",
  value_add: "增量价值",
  sandbox_pass_rate: "沙箱通过率",
};

async function load() {
  if (!props.version) {
    runs.value = [];
    return;
  }
  loading.value = true;
  error.value = "";
  try {
    const res = await api.listVerifications(props.version.version_id);
    runs.value = res.items;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
}

async function runVerification() {
  if (!props.version) return;
  running.value = true;
  error.value = "";
  notice.value = "";
  try {
    const res = await api.verifyVersion(props.version.version_id, { auto_transition: true });
    notice.value =
      res.status === "passed"
        ? `自动化实测通过（${res.overall_score ?? 0}/100），版本已推进至 ${res.version_status}，可直接确认发布。`
        : `实测未达标（${res.overall_score ?? 0}/100）：${res.summary}`;
    await load();
    emit("changed");
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    running.value = false;
  }
}

watch(() => props.version?.version_id, () => void load(), { immediate: true });
</script>

<template>
  <div v-if="version" class="card">
    <div class="row" style="justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap">
      <div>
        <h3 style="margin: 0">自动化实测门禁</h3>
        <p class="muted small" style="margin: 4px 0 0">
          Tool 走隔离沙箱运行；Prompt / Skill / Agent 调用真实模型跑样例并由裁判模型按 4 维度打分（≥75 分达标）。
        </p>
      </div>
      <button
        v-if="can('lifecycle:submit')"
        class="primary"
        :disabled="running"
        @click="runVerification"
      >
        {{ running ? "正在运行实测..." : "立即运行自动化实测" }}
      </button>
    </div>

    <p v-if="error" class="error" style="margin-top: 8px">{{ error }}</p>
    <p v-if="notice" class="notice" style="margin-top: 8px">{{ notice }}</p>

    <p v-if="loading" class="muted small" style="margin-top: 10px">加载实测记录中...</p>

    <div v-else-if="latest" style="margin-top: 12px">
      <div class="row" style="gap: 10px; align-items: center; flex-wrap: wrap">
        <span :class="['pill', latest.status === 'passed' ? 'ok' : 'fail']">
          {{ latest.status === "passed" ? "实测通过" : "实测未通过" }}
        </span>
        <strong>综合分：{{ latest.overall_score ?? "—" }} / 100</strong>
        <span class="muted small">模式：{{ latest.verifier_mode }}</span>
        <span v-if="latest.model_used" class="muted small">引擎：{{ latest.model_used }}</span>
      </div>
      <p style="margin: 8px 0">{{ latest.summary }}</p>

      <div v-if="Object.keys(latest.dimension_scores || {}).length" class="dims">
        <div v-for="(val, key) in latest.dimension_scores" :key="key" class="dim-item">
          <span class="muted small">{{ DIM_LABELS[key] ?? key }}</span>
          <strong>{{ val }}</strong>
        </div>
      </div>

      <div v-if="latest.case_results?.length" style="margin-top: 10px">
        <details v-for="c in latest.case_results" :key="c.case_id" class="case-box">
          <summary>
            <span :class="c.passed ? 'ok-text' : 'fail-text'">{{ c.passed ? "✓" : "✗" }}</span>
            {{ c.name }}
            <span v-if="c.judge" class="muted small">（裁判 {{ c.judge.overall_score }}/100）</span>
            <span v-if="c.latency_ms" class="muted small"> · {{ c.latency_ms }}ms</span>
          </summary>
          <div class="case-detail">
            <p class="muted small"><strong>输入预览：</strong>{{ c.input_preview }}</p>
            <p v-if="c.error" class="error"><strong>错误：</strong>{{ c.error }}</p>
            <ul v-if="c.assertion_failures?.length" class="error small">
              <li v-for="(f, idx) in c.assertion_failures" :key="idx">{{ f }}</li>
            </ul>
            <p v-if="c.judge" class="small">
              <strong>裁判评语：</strong>{{ c.judge.rationale }}
            </p>
            <ul v-if="c.judge?.improvements?.length" class="muted small">
              <li v-for="(tip, idx) in c.judge.improvements" :key="idx">建议：{{ tip }}</li>
            </ul>
            <pre v-if="c.actual_output" class="output-pre">{{ c.actual_output }}</pre>
          </div>
        </details>
      </div>
    </div>

    <p v-else class="muted small" style="margin-top: 10px">
      当前版本尚未运行过自动化实测。点击右上角按钮执行实测门禁。
    </p>
  </div>
</template>

<style scoped>
.pill {
  display: inline-flex;
  align-items: center;
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  border: 1px solid transparent;
}
.pill.ok {
  background: var(--ok-soft);
  color: var(--ok);
  border-color: rgba(74, 222, 128, 0.35);
}
.pill.fail {
  background: var(--danger-soft);
  color: var(--danger);
  border-color: rgba(248, 113, 113, 0.35);
}
.dims {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 8px;
}
.dim-item {
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  padding: 8px 12px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 96px;
}
.case-box {
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  padding: 8px 12px;
  margin-bottom: 8px;
}
.case-detail {
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--border-subtle);
}
.ok-text {
  color: var(--ok);
  margin-right: 4px;
  font-weight: 700;
}
.fail-text {
  color: var(--danger);
  margin-right: 4px;
  font-weight: 700;
}
.output-pre {
  white-space: pre-wrap;
  max-height: 220px;
  overflow: auto;
  font-size: 12px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--surface-0);
  border: 1px solid var(--border-subtle);
}
.small {
  font-size: 12.5px;
}
.notice {
  color: var(--ok);
  font-size: 13px;
}
</style>
