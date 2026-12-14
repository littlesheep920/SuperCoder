<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { api } from "../api/client";
import type { DraftCommitResponse, ExtraFileInput } from "../api/types";
import { useCapabilities } from "../composables/useCapabilities";

const router = useRouter();
const { can, loaded } = useCapabilities();

type ResourceKind = "prompt" | "skill" | "tool" | "mcp" | "agent" | "workflow";

interface KindOption {
  value: ResourceKind;
  label: string;
  hint: string;
  entrypoint: string;
  accept: string;
  template: string;
}

const KIND_OPTIONS: KindOption[] = [
  {
    value: "prompt",
    label: "Prompt 提示词",
    hint: "系统提示词、任务指令或 Few-shot 模板",
    entrypoint: "PROMPT.md",
    accept: ".md,.txt,.prompt",
    template: `# 角色与目标\n你是一名资深研发工程师，请根据输入内容完成结构化分析。\n\n# 执行步骤\n1. 先梳理核心目标与边界条件\n2. 列出潜在风险与依赖\n3. 输出清晰、可执行的结论清单\n\n# 输出格式\n使用 Markdown 分节输出，包含「结论」「风险」「下一步建议」。\n`,
  },
  {
    value: "skill",
    label: "Skill 技能",
    hint: "完整操作规范、评审清单或工程 SOP",
    entrypoint: "SKILL.md",
    accept: ".md,.txt",
    template: `# 适用场景\n当团队进行接口设计评审或代码审查时使用本技能。\n\n# 检查清单\n- [ ] 接口命名与状态码是否符合团队规范\n- [ ] 鉴权、限流与参数校验是否完整\n- [ ] 异常场景是否有明确降级策略\n\n# 输出要求\n按「阻断项 / 建议项 / 通过项」分类给出修改建议。\n`,
  },
  {
    value: "tool",
    label: "Tool 工具",
    hint: "可执行的 Python 脚本或校验工具（支持附带单测）",
    entrypoint: "tool.py",
    accept: ".py,.sh,.js,.ts,.txt",
    template: `"""示例工程检查工具。"""\n\nfrom __future__ import annotations\n\n\ndef run(text: str) -> dict:\n    lines = [line.strip() for line in text.splitlines() if line.strip()]\n    return {"line_count": len(lines), "ok": len(lines) > 0}\n`,
  },
  {
    value: "mcp",
    label: "MCP 服务",
    hint: "外部工具服务配置与使用说明",
    entrypoint: "MCP.md",
    accept: ".md,.json,.yaml,.yml,.txt",
    template: `# MCP 服务说明\n\n## 启动方式\n配置好运行命令或服务地址后，在 Claude Code / Cursor 中启用即可调用。\n\n## 提供的工具\n- 查询或操作对应业务系统数据\n`,
  },
  {
    value: "agent",
    label: "Agent 智能体",
    hint: "带明确角色定位与执行策略的智能体定义",
    entrypoint: "AGENT.md",
    accept: ".md,.txt,.yaml,.yml",
    template: `# 角色定义\n你是团队的研发协作助手，负责根据上下文输出可落地的工程方案。\n\n# 约束\n- 严禁编造未验证的接口或数据\n- 给出方案时同步列出验证方法\n`,
  },
  {
    value: "workflow",
    label: "Workflow 编排",
    hint: "多步骤自动化流程定义与说明",
    entrypoint: "WORKFLOW.md",
    accept: ".md,.yaml,.yml,.json,.txt",
    template: `# 流程说明\n1. 收集输入上下文\n2. 执行分析与检查\n3. 产出结构化报告供人工确认\n`,
  },
];

const CATEGORY_OPTIONS = [
  { value: "software-development/backend", label: "后端开发" },
  { value: "software-development/frontend", label: "前端开发" },
  { value: "software-development/testing", label: "测试与质量" },
  { value: "software-development/architecture", label: "架构与设计" },
  { value: "software-development/devops", label: "运维与部署" },
  { value: "software-development/documentation", label: "文档与规范" },
  { value: "software-development/security", label: "安全与合规" },
  { value: "software-development/data", label: "数据与 SQL" },
];

const RUNTIME_OPTIONS = [
  { value: "claude-code", label: "Claude Code" },
  { value: "cursor", label: "Cursor" },
  { value: "kiro", label: "Kiro" },
  { value: "dify", label: "Dify" },
  { value: "openai-compatible-agent-runtime", label: "OpenAI 兼容运行时" },
];

