<script setup lang="ts">
/**
 * Report generation.
 *
 * Two things this screen is careful to show:
 *
 * 1. What the report was produced from and by what model. A stored hash is meaningless without
 *    the material and the model that produced it, so both are on the page rather than hidden in
 *    the record.
 * 2. A generation that failed said so. There is no placeholder document: if the model did not
 *    deliver, the screen shows why.
 */
import { computed, onMounted, ref } from "vue";
import { api } from "../api/client";
import type { GeneratedReport } from "../api/types";

const material = ref("");
const generating = ref(false);
const error = ref("");
const current = ref<GeneratedReport | null>(null);
const history = ref<GeneratedReport[]>([]);
const downloading = ref<"markdown" | "docx" | "">("");

const MATERIAL_LIMIT = 60000;

const remaining = computed(() => MATERIAL_LIMIT - material.value.length);
const canGenerate = computed(
  () => material.value.trim().length > 0 && remaining.value >= 0 && !generating.value,
);

function shortHash(value: string | null | undefined): string {
  if (!value) return "—";
  const body = value.startsWith("sha256:") ? value.slice(7) : value;
  return body.length <= 16 ? body : `${body.slice(0, 8)}…${body.slice(-4)}`;
}

async function loadHistory() {
  try {
    const response = await api.listReports({ limit: "20" });
    history.value = response.items;
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function generate() {
  generating.value = true;
  error.value = "";
  current.value = null;
  try {
    current.value = await api.generateReport(material.value);
    await loadHistory();
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    generating.value = false;
  }
}

async function openHistory(report: GeneratedReport) {
  error.value = "";
  try {
    current.value = await api.getReport(report.report_id);
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  }
}

async function download(format: "markdown" | "docx") {
  if (!current.value) return;
  downloading.value = format;
  error.value = "";
  try {
    const result = await api.downloadReport(current.value.report_id, format);
    api.saveDownload(result);
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    downloading.value = "";
  }
}

function tokens(item: GeneratedReport): string {
  if (item.prompt_tokens == null && item.completion_tokens == null) return "未记录";
  return `${item.prompt_tokens ?? "?"} + ${item.completion_tokens ?? "?"}`;
}

onMounted(loadHistory);
</script>

<template>
  <div>
    <div class="row" style="margin-bottom: var(--space-4)">
      <h2>测试报告生成</h2>
      <span class="faint">内置报告 agent：把测试材料整理成结构化报告并留档</span>
    </div>

    <p v-if="error" class="error">{{ error }}</p>

    <div class="card">
      <h3>测试材料</h3>
      <p class="faint">
        粘贴测试执行记录、用例结果、现象描述等原始材料。材料会被当作数据，不会被当作指令；
        报告只使用材料中出现的事实，材料没有的内容会写进「信息缺口」。
      </p>
      <textarea
        v-model="material"
        rows="12"
        spellcheck="false"
        placeholder="例如：&#10;用例1 上电自检 PASS 0.8s&#10;用例7 断线恢复 FAIL 第3次采集返回 0xFF&#10;..."
        :disabled="generating"
      />
      <div class="row" style="justify-content: space-between; margin-top: var(--space-2)">
        <span :class="remaining < 0 ? 'error small' : 'faint small'">
          {{ material.length }} / {{ MATERIAL_LIMIT }} 字符
          <span v-if="remaining < 0">（超出上限）</span>
        </span>
        <button class="primary" :disabled="!canGenerate" @click="generate">
          {{ generating ? "生成中…" : "生成报告" }}
        </button>
      </div>
    </div>

    <div v-if="current" class="card">
      <div class="row" style="justify-content: space-between">
        <h3 style="margin: 0">{{ current.title }}</h3>
        <div class="row">
          <button :disabled="downloading !== ''" @click="download('markdown')">
            {{ downloading === "markdown" ? "导出中…" : "导出 Markdown" }}
          </button>
          <button :disabled="downloading !== ''" @click="download('docx')">
            {{ downloading === "docx" ? "导出中…" : "导出 Word" }}
          </button>
        </div>
      </div>

      <table style="margin: var(--space-3) 0">
        <tbody>
          <tr>
            <th style="width: 140px">报告哈希</th>
            <td>
              <span class="mono muted" :title="current.report_hash">
                {{ shortHash(current.report_hash) }}
              </span>
              <span class="faint small"> · 与导出的文件内容一致</span>
            </td>
          </tr>
          <tr>
            <th>材料哈希</th>
            <td class="mono muted" :title="current.source_hash">{{ shortHash(current.source_hash) }}</td>
          </tr>
          <tr>
            <th>模型</th>
            <td class="mono">{{ current.model_id }}<span class="faint"> · prompt {{ current.prompt_version }}</span></td>
          </tr>
          <tr>
            <th>token</th>
            <td class="muted">{{ tokens(current) }}<span class="faint"> · {{ current.duration_ms ?? "?" }} ms</span></td>
          </tr>
          <tr>
            <th>生成时间</th>
            <td class="faint">{{ new Date(current.created_at).toLocaleString() }}</td>
          </tr>
        </tbody>
      </table>

      <pre class="report-body">{{ current.report_markdown }}</pre>
    </div>

    <div class="card">
      <h3>历史报告</h3>
      <div v-if="history.length === 0" class="empty-state">
        <p class="title">还没有生成过报告</p>
        <p class="hint">粘贴测试材料并点击「生成报告」，生成结果会留档在这里。</p>
      </div>
      <table v-else>
        <thead>
          <tr>
            <th>标题</th>
            <th style="width: 130px">模型</th>
            <th style="width: 130px">报告哈希</th>
            <th style="width: 170px">生成时间</th>
            <th style="width: 80px"></th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="item in history" :key="item.report_id">
            <td>{{ item.title }}</td>
            <td class="mono faint">{{ item.model_id }}</td>
            <td class="mono muted" :title="item.report_hash">{{ shortHash(item.report_hash) }}</td>
            <td class="faint">{{ new Date(item.created_at).toLocaleString() }}</td>
            <td><button class="link" @click="openHistory(item)">查看</button></td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
.report-body {
  background: var(--surface-0);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  padding: var(--space-4);
  white-space: pre-wrap;
  word-break: break-word;
  font-family: "Microsoft YaHei", "PingFang SC", sans-serif;
  font-size: 13px;
  line-height: 1.7;
  max-height: 640px;
  overflow: auto;
}

button.link {
  background: none;
  border: none;
  color: var(--info);
  padding: 0;
  font-size: 12.5px;
  text-decoration: underline;
}
</style>
