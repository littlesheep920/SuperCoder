import type {
  AuditRecord,
  CallerIdentity,
  DiscoveryRequest,
  DiscoveryResponse,
  DraftCommitRequest,
  DraftCommitResponse,
  DraftPreviewRequest,
  DraftPreviewResponse,
  ErrorBody,
  ExportDownload,
  ExportTargetList,
  Job,
  JobEvent,
  ListResponse,
  ManifestDraftRequest,
  ManifestDraftResponse,
  ResourceDetail,
  ResourceReview,
  ResourceSummary,
  ResourceVersion,
  SearchDiagnostics,
  SearchRequest,
  SearchResponse,
  ProjectInstanceItem,
  DesignDecisionSelection,
  DesignWorkspace,
  DevTaskItem,
  DevWorkspace,
  RequirementAttachment,
  RequirementClarificationAnswer,
  RequirementWorkspace,
  StageDepositedResource,
  StageReuseEvent,
  StageSearchHit,
  TestWorkspace,
  VerificationRun,
  WorkflowDefinition,
  WorkflowTemplateItem,
  WorkflowRunReview,
  WorkflowRunSummary,
} from "./types";

const BASE = import.meta.env.VITE_API_BASE_URL ?? "/v1";
const TOKEN_KEY = "supercoder_token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token);
}

/**
 * Translate a server `detail` into something a reader can act on.
 *
 * The API speaks in English codes and gate names (`an independent valid approval
 * review is required`, `dependency unresolved`). Those are precise for logs and useless
 * for a person looking at a Chinese console, and surfacing them verbatim made a
 * governance rule look like a crash. Everything that does not match a known phrase
 * passes through unchanged — hiding an unknown message would be worse than showing it.
 */
export function explainServerDetail(detail: string, status: number): string {
  const value = detail.toLowerCase();

  const rules: Array<[RegExp, string]> = [
    [
      /independent valid approval/,
      "还不能审核通过：需要先有一条独立审核记录（在“审核队列”里批准当前内容）。",
    ],
    [
      /validation (is )?(not )?(passed|complete)|validation required/,
      "校验尚未完成，无法进入待审核。",
    ],
    [/dependency .*unresolved|unresolved .*dependency/, "存在未解析的必需依赖，无法继续。"],
    [/at least one runtime/, "发布前至少要声明一个运行环境。"],
    [/owner role/, "此操作需要所有者角色。"],
    [/publisher/, "此操作需要发布者角色。"],
    [/reviewer/, "此操作需要审核角色。"],
    [/row_version|etag|changed since/, "这条记录已被其他人修改，请刷新后重试。"],
    [/version already exists/, "该版本号已存在，请换一个版本号。"],
    [/only draft versions can be modified/, "只有草稿状态可以修改；请先退回草稿。"],
    [/status has already been retired|retired/, "该版本已退役，不能再变更。"],
    [/resource not found or not visible/, "找不到该资源，或无权查看。"],
    [/version not found/, "找不到该版本。"],
    [/artifact .* not present|provenance/, "提交的产物与磁盘上的文件不一致。"],
    [/rate limit|too many requests/, "请求过于频繁，请稍后再试。"],
  ];

  for (const [pattern, message] of rules) {
    if (pattern.test(value)) return message;
  }

  if (status === 401) return "未登录或令牌无效，请在右上角填写访问令牌。";
  if (status === 403) return "当前身份没有执行此操作的权限。";
  if (status === 404) return "请求的资源不存在。";
  if (status === 409) return "操作与当前状态冲突，请刷新后重试。";
  if (status === 412) return "这条记录已被其他人修改，请刷新后重试。";
  if (status === 422) return `提交的内容未通过校验：${detail}`;
  if (status === 503) return "依赖的服务暂不可用，请稍后重试。";
  return detail;
}

export class ApiError extends Error {
  code: string;
  status: number;
  traceId: string | null;
  /** The server's original message, kept for logs and troubleshooting. */
  serverDetail: string;

