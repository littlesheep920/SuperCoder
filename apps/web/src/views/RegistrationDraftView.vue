<script setup lang="ts">
/**
 * Registration drafting: description in, reviewable manifest candidate out.
 *
 * The screen exists to make one thing unambiguous: **nothing is registered here.**
 * The server writes nothing, and this view must not let a reader believe otherwise.
 * So it always shows the next step, marks the schema check as a check rather than a
 * save, and offers no button that creates anything.
 *
 * A draft that fails validation is still shown. Hiding it would remove the exact
 * information a person needs to fix it — and the server deliberately returns an
 * invalid draft with errors rather than refusing to show it.
 */

import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { api } from "../api/client";
import type {
  DraftCommitResponse,
  DraftPreviewResponse,
  ExtraFileInput,
  ManifestDraftResponse,
} from "../api/types";
import { useCapabilities } from "../composables/useCapabilities";

const router = useRouter();
const { can } = useCapabilities();

const description = ref("");
const kindHint = ref("");
const bodyContent = ref("");
const bodySourceName = ref("");
const extraFiles = ref<ExtraFileInput[]>([]);
const importedEvalCases = ref<Array<Record<string, unknown>>>([]);
const dragOver = ref(false);
const fileNotice = ref("");

const loading = ref(false);
const error = ref<string | null>(null);
const draft = ref<ManifestDraftResponse | null>(null);

const preview = ref<DraftPreviewResponse | null>(null);
const previewLoading = ref(false);
/** Explicit human confirmation. The commit button stays disabled until checked. */
const confirmed = ref(false);
const commitReason = ref("AI 辅助上传新资源");
const committing = ref(false);
const committed = ref<DraftCommitResponse | null>(null);
const commitError = ref<string | null>(null);

/** Drafting prepares a registration, so it needs the permission to create one. */
const allowed = computed(() => can("resource:create"));

const kinds = ["", "skill", "mcp", "prompt", "agent", "workflow", "tool"] as const;

/**
 * The reviewer edits the manifest directly.
 *
 * Without this the flow deadlocks: the model flags fields it could not infer
 * (``needs_input``), commit refuses while any remain, and a person has no way to
 * supply them. Editing is also what makes "what you approve is what gets written"
 * literal — the committed bytes are exactly what sits in this box.
 */
const manifestText = ref("");
const manifestParseError = ref<string | null>(null);

/** The manifest actually submitted: the edited text when it parses. */
const editedManifest = computed<Record<string, unknown> | null>(() => {
  if (!manifestText.value.trim()) return null;
  try {
    const parsed = JSON.parse(manifestText.value);
    return parsed && typeof parsed === "object" ? (parsed as Record<string, unknown>) : null;
  } catch {
    return null;
  }
});

watch(manifestText, (value) => {
  if (!value.trim()) {
    manifestParseError.value = null;
    return;
  }
  try {
    JSON.parse(value);
    manifestParseError.value = null;
  } catch (cause) {
    manifestParseError.value = `清单不是合法 JSON：${cause instanceof Error ? cause.message : ""}`;
  }
});

/**
 * Commit is reachable only when every precondition holds. Each of these is a
 * separate reason a person might not be allowed to proceed, so the button reports
 * the first unmet one instead of a generic "disabled".
 *
 * ``needs_input`` is no longer a blocker: the editor lets the reviewer supply the
 * missing values, and clearing them is what the field was asking for.
 */
const commitBlockers = computed<string[]>(() => {
  const blockers: string[] = [];
  if (!editedManifest.value) {
    blockers.push(manifestParseError.value ? "清单不是合法 JSON" : "还没有草稿");
  } else if (!previewValid.value) {
    blockers.push("草稿未通过协议校验");
  }
  if (preview.value?.base_present && !preview.value.identical) {
    blockers.push("这会修改一个已存在的资源");
  }
  if (!confirmed.value) blockers.push("尚未勾选确认");
  if (!commitReason.value.trim()) blockers.push("缺少登记原因");
  return blockers;
});