interface EvalCaseItem {
  name: string;
  input: string;
  expected_criteria: string;
}

// --- Primary human-friendly upload form state ---
const kind = ref<ResourceKind>("prompt");
const name = ref("");
const slug = ref("");
const slugTouched = ref(false);
const version = ref("1.0.0");
const ownerTeam = ref("engineering");
const description = ref("");
const category = ref("software-development/backend");
const tagsText = ref("");
const runtimes = ref<string[]>(["claude-code", "cursor"]);

// Kind-specific light fields
const promptType = ref<"task" | "system" | "template" | "few-shot">("task");
const skillScenariosText = ref("");
const toolExecMode = ref<"python" | "executable" | "container" | "http">("python");
const mcpTransport = ref<"stdio" | "sse" | "streamable-http">("stdio");
const mcpCommand = ref("python -m apps.mcp_server");
const mcpUrl = ref("https://example.internal/mcp");
const agentRole = ref("");

// Uploaded / edited file content
const bodyContent = ref("");
const bodySourceName = ref("");
const extraFiles = ref<ExtraFileInput[]>([]);
const evalCases = ref<EvalCaseItem[]>([]);
const reason = ref("手动上传新资源");
const dragOver = ref(false);

const loading = ref(false);
const created = ref<DraftCommitResponse | null>(null);
const error = ref("");
const uploadNotice = ref("");

// --- Collapsible advanced JSON mode (legacy direct /v1/resources) ---
const rawManifest = ref("");
const rawArtifacts = ref("");
const rawReason = ref("手动登记");
const rawLoading = ref(false);
const rawMessage = ref("");
const rawError = ref("");

const currentKindOption = computed(
  () => KIND_OPTIONS.find((item) => item.value === kind.value) ?? KIND_OPTIONS[0],
);

function slugify(text: string): string {
  const cleaned = text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64);
  if (cleaned.length >= 2) return cleaned;
  return "";
}

watch(name, (val) => {
  if (!slugTouched.value) {
    const generated = slugify(val);
    if (generated) slug.value = generated;
  }
});

const slugValid = computed(() => /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(slug.value) && slug.value.length >= 2);
const versionValid = computed(() => /^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)/.test(version.value.trim()));

function toggleRuntime(value: string) {
  const idx = runtimes.value.indexOf(value);
  if (idx >= 0) {
    if (runtimes.value.length > 1) runtimes.value.splice(idx, 1);
  } else {
    runtimes.value.push(value);
  }
}

function fillTemplate() {
  bodyContent.value = currentKindOption.value.template;
  bodySourceName.value = `${currentKindOption.value.entrypoint}（示例模板）`;
}

function addEvalCase() {
  evalCases.value.push({
    name: `case-${evalCases.value.length + 1}`,
    input: "",
    expected_criteria: "",
  });
}

function removeEvalCase(index: number) {
  evalCases.value.splice(index, 1);
}

function addBlankExtraFile() {
  const defaultPath = kind.value === "tool" ? "tests/test_tool.py" : "references/notes.md";
  extraFiles.value.push({ path: defaultPath, content: "" });
}

function removeExtraFile(index: number) {
  extraFiles.value.splice(index, 1);
}

function inferKindFromFilename(filename: string): ResourceKind | null {
  const lower = filename.toLowerCase();
  if (lower === "skill.md") return "skill";
  if (lower === "prompt.md") return "prompt";
  if (lower === "agent.md") return "agent";
  if (lower === "mcp.md") return "mcp";
  if (lower === "workflow.md") return "workflow";
  if (lower.endsWith(".py")) return "tool";
  return null;
}