  constructor(body: ErrorBody, status: number) {
    const raw = body.detail ?? body.code;
    super(explainServerDetail(raw, status));
    this.serverDetail = raw;
    this.code = body.code;
    this.status = status;
    this.traceId = body.trace_id ?? null;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (init.body) headers.set("Content-Type", "application/json");
  const token = getToken();
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const response = await fetch(`${BASE}${path}`, { ...init, headers });
  if (!response.ok) {
    let body: ErrorBody = { code: "HTTP_ERROR", status: response.status };
    try {
      body = await response.json();
    } catch {
      /* keep default */
    }
    throw new ApiError(body, response.status);
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const api = {
  health: () => request<Record<string, unknown>>("/health"),

  listResources: (params: Record<string, string> = {}) => {
    const qs = new URLSearchParams(params).toString();
    return request<ListResponse<ResourceSummary>>(`/resources${qs ? `?${qs}` : ""}`);
  },
  getResource: (id: string, includeVersions = false) =>
    request<ResourceDetail>(`/resources/${id}?include_versions=${includeVersions}`),
  createResource: (body: unknown) =>
    request<ResourceDetail>("/resources", { method: "POST", body: JSON.stringify(body) }),
  deleteResource: (id: string, reason: string) =>
    request<void>(`/resources/${id}`, {
      method: "DELETE",
      body: JSON.stringify({ reason }),
    }),

  listVersions: (resourceId: string) =>
    request<ListResponse<ResourceVersion>>(`/resources/${resourceId}/versions`),
  getVersion: (versionId: string) => request<ResourceVersion>(`/resource-versions/${versionId}`),
  diff: (versionId: string, baseVersionId: string) =>
    request<{ unified_diff: string; changed_paths: string[] }>(
      `/resource-versions/${versionId}/diff?base_version_id=${baseVersionId}`,
    ),
  rollback: (versionId: string, reason: string) =>
    request<ResourceVersion>(`/resource-versions/${versionId}/rollback`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),

  /**
   * Replace a draft body and/or patch its manifest.
   *
   * The server writes the file and hashes what it wrote, so no digest is sent: a
   * client-computed hash for a file it is about to change could only disagree.
   */
  editDraftBody: (
    versionId: string,
    body: { body?: string | null; manifest?: Record<string, unknown> | null; row_version: number; reason: string },
    etag: string,
  ) =>
    request<{ version: ResourceVersion; body_path: string; body_written: boolean }>(
      `/resource-versions/${versionId}/body`,
      {
        method: "PUT",
        body: JSON.stringify(body),
        headers: { "If-Match": etag },
      },
    ),
  readDraftBody: (versionId: string) =>
    request<{ version_id: string; entrypoint: string; body: string | null; available: boolean }>(
      `/resource-versions/${versionId}/body`,
    ),
  createVersion: (
    resourceId: string,
    body: { manifest: unknown; artifacts: unknown[]; replacement_version_id?: string | null; reason: string },
  ) =>
    request<ResourceVersion>(`/resources/${resourceId}/versions`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  transition: (versionId: string, body: Record<string, unknown>, etag: string) =>
    request<{ version: ResourceVersion; job: Job | null; audit_id: string }>(
      `/resource-versions/${versionId}/transitions`,
      {
        method: "POST",
        body: JSON.stringify(body),
        headers: { "If-Match": etag },
      },
    ),
  listReviews: (versionId: string) =>
    request<{ items: ResourceReview[] }>(`/resource-versions/${versionId}/reviews`),
  createReview: (versionId: string, body: unknown) =>
    request<ResourceReview>(`/resource-versions/${versionId}/reviews`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  listJobs: (params: Record<string, string> = {}) => {
    const qs = new URLSearchParams(params).toString();
    return request<ListResponse<Job>>(`/jobs${qs ? `?${qs}` : ""}`);
  },
  getJob: (jobId: string) => request<Job>(`/jobs/${jobId}`),
  listJobEvents: (jobId: string) =>
    request<{ items: JobEvent[] }>(`/jobs/${jobId}/events`),
  cancelJob: (jobId: string, reason: string, rowVersion: number, etag: string) =>
    request<Job>(`/jobs/${jobId}/cancel`, {
      method: "POST",
      body: JSON.stringify({ reason, row_version: rowVersion }),
      headers: { "If-Match": etag },
    }),
  /** Requeue a failed job. Reserves 202: acceptance is not completion. */
  retryJob: (jobId: string) =>
    request<Job>(`/jobs/${jobId}/retry`, { method: "POST" }),

  /**
   * Relative path for the event stream.
   *
   * `EventSource` cannot send an Authorization header, so this relies on the same
   * origin that already serves `/v1`. The token is deliberately not appended as a
   * query parameter: URLs are recorded by proxies and kept in history, so a token
   * there is a leaked token. If the deployment requires header auth for streams,
   * the proxy must inject it.
   */
  jobEventsStreamPath: (jobId: string) => `${BASE}/jobs/${jobId}/events/stream`,

  listAudit: (params: Record<string, string> = {}) => {
    const qs = new URLSearchParams(params).toString();
    return request<ListResponse<AuditRecord>>(`/audit${qs ? `?${qs}` : ""}`);
  },

  /**
   * Fetch the caller's identity and capabilities.
   *
   * The server resolves this from the bearer token alone, so it works while the
   * database is unavailable. Callers must still treat a failure as "no
   * capabilities": the console then renders read-only rather than guessing.
   */
  getCallerIdentity: () => request<CallerIdentity>("/auth/me"),

  /**
   * Search resources. Returns the response together with its diagnostic
   * headers: the frozen response body cannot carry degradation information
   * (additionalProperties:false), so it arrives in X-Search-Degraded.
   */
  searchResources: async (
    body: SearchRequest,
  ): Promise<{ data: SearchResponse; diagnostics: SearchDiagnostics }> => {
    const headers = new Headers({ Accept: "application/json", "Content-Type": "application/json" });
    const token = getToken();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const response = await fetch(`${BASE}/search/resources`, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
    });
    if (!response.ok) {
      let errorBody: ErrorBody = { code: "HTTP_ERROR", status: response.status };
      try {
        errorBody = await response.json();
      } catch {
        /* keep default */
      }
      throw new ApiError(errorBody, response.status);
    }
    const degradedHeader = response.headers.get("X-Search-Degraded") ?? "";
    const diagnostics: SearchDiagnostics = {
      degraded: degradedHeader ? degradedHeader.split(",").filter(Boolean) : [],
      indexRevision: response.headers.get("X-Index-Revision") ?? "",
    };
    return { data: (await response.json()) as SearchResponse, diagnostics };
  },

  /**
   * Ask "which capability should I use?" and receive either grounded
   * recommendations or an auditable refusal.
   *
   * A refusal is a normal outcome, not an error: the response carries the reason
   * and every candidate that was considered, so the console can show why nothing
   * fit rather than presenting a weak match as an answer.
   */
  recommend: (body: DiscoveryRequest) =>
    request<DiscoveryResponse>("/discovery/recommend", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  /**
   * Draft a manifest candidate from a description.
   *
   * This writes nothing. The response carries the schema validation result and a
   * nextStep stating that registering is a separate action. The console must not
   * present a draft as a created resource.
   */
  draftManifest: (body: ManifestDraftRequest) =>
    request<ManifestDraftResponse>("/registration/draft", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  /**
   * Ask what committing this draft would change. Writes nothing, so it is safe to
   * call from the review screen on every render.
   */
  previewDraft: (body: DraftPreviewRequest) =>
    request<DraftPreviewResponse>("/registration/preview", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  /**
   * Commit a reviewed draft. This is the only call in this client that creates a
   * resource, and it requires `confirmed: true` — the server refuses otherwise.
   */
  commitDraft: (body: DraftCommitRequest) =>
    request<DraftCommitResponse>("/registration/commit", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  listExportTargets: () => request<ExportTargetList>("/export-targets"),

  /**
   * Download a published version for one environment.
   *
   * This bypasses `request` on purpose: the response is a zip, not JSON, and the useful
   * metadata lives in headers. Returning `{blob, filename, warnings, digest}` lets the
   * caller save the file and still show what the export could not carry.
   */
  exportVersion: async (
    versionId: string,
    target: string,
  ): Promise<ExportDownload> => {
    const headers = new Headers();
    const token = getToken();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    const response = await fetch(
      `${BASE}/resource-versions/${versionId}/export?target=${encodeURIComponent(target)}`,
      { headers },
    );
    if (!response.ok) {
      let body: ErrorBody = { code: "HTTP_ERROR", status: response.status };
      try {
        body = await response.json();
      } catch {
        // A non-JSON body means the failure is not one of ours; the status still tells
        // the story, and the translated fallback for that status is better than nothing.
      }
      throw new ApiError(body, response.status);
    }
    const blob = await response.blob();
    const disposition = response.headers.get("Content-Disposition") ?? "";
    const match = /filename="([^"]+)"/.exec(disposition);
    return {
      blob,
      filename: match?.[1] ?? `${target}.zip`,
      digest: response.headers.get("X-Export-Digest") ?? "",
      warningCodes: (response.headers.get("X-Export-Warnings") ?? "")
        .split(",")
        .map((code) => code.trim())
        .filter(Boolean),
    };
  },

  /** Serve a downloaded archive to the browser as a file save. */
  saveDownload: (download: ExportDownload) => {
    const url = URL.createObjectURL(download.blob);
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = download.filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    // Revoking immediately can cancel the download in some browsers; one turn later is
    // enough for the save to start and still frees the blob.
    setTimeout(() => URL.revokeObjectURL(url), 0);
  },

  // ---------------------------------------------------------------- workflows

  listWorkflows: () => request<ListResponse<WorkflowDefinition>>("/workflows"),

  getWorkflow: (workflowId: string) =>
    request<WorkflowDefinition>(`/workflows/${workflowId}`),

  createRun: (
    workflowId: string,
    body: { runtime: string; input: Record<string, unknown>; timeout_seconds: number },
    idempotencyKey: string,
  ) =>
    request<WorkflowRunSummary>(`/workflows/${workflowId}/runs`, {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(body),
    }),

  listRuns: (params: Record<string, string> = {}) => {
    const qs = new URLSearchParams(params).toString();
    return request<ListResponse<WorkflowRunSummary>>(`/workflow-runs${qs ? `?${qs}` : ""}`);
  },

  getRun: (runId: string) => request<WorkflowRunSummary>(`/workflow-runs/${runId}`),

  getRunReview: (runId: string) =>
    request<WorkflowRunReview>(`/workflow-runs/${runId}/review`),

  decideRunApproval: (
    runId: string,
    body: { gate: string; decision: "approve" | "reject"; reason: string; row_version: number },
  ) =>
    request<WorkflowRunSummary>(`/workflow-runs/${runId}/approvals`, {
      method: "POST",
      // The If-Match header must agree with the body's row version; the server checks both.
      headers: { "If-Match": `"${runId}:${body.row_version}"` },
      body: JSON.stringify(body),
    }),

  // ---------------------------------------------------------------- verification

  verifyVersion: (versionId: string, body: { auto_transition?: boolean } = {}) =>
    request<VerificationRun>(`/resource-versions/${versionId}/verify`, {
      method: "POST",
      body: JSON.stringify({ auto_transition: body.auto_transition ?? true }),
    }),

  listVerifications: (versionId: string) =>
    request<{ items: VerificationRun[]; latest: VerificationRun | null }>(
      `/resource-versions/${versionId}/verifications`,
    ),

  // ------------------------------------------------ stage workflow templates & projects

  listWorkflowTemplates: (opts?: { includeBuiltin?: boolean; category?: string }) => {
    const params = new URLSearchParams();
    if (opts?.includeBuiltin) params.set("include_builtin", "true");
    if (opts?.category) params.set("category", opts.category);
    const qs = params.toString();
    return request<{ items: WorkflowTemplateItem[] }>(`/workflow-templates${qs ? `?${qs}` : ""}`);
  },

  getWorkflowTemplate: (templateId: string) =>
    request<WorkflowTemplateItem>(`/workflow-templates/${templateId}`),

  createWorkflowTemplate: (body: {
    name: string;
    description: string;
    category?: string;
    is_public?: boolean;
    stages: { title: string; description: string; stage_key?: string }[];
  }) =>
    request<WorkflowTemplateItem>("/workflow-templates", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  updateWorkflowTemplate: (
    templateId: string,
    body: {
      name: string;
      description: string;
      category?: string;
      is_public?: boolean;
      stages: { stage_id?: string; title: string; description: string; stage_key?: string }[];
    },
  ) =>
    request<WorkflowTemplateItem>(`/workflow-templates/${templateId}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  deleteWorkflowTemplate: (templateId: string) =>
    request<void>(`/workflow-templates/${templateId}`, { method: "DELETE" }),

  listStageResources: (templateId: string, stageId: string) =>
    request<{ items: StageDepositedResource[] }>(
      `/workflow-templates/${templateId}/stages/${stageId}/resources`,
    ),

  bindStageResource: (
    templateId: string,
    stageId: string,
    body: { resource_id: string; version_id?: string; source_project_id?: string; note?: string },
  ) =>
    request<StageDepositedResource>(
      `/workflow-templates/${templateId}/stages/${stageId}/resources`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  unbindStageResource: (templateId: string, stageId: string, resourceId: string) =>
    request<void>(`/workflow-templates/${templateId}/stages/${stageId}/resources/${resourceId}`, {
      method: "DELETE",
    }),

  listProjects: (opts?: string | { templateId?: string; scope?: "all" | "custom" | "builtin" }) => {
    const params = new URLSearchParams();
    if (typeof opts === "string" && opts) {
      params.set("template_id", opts);
    } else if (opts && typeof opts === "object") {
      if (opts.templateId) params.set("template_id", opts.templateId);
      if (opts.scope) params.set("scope", opts.scope);
    }
    const qs = params.toString();
    return request<{ items: ProjectInstanceItem[] }>(`/projects${qs ? `?${qs}` : ""}`);
  },

  getProject: (projectId: string) => request<ProjectInstanceItem>(`/projects/${projectId}`),

  createProject: (body: { template_id: string; name: string; description: string }) =>
    request<ProjectInstanceItem>("/projects", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  advanceProjectStage: (
    projectId: string,
    body: { current_stage_id?: string; status?: "active" | "completed" | "archived" },
  ) =>
    request<ProjectInstanceItem>(`/projects/${projectId}/stage`, {
      method: "PATCH",
      body: JSON.stringify(body),
    }),

  deleteProject: (projectId: string) =>
    request<void>(`/projects/${projectId}`, { method: "DELETE" }),

  recordStageReuse: (
    projectId: string,
    stageId: string,
    body: { resource_id: string; version_id?: string; feedback?: "adopted" | "helpful" | "needs_work"; comment?: string },
  ) =>
    request<StageReuseEvent & { resource_reuse_count: number }>(
      `/projects/${projectId}/stages/${stageId}/reuse`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  searchStageResources: (body: {
    query?: string;
    workflow_template_id?: string;
    workflow_stage_id?: string;
    kinds?: string[];
    verified_only?: boolean;
    strict_stage?: boolean;
    stage_boost?: boolean;
    limit?: number;
  }) =>
    request<{ items: StageSearchHit[]; degraded: string[]; took_ms: number }>(
      "/search/stage-resources",
      { method: "POST", body: JSON.stringify(body) },
    ),

  // --- Stage-1 Requirement Analysis AI Workbench -------------------------

  getRequirementWorkspace: (projectId: string) =>
    request<RequirementWorkspace>(`/projects/${projectId}/requirements/workspace`),

  parseRequirementFile: (
    projectId: string,
    body: { filename: string; content_base64: string },
  ) =>
    request<{ filename: string; char_count: number; content: string }>(
      `/projects/${projectId}/requirements/parse-file`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  saveRequirementInput: (
    projectId: string,
    body: {
      raw_input: string;
      attachments?: RequirementAttachment[];
      selected_resource_ids?: string[];
      selected_history_doc_ids?: string[];
    },
  ) =>
    request<RequirementWorkspace>(`/projects/${projectId}/requirements/input`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  diagnoseRequirements: (
    projectId: string,
    body: {
      raw_input?: string;
      attachments?: RequirementAttachment[];
      selected_resource_ids?: string[];
      selected_history_doc_ids?: string[];
    },
  ) =>
    request<RequirementWorkspace>(`/projects/${projectId}/requirements/diagnose`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  saveRequirementClarifications: (
    projectId: string,
    clarifications: Record<string, RequirementClarificationAnswer>,
  ) =>
    request<RequirementWorkspace>(`/projects/${projectId}/requirements/clarifications`, {
      method: "PUT",
      body: JSON.stringify({ clarifications }),
    }),

  generateRequirementDraft: (
    projectId: string,
    body: {
      title?: string;
      extra_instruction?: string;
      clarifications?: Record<string, RequirementClarificationAnswer>;
    },
  ) =>
    request<RequirementWorkspace>(`/projects/${projectId}/requirements/draft`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  saveRequirementDocument: (
    projectId: string,
    body: { title: string; content_markdown: string; note?: string },
  ) =>
    request<RequirementWorkspace>(`/projects/${projectId}/requirements/documents`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  confirmRequirementDocument: (projectId: string, docId: string) =>
    request<RequirementWorkspace>(
      `/projects/${projectId}/requirements/documents/${docId}/confirm`,
      { method: "POST" },
    ),

  chatRequirementAssistant: (
    projectId: string,
    body: { message: string; current_markdown?: string },
  ) =>
    request<RequirementWorkspace>(`/projects/${projectId}/requirements/chat`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // --- Stage-2 System Design AI Workbench --------------------------------

  getDesignWorkspace: (projectId: string) =>
    request<DesignWorkspace>(`/projects/${projectId}/design/workspace`),

  parseDesignFile: (
    projectId: string,
    body: { filename: string; content_base64: string },
  ) =>
    request<{ filename: string; char_count: number; content: string }>(
      `/projects/${projectId}/design/parse-file`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  saveDesignInput: (
    projectId: string,
    body: {
      requirement_override?: string;
      constraints_input?: string;
      attachments?: RequirementAttachment[];
      selected_resource_ids?: string[];
      selected_history_doc_ids?: string[];
    },
  ) =>
    request<DesignWorkspace>(`/projects/${projectId}/design/input`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  analyzeDesignOptions: (
    projectId: string,
    body: {
      requirement_override?: string;
      constraints_input?: string;
      attachments?: RequirementAttachment[];
      selected_resource_ids?: string[];
      selected_history_doc_ids?: string[];
    },
  ) =>
    request<DesignWorkspace>(`/projects/${projectId}/design/options`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  saveDesignDecisions: (
    projectId: string,
    selected_decisions: Record<string, DesignDecisionSelection>,
  ) =>
    request<DesignWorkspace>(`/projects/${projectId}/design/decisions`, {
      method: "PUT",
      body: JSON.stringify({ selected_decisions }),
    }),

  generateDesignDraft: (
    projectId: string,
    body: {
      title?: string;
      extra_instruction?: string;
      selected_decisions?: Record<string, DesignDecisionSelection>;
    },
  ) =>
    request<DesignWorkspace>(`/projects/${projectId}/design/draft`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  reviewDesignDocument: (
    projectId: string,
    body: { content_markdown?: string },
  ) =>
    request<DesignWorkspace>(`/projects/${projectId}/design/review`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  reviseDesignDocument: (
    projectId: string,
    body: {
      current_markdown?: string;
      finding_ids?: string[];
      extra_instruction?: string;
    },
  ) =>
    request<DesignWorkspace>(`/projects/${projectId}/design/revise`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  saveDesignDocument: (
    projectId: string,
    body: { title: string; content_markdown: string; note?: string },
  ) =>
    request<DesignWorkspace>(`/projects/${projectId}/design/documents`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  confirmDesignDocument: (projectId: string, docId: string) =>
    request<DesignWorkspace>(
      `/projects/${projectId}/design/documents/${docId}/confirm`,
      { method: "POST" },
    ),

  chatDesignAssistant: (
    projectId: string,
    body: { message: string; current_markdown?: string },
  ) =>
    request<DesignWorkspace>(`/projects/${projectId}/design/chat`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // --- Stage-3 Development Implementation AI Workbench -------------------

  getDevWorkspace: (projectId: string) =>
    request<DevWorkspace>(`/projects/${projectId}/dev/workspace`),

  parseDevFile: (
    projectId: string,
    body: { filename: string; content_base64: string },
  ) =>
    request<{ filename: string; char_count: number; content: string }>(
      `/projects/${projectId}/dev/parse-file`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  saveDevInput: (
    projectId: string,
    body: {
      context_override?: string;
      extra_notes?: string;
      attachments?: RequirementAttachment[];
      selected_resource_ids?: string[];
    },
  ) =>
    request<DevWorkspace>(`/projects/${projectId}/dev/input`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  generateDevPlan: (
    projectId: string,
    body: {
      context_override?: string;
      attachments?: RequirementAttachment[];
      selected_resource_ids?: string[];
      extra_instruction?: string;
    },
  ) =>
    request<DevWorkspace>(`/projects/${projectId}/dev/plan`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  saveDevTasks: (projectId: string, tasks: DevTaskItem[]) =>
    request<DevWorkspace>(`/projects/${projectId}/dev/tasks`, {
      method: "PUT",
      body: JSON.stringify({ tasks }),
    }),

  generateDevTaskBrief: (
    projectId: string,
    taskId: string,
    body: { force_regenerate?: boolean; extra_instruction?: string } = {},
  ) =>
    request<DevWorkspace>(`/projects/${projectId}/dev/tasks/${taskId}/brief`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  extractDevAssets: (projectId: string, body: { extra_notes?: string } = {}) =>
    request<DevWorkspace>(`/projects/${projectId}/dev/extract-assets`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  createDraftFromDevAsset: (
    projectId: string,
    assetId: string,
    body: {
      kind?: "skill" | "prompt" | "tool";
      slug?: string;
      name?: string;
      description?: string;
      tags?: string[];
      body?: string;
      eval_cases?: Array<Record<string, unknown>>;
    } = {},
  ) =>
    request<DevWorkspace>(`/projects/${projectId}/dev/assets/${assetId}/create-draft`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  chatDevAssistant: (projectId: string, body: { message: string }) =>
    request<DevWorkspace>(`/projects/${projectId}/dev/chat`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  // --- Stage-4 Integration Testing Report Agent Workbench ----------------

  getTestWorkspace: (projectId: string) =>
    request<TestWorkspace>(`/projects/${projectId}/testing/workspace`),

  parseTestFile: (
    projectId: string,
    body: { filename: string; content_base64: string },
  ) =>
    request<{ filename: string; char_count: number; content: string }>(
      `/projects/${projectId}/testing/parse-file`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  saveTestInput: (
    projectId: string,
    body: {
      raw_test_input?: string;
      environment_notes?: string;
      attachments?: RequirementAttachment[];
      selected_resource_ids?: string[];
      selected_history_doc_ids?: string[];
    },
  ) =>
    request<TestWorkspace>(`/projects/${projectId}/testing/input`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  analyzeTestResults: (
    projectId: string,
    body: {
      raw_test_input?: string;
      environment_notes?: string;
      attachments?: RequirementAttachment[];
      selected_resource_ids?: string[];
      selected_history_doc_ids?: string[];
    },
  ) =>
    request<TestWorkspace>(`/projects/${projectId}/testing/analyze`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  saveTestAnswers: (
    projectId: string,
    followup_answers: Record<string, RequirementClarificationAnswer>,
  ) =>
    request<TestWorkspace>(`/projects/${projectId}/testing/answers`, {
      method: "PUT",
      body: JSON.stringify({ followup_answers }),
    }),

  generateTestReport: (
    projectId: string,
    body: {
      title?: string;
      verdict_override?: "go" | "conditional_go" | "no_go";
      extra_instruction?: string;
      raw_test_input?: string;
      environment_notes?: string;
      attachments?: RequirementAttachment[];
      selected_resource_ids?: string[];
      selected_history_doc_ids?: string[];
      followup_answers?: Record<string, RequirementClarificationAnswer>;
    },
  ) =>
    request<TestWorkspace>(`/projects/${projectId}/testing/report`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  saveTestDocument: (
    projectId: string,
    body: {
      title: string;
      content_markdown: string;
      verdict?: "go" | "conditional_go" | "no_go";
      note?: string;
    },
  ) =>
    request<TestWorkspace>(`/projects/${projectId}/testing/documents`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  confirmTestDocument: (
    projectId: string,
    docId: string,
    body: { complete_project?: boolean } = {},
  ) =>
    request<TestWorkspace>(
      `/projects/${projectId}/testing/documents/${docId}/confirm`,
      { method: "POST", body: JSON.stringify(body) },
    ),

  chatTestAssistant: (
    projectId: string,
    body: { message: string; current_markdown?: string },
  ) =>
    request<TestWorkspace>(`/projects/${projectId}/testing/chat`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

};