/** Validation of whatever is currently in the editor, refreshed by the watch. */
const previewValid = ref(true);

const canCommit = computed(() => allowed.value && commitBlockers.value.length === 0);

/**
 * Re-preview whenever the edited manifest changes. Preview writes nothing, so it
 * is safe to call on every edit and keeps the diff honest as the reviewer types.
 */
let previewTimer: ReturnType<typeof setTimeout> | null = null;
watch(
  editedManifest,
  (manifest) => {
    committed.value = null;
    confirmed.value = false;
    if (previewTimer) clearTimeout(previewTimer);
    if (!manifest) {
      preview.value = null;
      return;
    }
    // Debounce: a person typing JSON should not fire a request per keystroke.
    previewTimer = setTimeout(async () => {
      previewLoading.value = true;
      try {
        const result = await api.previewDraft({ manifest });
        preview.value = result;
        previewValid.value = result.validation_valid;
      } catch (cause) {
        preview.value = null;
        commitError.value = cause instanceof Error ? cause.message : "无法生成差异";
      } finally {
        previewLoading.value = false;
      }
    }, 400);
  },
  { immediate: true },
);

/** Seed the editor from each new draft. */
watch(
  () => draft.value?.manifest,
  (manifest) => {
    manifestText.value = manifest ? JSON.stringify(manifest, null, 2) : "";
  },
);

const canGenerate = computed(
  () => allowed.value && !loading.value && (Boolean(description.value.trim()) || Boolean(bodyContent.value.trim())),
);

function inferKindFromName(filename: string): string {
  const lower = filename.toLowerCase();
  if (lower === "skill.md") return "skill";
  if (lower === "prompt.md") return "prompt";
  if (lower === "agent.md") return "agent";
  if (lower === "mcp.md") return "mcp";
  if (lower === "workflow.md") return "workflow";
  if (lower.endsWith(".py")) return "tool";
  return "";
}