async function handleFiles(fileList: FileList | null, asExtraOnly = false) {
  if (!fileList || fileList.length === 0) return;
  uploadNotice.value = "";
  const files = Array.from(fileList);
  let loadedCount = 0;

  for (const file of files) {
    if (file.size > 200_000) {
      error.value = `文件 ${file.name} 超过 200KB 文本上限，请拆分或精简后再上传。`;
      continue;
    }
    const text = await file.text();
    const rawRelPath = (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name;
    // Strip top-level folder prefix if user picked a folder
    const parts = rawRelPath.replace(/\\/g, "/").split("/").filter(Boolean);
    const cleanPath = parts.length > 1 ? parts.slice(1).join("/") : parts[0] || file.name;
    const baseName = cleanPath.split("/").pop() || file.name;

    if (baseName.toLowerCase() === "resource.yaml" || baseName.toLowerCase() === "resource.yml") {
      uploadNotice.value = "检测到 resource.yaml，已跳过（平台会根据表单自动生成规范清单）。";
      continue;
    }

    if (baseName.toLowerCase() === "eval_cases.json") {
      try {
        const parsed = JSON.parse(text);
        const list = Array.isArray(parsed) ? parsed : Array.isArray(parsed?.cases) ? parsed.cases : [];
        if (list.length > 0) {
          evalCases.value = list.map((item: Record<string, unknown>, idx: number) => ({
            name: String(item.name || `case-${idx + 1}`),
            input: String(item.input || ""),
            expected_criteria: String(item.expected_criteria || item.expected || ""),
          }));
          loadedCount += 1;
          continue;
        }
      } catch {
        // Fall through as extra file if not standard cases JSON
      }
    }

    const isPrimaryCandidate =
      !asExtraOnly &&
      (!bodyContent.value.trim() ||
        baseName.toLowerCase() === currentKindOption.value.entrypoint.toLowerCase() ||
        files.length === 1);

    if (isPrimaryCandidate && !asExtraOnly) {
      const guessed = inferKindFromFilename(baseName);
      if (guessed && !bodyContent.value.trim()) {
        kind.value = guessed;
      }
      bodyContent.value = text;
      bodySourceName.value = file.name;
      if (!name.value.trim()) {
        name.value = baseName.replace(/\.[^.]+$/, "");
      }
      if (!slug.value.trim()) {
        const autoSlug = slugify(baseName.replace(/\.[^.]+$/, ""));
        if (autoSlug) slug.value = autoSlug;
      }
      loadedCount += 1;
    } else {
      const existingIdx = extraFiles.value.findIndex((f) => f.path === cleanPath);
      if (existingIdx >= 0) {
        extraFiles.value[existingIdx].content = text;
      } else {
        extraFiles.value.push({ path: cleanPath, content: text });
      }
      loadedCount += 1;
    }
  }

  if (loadedCount > 0) {
    error.value = "";
    uploadNotice.value = `已读取 ${loadedCount} 个文件，可在下方检查或编辑内容后提交。`;
  }
}

function onPrimaryFileChange(event: Event) {
  const input = event.target as HTMLInputElement;
  void handleFiles(input.files, false);
  input.value = "";
}

function onExtraFileChange(event: Event) {
  const input = event.target as HTMLInputElement;
  void handleFiles(input.files, true);
  input.value = "";
}

function onDrop(event: DragEvent) {
  dragOver.value = false;
  void handleFiles(event.dataTransfer?.files ?? null, false);
}

function buildManifest(): Record<string, unknown> {
  const parsedTags = Array.from(
    new Set(
      tagsText.value
        .split(/[,，\s]+/)
        .map((t) => t.trim())
        .filter(Boolean),
    ),
  );
  const cleanSlug = slug.value.trim();
  const cleanName = name.value.trim();
  const cleanDesc = description.value.trim();
  const cleanTeam = slugify(ownerTeam.value) || "engineering";

  const manifest: Record<string, unknown> = {
    schema_version: "1",
    kind: kind.value,
    slug: cleanSlug,
    name: cleanName,
    version: version.value.trim() || "1.0.0",
    description: cleanDesc,
    aliases: [],
    tags: parsedTags.length ? parsedTags : [kind.value],
    categories: [category.value],
    runtimes: runtimes.value.length ? [...runtimes.value] : ["claude-code"],
    inputs: [
      {
        name: "request",
        type: "text",
        required: true,
        description: "任务上下文或输入数据",
      },
    ],
    outputs: [
      {
        name: "result",
        type: "text",
        required: true,
        description: "执行输出结果",
      },
    ],
    permissions: [],
    dependencies: [],
    entrypoint: currentKindOption.value.entrypoint,
    status: "draft",
    owner_team: cleanTeam,
  };

  if (kind.value === "prompt") {
    manifest.prompt = {
      prompt_type: promptType.value,
      variables: [],
      models: ["deepseek-chat"],
    };
  } else if (kind.value === "skill") {
    const scenarios = skillScenariosText.value
      .split(/\n+/)
      .map((s) => s.trim())
      .filter(Boolean);
    manifest.skill = {
      scenarios: scenarios.length ? Array.from(new Set(scenarios)) : [cleanDesc],
      constraints: [],
    };
  } else if (kind.value === "tool") {
    manifest.tool = {
      execution_mode: toolExecMode.value,
      parameters_schema: { type: "object", properties: {} },
      returns_schema: { type: "object", properties: {} },
      deterministic: true,
      timeout_seconds: 30,
    };
  } else if (kind.value === "mcp") {
    const mcpSpec: Record<string, unknown> = {
      transport: mcpTransport.value,
      tools: [
        {
          name: cleanSlug,
          description: cleanDesc,
        },
      ],
      config_schema: { type: "object", properties: {} },
    };
    if (mcpTransport.value === "stdio") {
      const cmdParts = mcpCommand.value.trim().split(/\s+/).filter(Boolean);
      mcpSpec.command = cmdParts.length ? cmdParts : ["python", "-m", "mcp_server"];
    } else {
      mcpSpec.url = mcpUrl.value.trim() || "https://example.internal/mcp";
    }
    manifest.mcp = mcpSpec;
  } else if (kind.value === "agent") {
    manifest.agent = {
      role: agentRole.value.trim() || cleanDesc,
      model: { provider: "deepseek", model_id: "deepseek-chat" },
      tools: [],
      context_strategy: "stateless",
    };
  } else if (kind.value === "workflow") {
    manifest.workflow = {
      nodes: [
        { id: "step-input", type: "input" },
        { id: "step-output", type: "output" },
      ],
      edges: [{ from: "step-input", to: "step-output" }],
      retry_policy: { max_attempts: 2, backoff: "fixed" },
      approval_gates: [],
    };
  }

  return manifest;
}

const formErrors = computed<string[]>(() => {
  const issues: string[] = [];
  if (!name.value.trim()) issues.push("请填写资源名称");
  if (!slugValid.value) issues.push("资源标识需为小写字母/数字加连字符，至少 2 个字符（如 sql-lint-tool）");
  if (!versionValid.value) issues.push("版本号需符合语义化格式（如 1.0.0）");
  if (!description.value.trim()) issues.push("请填写资源简介");
  if (!bodyContent.value.trim()) issues.push(`请上传文件或填写 ${currentKindOption.value.entrypoint} 正文内容`);
  if (kind.value === "mcp" && mcpTransport.value !== "stdio" && !/^https?:\/\//.test(mcpUrl.value.trim())) {
    issues.push("MCP 服务地址需以 http:// 或 https:// 开头");
  }
  return issues;
});

async function submitUpload() {
  if (formErrors.value.length > 0 || loading.value) return;
  loading.value = true;
  error.value = "";
  created.value = null;
  try {
    const manifest = buildManifest();
    const cleanedCases = evalCases.value
      .filter((c) => c.input.trim() && c.expected_criteria.trim())
      .map((c, idx) => ({
        name: c.name.trim() || `case-${idx + 1}`,
        input: c.input.trim(),
        expected_criteria: c.expected_criteria.trim(),
      }));
    const cleanedExtras = extraFiles.value
      .filter((f) => f.path.trim())
      .map((f) => ({ path: f.path.trim(), content: f.content }));

    created.value = await api.commitDraft({
      manifest,
      reason: reason.value.trim() || "手动上传新资源",
      confirmed: true,
      body: bodyContent.value,
      eval_cases: cleanedCases.length ? cleanedCases : undefined,
      extra_files: cleanedExtras.length ? cleanedExtras : undefined,
    });
  } catch (e) {
    error.value = e instanceof Error ? e.message : String(e);
  } finally {
    loading.value = false;
  }
}

function resetForm() {
  name.value = "";
  slug.value = "";
  slugTouched.value = false;
  version.value = "1.0.0";
  description.value = "";
  tagsText.value = "";
  skillScenariosText.value = "";
  agentRole.value = "";
  bodyContent.value = "";
  bodySourceName.value = "";
  extraFiles.value = [];
  evalCases.value = [];
  created.value = null;
  error.value = "";
  uploadNotice.value = "";
}

function openCreatedDetail() {
  if (created.value) {
    void router.push(`/resources/${created.value.resource_id}`);
  }
}

async function submitRawJson() {
  rawLoading.value = true;
  rawMessage.value = "";
  rawError.value = "";
  try {
    const manifestJson = JSON.parse(rawManifest.value);
    const artifactsJson = JSON.parse(rawArtifacts.value || "[]");
    const res = await api.createResource({
      manifest: manifestJson,
      artifacts: artifactsJson,
      reason: rawReason.value,
    });
    rawMessage.value = `已登记资源 ${res.resource_id}（版本 ${res.version?.version}）`;
  } catch (e) {
    rawError.value = e instanceof Error ? e.message : String(e);
  } finally {
    rawLoading.value = false;
  }
}
</script>

<template>
  <div class="upload-page">
    <div class="page-head">
      <div>
        <h2>手动上传资源</h2>
        <p class="muted">
          直接选择本地文件或粘贴正文，系统会自动生成规范清单、计算文件校验摘要并保存为草稿。
        </p>
      </div>
      <router-link to="/register/draft" class="switch-link">
        想让 AI 帮你填表？试试 AI 上传 →
      </router-link>
    </div>

    <div v-if="loaded && !can('resource:create')" class="card warn-box">
      当前账号没有上传权限，请切换到「工程师」或「管理员」身份。
    </div>

    <!-- Created success banner -->
    <div v-if="created" class="card success-card">
      <div class="success-head">
        <strong>上传成功！已保存为草稿版本 v{{ created.version }}</strong>
        <span class="badge">{{ created.kind }}</span>
      </div>
      <p class="muted small" style="margin: 6px 0 12px">
        资源标识：<code>{{ created.slug }}</code> · 资源 ID：<code>{{ created.resource_id }}</code>
        <br />
        {{ created.next_step }}
      </p>
      <div class="row" style="gap: 8px; flex-wrap: wrap">
        <button class="primary" @click="openCreatedDetail">前往资源详情运行自动测试 →</button>
        <button @click="resetForm">继续上传下一个</button>
      </div>
    </div>

    <div class="card form-section">
      <!-- Step 1: Resource Kind -->
      <div class="section-title">1. 选择资源类型</div>
      <div class="kind-grid">
        <button
          v-for="opt in KIND_OPTIONS"
          :key="opt.value"
          type="button"
          class="kind-card"
          :class="{ active: kind === opt.value }"
          @click="kind = opt.value"
        >
          <div class="kind-card-title">{{ opt.label }}</div>
          <div class="kind-card-hint">{{ opt.hint }}</div>
        </button>
      </div>

      <!-- Step 2: Upload files or paste body -->
      <div class="section-title" style="margin-top: 20px">
        2. 上传文件或填写内容
        <span class="entry-tag">主文件：{{ currentKindOption.entrypoint }}</span>
      </div>

      <div
        class="dropzone"
        :class="{ over: dragOver }"
        @dragover.prevent="dragOver = true"
        @dragleave.prevent="dragOver = false"
        @drop.prevent="onDrop"
      >
        <div class="dropzone-main">
          <strong>拖拽本地文件到这里，或点击选择文件</strong>
          <span class="muted small">
            支持 {{ currentKindOption.accept }} 等文本文件，可一次多选（主文件自动填入正文，其余作为附件；含 <code>eval_cases.json</code> 会自动导入测试样例）
          </span>
        </div>
        <div class="row" style="gap: 8px; flex-wrap: wrap">
          <label class="file-btn primary-outline">
            选择文件
            <input type="file" multiple @change="onPrimaryFileChange" />
          </label>
          <button type="button" @click="fillTemplate">填入示例模板</button>
        </div>
      </div>

      <p v-if="uploadNotice" class="notice-ok small">{{ uploadNotice }}</p>

      <div class="field-head">
        <label>
          主文件内容（将保存为 <code>{{ currentKindOption.entrypoint }}</code>）
          <span v-if="bodySourceName" class="muted">· 来源：{{ bodySourceName }}</span>
        </label>
        <span class="muted small">{{ bodyContent.length }} 字符</span>
      </div>
      <textarea
        v-model="bodyContent"
        rows="11"
        class="code-area"
        :placeholder="`可直接把 ${currentKindOption.entrypoint} 的内容粘贴到这里，或从上方选择本地文件导入…`"
      ></textarea>

      <!-- Extra attachments -->
      <div class="sub-block">
        <div class="field-head">
          <label>附带文件（可选，如 <code>tests/test_tool.py</code>、<code>references/guide.md</code>）</label>
          <div class="row" style="gap: 6px">
            <label class="file-btn small-btn">
              + 选择附件
              <input type="file" multiple @change="onExtraFileChange" />
            </label>
            <button type="button" class="small-btn" @click="addBlankExtraFile">+ 新建空白附件</button>
          </div>
        </div>
        <div v-if="extraFiles.length" class="extra-list">
          <div v-for="(file, idx) in extraFiles" :key="idx" class="extra-item">
            <div class="row" style="gap: 8px; align-items: center; margin-bottom: 6px">
              <input
                v-model="file.path"
                placeholder="相对路径，如 tests/test_tool.py"
                style="flex: 1"
              />
              <span class="muted small">{{ file.content.length }} 字符</span>
              <button type="button" class="small-btn" @click="removeExtraFile(idx)">移除</button>
            </div>
            <textarea
              v-model="file.content"
              rows="4"
              class="code-area"
              placeholder="附件内容…"
            ></textarea>
          </div>
        </div>
      </div>

      <!-- Step 3: Basic info -->
      <div class="section-title" style="margin-top: 20px">3. 填写基本信息</div>
      <div class="form-grid">
        <div>
          <label>资源名称 *</label>
          <input v-model="name" placeholder="例如：SQL 变更安全检查工具" />
        </div>
        <div>
          <label>资源标识（英文 slug）*</label>
          <input
            v-model="slug"
            placeholder="例如：sql-lint-tool"
            @input="slugTouched = true"
          />
          <div v-if="slug && !slugValid" class="field-err">
            仅支持小写英文字母、数字和连字符（-），至少 2 个字符
          </div>
        </div>
        <div>
          <label>版本号 *</label>
          <input v-model="version" placeholder="1.0.0" />
        </div>
        <div>
          <label>所属团队</label>
          <input v-model="ownerTeam" placeholder="engineering" />
        </div>
      </div>

      <label style="margin-top: 10px">一句话简介 *</label>
      <textarea
        v-model="description"
        rows="2"
        placeholder="说明这个资源能解决什么问题、适合在研发哪个环节使用，方便同事搜索找到"
      ></textarea>

      <div class="form-grid" style="margin-top: 10px">
        <div>
          <label>分类</label>
          <select v-model="category">
            <option v-for="c in CATEGORY_OPTIONS" :key="c.value" :value="c.value">
              {{ c.label }} ({{ c.value }})
            </option>
          </select>
        </div>
        <div>
          <label>标签（逗号或空格分隔）</label>
          <input v-model="tagsText" placeholder="例如：sql, review, backend" />
        </div>
      </div>

      <label style="margin-top: 10px">适用工具 / 运行时</label>
      <div class="chip-row">
        <label v-for="rt in RUNTIME_OPTIONS" :key="rt.value" class="runtime-chip">
          <input
            type="checkbox"
            :checked="runtimes.includes(rt.value)"
            @change="toggleRuntime(rt.value)"
          />
          <span>{{ rt.label }}</span>
        </label>
      </div>

      <!-- Kind-specific extra fields -->
      <div v-if="kind === 'prompt'" class="kind-extra">
        <label>提示词类型</label>
        <select v-model="promptType" style="max-width: 260px">
          <option value="task">任务指令（task）</option>
          <option value="system">系统角色（system）</option>
          <option value="template">结构模板（template）</option>
          <option value="few-shot">少样本示例（few-shot）</option>
        </select>
      </div>

      <div v-else-if="kind === 'skill'" class="kind-extra">
        <label>典型适用场景（可选，每行一条；留空则自动使用简介）</label>
        <textarea
          v-model="skillScenariosText"
          rows="2"
          placeholder="例如：&#10;新接口上线前做 OpenAPI 规范审查&#10;PR 合并前检查向后兼容性"
        ></textarea>
      </div>

      <div v-else-if="kind === 'tool'" class="kind-extra">
        <label>工具执行方式</label>
        <select v-model="toolExecMode" style="max-width: 260px">
          <option value="python">Python 脚本（支持内置沙盒自动测试）</option>
          <option value="executable">可执行程序</option>
          <option value="container">容器镜像</option>
          <option value="http">HTTP 接口</option>
        </select>
      </div>

      <div v-else-if="kind === 'mcp'" class="kind-extra form-grid">
        <div>
          <label>MCP 通信方式</label>
          <select v-model="mcpTransport">
            <option value="stdio">本地命令（stdio）</option>
            <option value="streamable-http">Streamable HTTP</option>
            <option value="sse">SSE</option>
          </select>
        </div>
        <div v-if="mcpTransport === 'stdio'">
          <label>启动命令</label>
          <input v-model="mcpCommand" placeholder="例如：python -m apps.mcp_server" />
        </div>
        <div v-else>
          <label>服务地址 URL</label>
          <input v-model="mcpUrl" placeholder="https://example.internal/mcp" />
        </div>
      </div>

      <div v-else-if="kind === 'agent'" class="kind-extra">
        <label>智能体角色说明（可选，留空自动使用简介）</label>
        <input v-model="agentRole" placeholder="例如：负责需求拆解与验收标准编写的工程顾问" />
      </div>

      <!-- Optional eval cases -->
      <details class="eval-details">
        <summary>
          4. 自动测试样例（可选，已填 {{ evalCases.length }} 条 — 建议为 Prompt / Skill 填 1~2 条用于验证效果）
        </summary>
        <div class="eval-body">
          <p class="muted small" style="margin: 0 0 8px">
            上传后点击「运行测试」时，系统会用这些输入真实调用大模型并按期望标准打分；留空时系统也会自动生成默认评测样例。
          </p>
          <div v-for="(c, idx) in evalCases" :key="idx" class="eval-card">
            <div class="row" style="justify-content: space-between; margin-bottom: 6px">
              <input v-model="c.name" placeholder="样例名称" style="max-width: 220px" />
              <button type="button" class="small-btn" @click="removeEvalCase(idx)">删除</button>
            </div>
            <textarea v-model="c.input" rows="2" placeholder="测试输入（给模型的真实业务问题）"></textarea>
            <textarea
              v-model="c.expected_criteria"
              rows="2"
              style="margin-top: 6px"
              placeholder="期望要点（输出包含哪些内容才算好用）"
            ></textarea>
          </div>
          <button type="button" class="small-btn" @click="addEvalCase">+ 添加测试样例</button>
        </div>
      </details>

      <label style="margin-top: 14px">本次上传备注</label>
      <input v-model="reason" placeholder="例如：在订单系统重构中沉淀的评审清单" />

      <div v-if="formErrors.length" class="blocker-hint">
        还需补充：{{ formErrors.join("；") }}
      </div>

      <div class="row" style="margin-top: 14px; gap: 10px; align-items: center">
        <button
          v-if="can('resource:create')"
          type="button"
          class="primary"
          :disabled="loading || formErrors.length > 0"
          @click="submitUpload"
        >
          {{ loading ? "上传中…" : "上传并保存为草稿" }}
        </button>
        <button type="button" :disabled="loading" @click="resetForm">清空重填</button>
        <span v-if="!loaded" class="muted small">正在确认身份…</span>
      </div>

      <p v-if="error" class="error" style="margin-top: 10px">{{ error }}</p>
    </div>

    <!-- Legacy raw JSON mode collapsed for power users -->
    <details class="card advanced-card">
      <summary>高级模式：直接提交原始 Manifest / Artifacts JSON（仅限已手工写入 Git 仓库的资源）</summary>
      <div style="margin-top: 12px">
        <label>Manifest（JSON，与 resource.yaml 一致）</label>
        <textarea
          v-model="rawManifest"
          rows="10"
          class="code-area"
          placeholder='{"schema_version":"1","kind":"tool",...}'
        ></textarea>
        <label>Artifacts（JSON 数组，含 path/digest/size_bytes）</label>
        <textarea
          v-model="rawArtifacts"
          rows="3"
          class="code-area"
          placeholder='[{"path":"tool.py","digest":"sha256:...","size_bytes":123}]'
        ></textarea>
        <label>原因</label>
        <input v-model="rawReason" />
        <div class="row" style="margin-top: 10px">
          <button
            v-if="can('resource:create')"
            type="button"
            class="primary"
            :disabled="rawLoading"
            @click="submitRawJson"
          >
            {{ rawLoading ? "提交中…" : "提交 JSON 登记" }}
          </button>
        </div>
        <p v-if="rawMessage" class="muted">{{ rawMessage }}</p>
        <p v-if="rawError" class="error">{{ rawError }}</p>
      </div>
    </details>
  </div>
</template>

<style scoped>
.upload-page {
  max-width: 960px;
  display: flex;
  flex-direction: column;
  gap: 16px;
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
.page-head p {
  margin: 4px 0 0;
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
.form-section {
  display: flex;
  flex-direction: column;
}
.section-title {
  font-size: 14px;
  font-weight: 700;
  color: var(--text-1);
  margin-bottom: 10px;
  display: flex;
  align-items: center;
  gap: 8px;
}
.entry-tag {
  font-size: 11.5px;
  font-weight: 500;
  font-family: var(--font-mono);
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--accent-soft);
  color: var(--accent);
}
.kind-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}
@media (max-width: 720px) {
  .kind-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
.kind-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: flex-start;
  gap: 4px;
  width: 100%;
  text-align: left;
  padding: 12px 14px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  cursor: pointer;
  transition: border-color 140ms ease, background 140ms ease;
}
.kind-card:hover {
  border-color: var(--border-strong);
  background: var(--surface-1);
}
.kind-card.active {
  border-color: var(--accent);
  background: var(--accent-soft);
}
.kind-card-title {
  font-weight: 600;
  font-size: 13.5px;
  line-height: 1.3;
  color: var(--text-1);
  white-space: nowrap;
}
.kind-card.active .kind-card-title {
  color: var(--accent);
}
.kind-card-hint {
  font-size: 12px;
  color: var(--text-3);
  margin-top: 0;
  line-height: 1.45;
  text-align: left;
  white-space: normal;
}
.dropzone {
  border: 1.5px dashed var(--border-strong);
  border-radius: var(--radius-md);
  background: var(--surface-2);
  padding: 14px 16px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 10px;
  transition: border-color 140ms ease, background 140ms ease;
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
  padding: 7px 14px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-strong);
  background: var(--surface-1);
  color: var(--text-1);
  font-size: 13px;
  font-weight: 500;
  cursor: pointer;
  margin: 0;
}
.file-btn.primary-outline {
  border-color: var(--accent);
  color: var(--accent);
}
.file-btn input[type="file"] {
  display: none;
}
.field-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.code-area {
  font-family: var(--font-mono);
  font-size: 12.5px;
  line-height: 1.55;
}
.sub-block {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px dashed var(--border-subtle);
}
.extra-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 8px;
}
.extra-item {
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
}
.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 14px;
}
@media (max-width: 640px) {
  .form-grid {
    grid-template-columns: 1fr;
  }
}
.field-err {
  color: var(--danger);
  font-size: 12px;
  margin-top: 3px;
}
.chip-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 4px;
}
.runtime-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--surface-2);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  margin: 0;
}
.runtime-chip input {
  width: auto;
  margin: 0;
}
.kind-extra {
  margin-top: 12px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
}
.eval-details {
  margin-top: 14px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--surface-2);
  border: 1px solid var(--border-subtle);
}
.eval-details summary {
  cursor: pointer;
  font-weight: 600;
  font-size: 13px;
  color: var(--text-1);
}
.eval-body {
  margin-top: 10px;
}
.eval-card {
  padding: 10px;
  border-radius: var(--radius-sm);
  background: var(--surface-1);
  border: 1px solid var(--border-subtle);
  margin-bottom: 8px;
}
.blocker-hint {
  margin-top: 12px;
  padding: 8px 12px;
  border-radius: var(--radius-sm);
  background: var(--warn-soft);
  color: var(--warn);
  font-size: 12.5px;
}
.notice-ok {
  margin: 4px 0 8px;
  color: var(--ok);
}
.success-card {
  border-color: var(--ok);
  background: var(--ok-soft);
}
.success-head {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--ok);
}
.warn-box {
  border-color: var(--warn);
  background: var(--warn-soft);
  color: var(--warn);
}
.advanced-card summary {
  cursor: pointer;
  font-weight: 600;
  font-size: 13px;
  color: var(--text-2);
}
.small-btn {
  padding: 4px 10px;
  font-size: 12px;
}
.small {
  font-size: 12.5px;
}
</style>
