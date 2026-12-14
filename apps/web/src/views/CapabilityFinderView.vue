<script setup lang="ts">
/**
 * Capability discovery: ask a question, get either grounded recommendations or an
 * auditable refusal.
 *
 * Two things this screen must never do:
 *
 * 1. **Present a refusal as a failure.** `answered: false` is a real answer. The
 *    screen shows the reason and the candidate list that was considered, because a
 *    refusal the user cannot inspect is indistinguishable from a bug.
 * 2. **Hide degradation.** When the model is unavailable the server answers from a
 *    heuristic that only fires on a clear score gap. That is reported, not hidden,
 *    so a reader can tell a judged answer from a heuristic one.
 */

import { computed, ref } from "vue";
import { api } from "../api/client";
import type { DiscoveryResponse } from "../api/types";
import { useCapabilities } from "../composables/useCapabilities";

const { can } = useCapabilities();

const question = ref("");
const context = ref("");
const loading = ref(false);
const error = ref<string | null>(null);
const result = ref<DiscoveryResponse | null>(null);

/** Discovery reads the corpus; it never mutates, so `search:use` is the gate. */
const allowed = computed(() => can("search:use"));

async function submit(): Promise<void> {
  if (!question.value.trim() || loading.value) return;
  loading.value = true;
  error.value = null;
  result.value = null;
  try {
    result.value = await api.recommend({
      question: question.value.trim(),
      context: context.value.trim(),
    });
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : "请求失败";
  } finally {
    loading.value = false;
  }
}

function reset(): void {
  question.value = "";
  context.value = "";
  result.value = null;
  error.value = null;
}
</script>

<template>
  <section class="discovery">
    <header>
      <h2>能力发现</h2>
      <p class="hint">
        用自然语言描述你的需求，系统会在你有权访问的能力范围内给出推荐，并在没有合适能力时明确拒绝。
      </p>
    </header>

    <div v-if="!allowed" class="notice readonly">
      当前身份没有检索权限，无法使用能力发现。界面按只读渲染，服务端仍会拒绝越权请求。
    </div>

    <form class="ask" @submit.prevent="submit">
      <label for="question">你想要什么能力？</label>
      <textarea
        id="question"
        v-model="question"
        rows="3"
        placeholder="例如：帮我找一个能审查代码改动的能力，要给出每个问题的证据"
        :disabled="!allowed || loading"
      />
      <label for="context">补充信息（可选）</label>
      <textarea
        id="context"
        v-model="context"
        rows="2"
        placeholder="例如：我们用的是 TypeScript，只在合并前跑"
        :disabled="!allowed || loading"
      />
      <div class="actions">
        <button type="submit" :disabled="!allowed || loading || !question.trim()">
          {{ loading ? "检索中…" : "查找能力" }}
        </button>
        <button type="button" class="ghost" :disabled="loading" @click="reset">清空</button>
      </div>
    </form>

    <p v-if="error" class="notice error">{{ error }}</p>

    <!-- Refusal: a real answer, shown with its evidence. -->
    <div v-if="result && !result.answered" class="refusal">
      <h3>没有找到合适的能力</h3>
      <p class="reason">{{ result.refusal_reason ?? "没有可用的候选能力" }}</p>

      <div v-if="result.clarifying_questions.length" class="questions">
        <p>补充这些信息可能有助于判断：</p>
        <ul>
          <li v-for="item in result.clarifying_questions" :key="item">{{ item }}</li>
        </ul>
      </div>

      <details v-if="result.considered.length" class="considered">
        <summary>已检查的候选（{{ result.considered.length }} 个）</summary>
        <ul>
          <li v-for="item in result.considered" :key="item"><code>{{ item }}</code></li>
        </ul>
      </details>
    </div>

    <!-- Answer: every claim carries the version and hash it came from. -->
    <div v-else-if="result && result.answered" class="answer">
      <h3>推荐（{{ result.recommendations.length }} 个）</h3>
      <ol class="recommendations">
        <li v-for="item in result.recommendations" :key="item.resource_id">
          <div class="title">
            <RouterLink :to="`/resources/${encodeURIComponent(item.resource_id)}`">
              {{ item.resource_id }}
            </RouterLink>
            <span class="kind">{{ item.kind }}</span>
            <span class="version">v{{ item.version }}</span>
          </div>
          <p class="why">{{ item.reason }}</p>
          <p class="evidence">
            依据内容哈希 <code>{{ item.artifact_hash.slice(0, 16) }}…</code>
          </p>
        </li>
      </ol>
    </div>

    <p v-if="result?.degraded.length" class="notice degraded">
      降级运行：{{ result.degraded.join("、") }}。当前结果来自启发式判断，不是模型的完整评估。
    </p>
    <p v-if="result?.model" class="meta">判断模型：{{ result.model }}</p>
  </section>