async function handleFiles(fileList: FileList | null): Promise<void> {
  if (!fileList || fileList.length === 0) return;
  const files = Array.from(fileList);
  let loadedCount = 0;
  fileNotice.value = "";
  error.value = null;

  for (const file of files) {
    if (file.size > 200_000) {
      error.value = `文件 ${file.name} 超过 200KB 文本上限，请精简后再上传。`;
      continue;
    }
    const text = await file.text();
    const rawRelPath = (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name;
    const parts = rawRelPath.replace(/\\/g, "/").split("/").filter(Boolean);
    const cleanPath = parts.length > 1 ? parts.slice(1).join("/") : parts[0] || file.name;
    const baseName = cleanPath.split("/").pop() || file.name;

    if (baseName.toLowerCase() === "resource.yaml" || baseName.toLowerCase() === "resource.yml") {
      continue;
    }
    if (baseName.toLowerCase() === "eval_cases.json") {
      try {
        const parsed = JSON.parse(text);
        const list = Array.isArray(parsed) ? parsed : Array.isArray(parsed?.cases) ? parsed.cases : [];
        if (list.length > 0) {
          importedEvalCases.value = list;
          loadedCount += 1;
          continue;
        }
      } catch {
        // treat as extra file
      }
    }

    if (!bodyContent.value.trim() || files.length === 1) {
      bodyContent.value = text;
      bodySourceName.value = file.name;
      if (!kindHint.value) {
        const guessed = inferKindFromName(baseName);
        if (guessed) kindHint.value = guessed;
      }
      loadedCount += 1;
    } else {
      const idx = extraFiles.value.findIndex((f) => f.path === cleanPath);
      if (idx >= 0) {
        extraFiles.value[idx].content = text;
      } else {
        extraFiles.value.push({ path: cleanPath, content: text });
      }
      loadedCount += 1;
    }
  }
  if (loadedCount > 0) {
    fileNotice.value = `已加载 ${loadedCount} 个文件，AI 将直接读取文件内容来生成规范清单，提交时也会一并上传真实文件。`;
  }
}

function onFileChange(event: Event): void {
  const input = event.target as HTMLInputElement;
  void handleFiles(input.files);
  input.value = "";
}

function onDrop(event: DragEvent): void {
  dragOver.value = false;
  void handleFiles(event.dataTransfer?.files ?? null);
}

function removeExtraFile(index: number): void {
  extraFiles.value.splice(index, 1);
}

function composeDraftDescription(): string {
  const note = description.value.trim();
  const body = bodyContent.value.trim();
  if (!body) return note.slice(0, 3900);
  const parts: string[] = [];
  if (note) parts.push(`补充说明：${note}`);
  if (bodySourceName.value) parts.push(`上传文件名：${bodySourceName.value}`);
  if (extraFiles.value.length) {
    parts.push(`附带文件：${extraFiles.value.map((f) => f.path).join(", ")}`);
  }
  const header = parts.join("\n");
  const budget = Math.max(400, 3850 - header.length);
  const excerpt = body.length > budget ? `${body.slice(0, budget)}\n...(已截断，提交时将写入完整原文)` : body;
  return `${header ? `${header}\n\n` : ""}文件内容如下，请据此提取完整的资源清单：\n${excerpt}`.slice(0, 3950);
}

async function submit(): Promise<void> {
  if (!canGenerate.value) return;
  loading.value = true;
  error.value = null;
  draft.value = null;
  commitError.value = null;
  try {
    draft.value = await api.draftManifest({
      description: composeDraftDescription(),
      kind_hint: kindHint.value,
    });
  } catch (cause) {
    error.value = cause instanceof Error ? cause.message : "生成草稿失败";
  } finally {
    loading.value = false;
  }
}

async function commit(): Promise<void> {
  const manifest = editedManifest.value;
  if (!manifest || !canCommit.value || committing.value) return;
  committing.value = true;
  commitError.value = null;
  try {
    const cleanedExtras = extraFiles.value
      .filter((f) => f.path.trim())
      .map((f) => ({ path: f.path.trim(), content: f.content }));
    // Send exactly what is in the editor + uploaded real file content.
    committed.value = await api.commitDraft({
      manifest,
      reason: commitReason.value.trim(),
      confirmed: true,
      body: bodyContent.value.trim() ? bodyContent.value : undefined,
      eval_cases: importedEvalCases.value.length ? importedEvalCases.value : undefined,
      extra_files: cleanedExtras.length ? cleanedExtras : undefined,
    });
  } catch (cause) {
    commitError.value = describeCommitFailure(cause);
  } finally {
    committing.value = false;
  }
}

function openCommittedDetail(): void {
  if (committed.value) {
    void router.push(`/resources/${committed.value.resource_id}`);
  }
}

/**
 * Explain a commit failure in terms the reviewer can act on.
 *
 * The server's `detail` is precise but written for an operator ("requires a
 * writable managed Git repository"). A person on this screen needs to know
 * whether to retry, ask an admin, or fix the draft, so the status code decides
 * the message while the raw detail is kept alongside it.
 */
function describeCommitFailure(cause: unknown): string {
  const status = (cause as { status?: number } | null)?.status;
  const detail = cause instanceof Error ? cause.message : "";
  const suffix = detail ? `（${detail}）` : "";
  if (status === 503) {
    return `提交未执行：服务端当前没有可写存储（MySQL 未启用或 Git 为只读），草稿没有被写入。${suffix}`;
  }
  if (status === 422) {
    return `提交被拒绝：清单未通过服务端校验。${suffix}`;
  }
  if (status === 403) {
    return "提交被拒绝：当前身份没有创建资源的权限。";
  }
  return detail || "提交失败";
}

function reset(): void {
  description.value = "";
  kindHint.value = "";
  bodyContent.value = "";
  bodySourceName.value = "";
  extraFiles.value = [];
  importedEvalCases.value = [];
  fileNotice.value = "";
  draft.value = null;
  manifestText.value = "";
  manifestParseError.value = null;
  preview.value = null;
  committed.value = null;
  confirmed.value = false;
  commitReason.value = "AI 辅助上传新资源";
  error.value = null;
  commitError.value = null;
}
</script>

<template>
  <section class="draft">
    <header class="page-head">
      <div>
        <h2>AI 上传</h2>
        <p class="hint">
          上传你的本地文件（Prompt / Skill / Python 工具 / MCP 说明），或用大白话描述需求，AI 会自动帮你提取规范清单；核对确认后连同真实文件一起保存为草稿。
        </p>
      </div>
      <router-link to="/register" class="switch-link">
        想直接填表上传？切换到手动上传 →
      </router-link>
    </header>

    <div v-if="!allowed" class="notice readonly">
      当前身份没有上传资源的权限，无法使用 AI 上传。界面按只读渲染，服务端仍会拒绝越权请求。
    </div>

    <form class="ask" @submit.prevent="submit">
      <label>上传本地文件（可选，推荐直接拖入你的 Skill / Prompt / 工具脚本）</label>
      <div
        class="dropzone"
        :class="{ over: dragOver }"
        @dragover.prevent="dragOver = true"
        @dragleave.prevent="dragOver = false"
        @drop.prevent="onDrop"
      >
        <div class="dropzone-main">
          <strong>拖拽文件到这里，或点击选择本地文件</strong>
          <span class="note" style="margin: 0">
            AI 会直接读取文件内容生成清单，确认提交时也会把这些真实文件一并入库（不再生成占位符）。
          </span>
        </div>
        <label class="file-btn">
          选择文件
          <input type="file" multiple :disabled="!allowed || loading" @change="onFileChange" />
        </label>
      </div>

      <p v-if="fileNotice" class="notice ok">{{ fileNotice }}</p>

      <div v-if="bodyContent || extraFiles.length" class="attached-summary">
        <span v-if="bodyContent" class="file-pill">
          主文件：{{ bodySourceName || "已填正文" }}（{{ bodyContent.length }} 字）
        </span>
        <span v-for="(f, idx) in extraFiles" :key="idx" class="file-pill">
          附件：{{ f.path }}
          <button type="button" class="pill-x" @click="removeExtraFile(idx)">×</button>
        </span>
        <span v-if="importedEvalCases.length" class="file-pill">
          测试样例：{{ importedEvalCases.length }} 条
        </span>
      </div>

      <label for="description">补充说明（若已上传文件可留空，或补充适用阶段/背景）</label>
      <textarea
        id="description"
        v-model="description"
        rows="3"
        placeholder="例如：这是我们后端接口评审用的 Skill，重点检查 REST 规范和向后兼容性，希望在 Claude Code 和 Cursor 里用。"
        :disabled="!allowed || loading"
      />
      <label for="kind">资源类型（可选，留空由 AI 判断）</label>
      <select id="kind" v-model="kindHint" :disabled="!allowed || loading">
        <option v-for="kind in kinds" :key="kind" :value="kind">
          {{ kind === "" ? "由 AI 自动判断" : kind }}
        </option>
      </select>
      <div class="actions">
        <button type="submit" :disabled="!canGenerate">
          {{ loading ? "AI 解析生成中…" : "AI 生成清单草稿" }}
        </button>
        <button type="button" class="ghost" :disabled="loading" @click="reset">清空</button>
      </div>
    </form>

    <p v-if="error" class="notice error">{{ error }}</p>

    <div v-if="draft" class="result">
      <p class="not-created">
        {{ draft.next_step }}
      </p>

      <p v-if="draft.degraded.length" class="notice degraded">
        降级运行：{{ draft.degraded.join("、") }}
      </p>

      <!-- A draft that would fail CI is shown with its exact errors. -->
      <div v-if="!draft.validation.valid" class="validation invalid">
        <h3>草稿未通过协议校验</h3>
        <ul>
          <li v-for="item in draft.validation.errors" :key="item"><code>{{ item }}</code></li>
        </ul>
        <p class="note">请修正后再提交。这份草稿现在提交会被服务端拒绝。</p>
      </div>
      <div v-else class="validation valid">
        <h3>草稿通过协议校验</h3>
        <p class="note">校验通过不代表已登记，仍需人工确认字段内容。</p>
      </div>

      <div v-if="draft.needs_input.length" class="needs">
        <h3>需要你补充</h3>
        <ul>
          <li v-for="item in draft.needs_input" :key="item"><code>{{ item }}</code></li>
        </ul>
      </div>

      <details v-if="draft.warnings.length" class="warnings">
        <summary>提示（{{ draft.warnings.length }} 条）</summary>
        <ul>
          <li v-for="item in draft.warnings" :key="item">{{ item }}</li>
        </ul>
      </details>

      <div v-if="draft.manifest" class="manifest">
        <h3>清单草稿</h3>
        <p v-if="draft.needs_input.length" class="note">
          补充标注的字段后再提交。可直接编辑下面的内容，提交的是你修改后的版本。
        </p>
        <textarea
          v-model="manifestText"
          class="manifest-editor"
          spellcheck="false"
          rows="18"
          :disabled="committing"
        />
        <p v-if="manifestParseError" class="notice error">{{ manifestParseError }}</p>
      </div>

      <!-- Diff: what committing would actually change. -->
      <div v-if="draft.manifest" class="diff-block">
        <h3>提交后会有什么变化</h3>
        <p v-if="previewLoading" class="note">正在计算差异…</p>
        <template v-else-if="preview">
          <p v-if="!preview.base_present" class="note new-resource">
            这是<strong>新资源</strong>：当前没有同名的可见资源。
          </p>
          <p v-else-if="preview.identical" class="note">
            与现有资源 <code>{{ preview.existing_resource_id }}</code> 完全相同。
          </p>
          <p v-else class="note replace-warning">
            这会<strong>修改已存在的资源</strong>
            <code>{{ preview.existing_resource_id }}</code>
            （当前版本 v{{ preview.existing_version }}）。
          </p>

          <details v-if="preview.unified_diff" class="unified">
            <summary>统一差异</summary>
            <pre>{{ preview.unified_diff }}</pre>
          </details>

          <ul v-if="preview.changed_paths.length || preview.added_paths.length || preview.removed_paths.length" class="paths">
            <li v-for="path in preview.changed_paths" :key="`c-${path}`" class="changed">改 {{ path }}</li>
            <li v-for="path in preview.added_paths" :key="`a-${path}`" class="added">增 {{ path }}</li>
            <li v-for="path in preview.removed_paths" :key="`r-${path}`" class="removed">删 {{ path }}</li>
          </ul>
        </template>
        <p v-else class="note">无法获取差异。</p>
      </div>

      <!-- Commit: the only action that writes. -->
      <div v-if="draft.manifest" class="commit-block">
        <h3>确认并上传</h3>

        <div v-if="committed" class="notice created">
          已上传资源 <code>{{ committed.resource_id }}</code>（版本 v{{ committed.version }}，
          状态 <code>{{ committed.created_status }}</code>）。<br />
          {{ committed.next_step }}
          <div style="margin-top: 10px; display: flex; gap: 8px; flex-wrap: wrap">
            <button type="button" class="primary" @click="openCommittedDetail">
              前往资源详情运行自动测试 →
            </button>
            <button type="button" @click="reset">继续上传下一个</button>
          </div>
        </div>

        <template v-else>
          <p class="note">
            提交会把清单与下方文件内容写入仓库并保存为<strong>草稿版本</strong>，之后可在资源详情页点击「运行测试」并发布。
          </p>

          <label for="body-editor">
            资源正文内容（{{ bodyContent.trim() ? "将写入真实文件" : "当前为空，建议选择本地文件或直接粘贴内容，否则将写入占位符" }}）
          </label>
          <textarea
            id="body-editor"
            v-model="bodyContent"
            class="manifest-editor"
            rows="8"
            placeholder="可直接粘贴 Prompt / Skill / 工具脚本正文，或点下方按钮选择文件…"
            :disabled="committing"
          />
          <div style="margin-top: 6px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap">
            <label class="file-btn" style="margin: 0; font-size: 12px; padding: 4px 10px">
              + 选择/追加本地文件
              <input type="file" multiple :disabled="committing" @change="onFileChange" />
            </label>
            <span v-if="extraFiles.length" class="note" style="margin: 0">
              已附带 {{ extraFiles.length }} 个额外文件：{{ extraFiles.map((f) => f.path).join("、") }}
            </span>
          </div>

          <label for="reason">上传备注</label>
          <input
            id="reason"
            v-model="commitReason"
            type="text"
            placeholder="例如：团队内部 SQL 检查工具，已在代码评审中试用"
            :disabled="committing"
          />

          <label class="confirm">
            <input v-model="confirmed" type="checkbox" :disabled="committing" />
            我已核对上面的清单、文件内容与差异，确认上传
          </label>

          <p v-if="commitBlockers.length" class="note blockers">
            还不能提交：{{ commitBlockers.join("；") }}
          </p>

          <button type="button" class="primary" :disabled="!canCommit || committing" @click="commit">
            {{ committing ? "上传中…" : "确认并上传" }}
          </button>
        </template>

        <p v-if="commitError" class="notice error">{{ commitError }}</p>
      </div>

      <p v-if="draft.model" class="meta">生成模型：{{ draft.model }}</p>
    </div>
  </section>
</template>

<style scoped>
.draft {
  display: flex;
  flex-direction: column;
  gap: 16px;
  max-width: 960px;
}
.page-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 12px;
  flex-wrap: wrap;
}
.page-head h2 {
  margin: 0;
}
.switch-link {
  font-size: 13px;
  font-weight: 500;
  color: var(--accent);
  text-decoration: none;
}
.switch-link:hover {
  text-decoration: underline;
}
.dropzone {
  border: 1.5px dashed var(--border-strong);
  border-radius: var(--radius-md);
  background: var(--surface-2);
  padding: 12px 14px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}
.dropzone.over {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.dropzone-main {
  display: flex;
  flex-direction: column;
  gap: 2px;
  flex: 1;
  min-width: 240px;
}
.file-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 6px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--accent);
  background: var(--surface-1);
  color: var(--accent);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  margin: 0;
}
.file-btn input[type="file"] {
  display: none;
}
.attached-summary {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin: 4px 0 6px;
}
.file-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  padding: 3px 9px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
  font-family: var(--font-mono);
}
.pill-x {
  border: none;
  background: transparent;
  color: inherit;
  padding: 0 2px;
  cursor: pointer;
  font-weight: 700;
}
.notice.ok {
  background: var(--ok-soft);
  border: 1px solid rgba(46, 125, 86, 0.3);
  color: var(--ok);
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
.actions button[type="submit"],
.commit-block button[type="submit"],
.commit-block button.primary {
  background: var(--accent);
  border-color: var(--accent);
  color: var(--accent-fg);
  font-weight: 600;
}
.actions button[type="submit"]:hover:not(:disabled),
.commit-block button[type="submit"]:hover:not(:disabled),
.commit-block button.primary:hover:not(:disabled) {
  background: var(--accent-hover);
  border-color: var(--accent-hover);
}
.notice {
  margin: 0;
  padding: 10px 14px;
  border-radius: var(--radius-md);
  font-size: 13px;
}
.notice.error {
  background: var(--danger-soft);
  border: 1px solid rgba(248, 113, 113, 0.4);
  color: var(--danger);
}
.notice.readonly {
  background: var(--surface-2);
  border: 1px solid var(--border-strong);
  color: var(--text-2);
}
.notice.degraded {
  background: var(--warn-soft);
  border: 1px solid rgba(251, 191, 36, 0.4);
  color: var(--warn);
}
.result {
  display: flex;
  flex-direction: column;
  gap: 14px;
}
.not-created {
  margin: 0;
  padding: 10px 14px;
  border-radius: var(--radius-md);
  background: var(--info-soft);
  border: 1px solid rgba(96, 165, 250, 0.35);
  color: var(--info);
  font-weight: 500;
}
.validation h3,
.needs h3,
.manifest h3 {
  margin: 0 0 6px;
  font-size: 14px;
}
.validation.invalid {
  border: 1px solid rgba(248, 113, 113, 0.4);
  background: var(--danger-soft);
  border-radius: var(--radius-md);
  padding: 12px 16px;
  color: var(--danger);
}
.validation.valid {
  border: 1px solid rgba(74, 222, 128, 0.4);
  background: var(--ok-soft);
  border-radius: var(--radius-md);
  padding: 12px 16px;
  color: var(--ok);
}
.validation.invalid h3,
.validation.valid h3 {
  color: inherit;
}
.validation ul,
.needs ul,
.warnings ul {
  margin: 6px 0;
  padding-left: 18px;
}
.note {
  margin: 6px 0 0;
  font-size: 12.5px;
  color: var(--text-2);
}
.manifest-editor {
  width: 100%;
  margin: 0;
  padding: 12px 14px;
  background: var(--surface-0);
  color: var(--text-1);
  border: 1px solid var(--border-strong);
  border-radius: var(--radius-md);
  font-family: var(--font-mono);
  font-size: 12.5px;
  line-height: 1.55;
  resize: vertical;
  white-space: pre;
  overflow-x: auto;
}
.manifest pre {
  margin: 0;
  padding: 12px 14px;
  background: var(--surface-0);
  color: var(--text-1);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  overflow-x: auto;
  font-size: 12.5px;
  line-height: 1.55;
}
.warnings summary {
  cursor: pointer;
  color: var(--text-2);
}
.meta {
  margin: 0;
  font-size: 12px;
  color: var(--text-3);
}
.diff-block h3,
.commit-block h3 {
  margin: 0 0 6px;
  font-size: 14px;
}
.diff-block,
.commit-block {
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-lg);
  padding: 16px 18px;
  background: var(--surface-1);
  box-shadow: var(--shadow-1);
}
.note.new-resource {
  color: var(--ok);
}
.note.replace-warning {
  color: var(--warn);
  font-weight: 600;
}
.unified pre {
  margin: 8px 0 0;
  padding: 10px 12px;
  background: var(--surface-0);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  overflow-x: auto;
  font-size: 12px;
  line-height: 1.5;
  max-height: 18rem;
  white-space: pre-wrap;
  word-break: break-word;
}
.unified summary {
  cursor: pointer;
  color: var(--text-2);
  font-size: 12.5px;
}
.paths {
  margin: 8px 0 0;
  padding-left: 18px;
  font-size: 12.5px;
  font-family: var(--font-mono);
}
.paths .changed {
  color: var(--warn);
}
.paths .added {
  color: var(--ok);
}
.paths .removed {
  color: var(--danger);
}
.commit-block label {
  display: block;
  font-size: 12.5px;
  font-weight: 600;
  margin: 8px 0 4px;
}
.commit-block input[type="text"] {
  width: 100%;
}
.commit-block label.confirm {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 400;
  margin: 12px 0 8px;
  color: var(--text-1);
}
.note.blockers {
  color: var(--warn);
}
.notice.created {
  background: var(--ok-soft);
  border: 1px solid rgba(74, 222, 128, 0.4);
  color: var(--ok);
}
</style>