</template>

<style scoped>
.discovery {
  display: flex;
  flex-direction: column;
  gap: 16px;
  max-width: 960px;
}
.hint {
  color: var(--text-2);
  margin: 4px 0 0;
  font-size: 13px;
}
.ask {
  display: flex;
  flex-direction: column;
  gap: 6px;
  background: var(--surface-1);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-lg);
  padding: 18px 20px;
  box-shadow: var(--shadow-1);
}
.ask label {
  font-weight: 600;
  font-size: 12.5px;
  color: var(--text-2);
}
.ask textarea {
  resize: vertical;
}
.actions {
  display: flex;
  gap: 8px;
  margin-top: 8px;
}
.actions button[type="submit"] {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--accent-fg);
  font-weight: 600;
}
.actions button[type="submit"]:hover:not(:disabled) {
  background: var(--accent-hover);
  border-color: var(--accent-hover);
}
.notice {
  padding: 10px 14px;
  border-radius: var(--radius-md);
  margin: 0;
  font-size: 13px;
  border: 1px solid var(--border-subtle);
}
.notice.error {
  background: var(--danger-soft);
  border-color: rgba(248, 113, 113, 0.4);
  color: var(--danger);
}
.notice.readonly {
  background: var(--surface-2);
  border-color: var(--border-strong);
  color: var(--text-2);
}
.notice.degraded {
  background: var(--warn-soft);
  border-color: rgba(251, 191, 36, 0.4);
  color: var(--warn);
}
.refusal {
  border: 1px solid rgba(251, 191, 36, 0.35);
  background: var(--warn-soft);
  border-radius: var(--radius-lg);
  padding: 14px 18px;
  color: var(--text-1);
}
.refusal h3 {
  margin: 0 0 6px;
  font-size: 14px;
  color: var(--warn);
}
.reason {
  margin: 0 0 10px;
  color: var(--text-1);
}
.questions ul,
.considered ul {
  margin: 6px 0 0;
  padding-left: 18px;
  color: var(--text-2);
}
.considered {
  margin-top: 10px;
}
.considered summary {
  cursor: pointer;
  color: var(--text-2);
  font-size: 12.5px;
}
.answer {
  background: var(--surface-1);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-lg);
  padding: 18px 20px;
  box-shadow: var(--shadow-1);
}
.answer h3 {
  margin: 0 0 12px;
  font-size: 14px;
}
.recommendations {
  margin: 0;
  padding: 0;
  list-style: none;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.recommendations li {
  padding: 12px 14px;
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  border-radius: var(--radius-md);
  transition: border-color 120ms ease;
}
.recommendations li:hover {
  border-color: var(--border-strong);
}
.title {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
}
.title a {
  font-weight: 600;
  color: var(--accent-text);
  text-decoration: none;
}
.title a:hover {
  text-decoration: underline;
}
.kind,
.version {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--info-soft);
  color: var(--info);
  border: 1px solid rgba(96, 165, 250, 0.3);
}
.why {
  margin: 8px 0 4px;
  color: var(--text-1);
  font-size: 13.5px;
}
.evidence {
  margin: 0;
  font-size: 12px;
  color: var(--text-3);
}
.meta {
  margin: 0;
  font-size: 12px;
  color: var(--text-3);
}
</style>
