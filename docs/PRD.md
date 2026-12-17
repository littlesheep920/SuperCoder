# SuperCoder 产品需求文档（PRD）

## 1. 产品定义

SuperCoder 是一个面向研发团队的 **AI 研发资源管理、自动测试、混合检索与分阶段协作平台**。平台将工程师在日常研发中产出的 `Prompt`、`Skill`、`Tool`、`MCP`、`Agent`、`Workflow` 六类资源统一纳入 Git 与 MySQL 管理，通过自动测试把关可用性，通过「标准研发流程」和自定义「工作流模板」按阶段组织资源，帮助团队成员在同类项目推进到相同阶段时直接查找、导出并使用经过验证的成熟资源。

### 1.1 目标用户与核心痛点

- **一线研发工程师**：在需求分析、系统设计、开发实现、集成测试等环节积累了大量提示词、规范技能、校验脚本和 MCP 工具；通过平台直接上传文件、运行自动测试并挂入对应研发阶段，后续项目可直接复用。
- **团队负责人 / 平台管理员**：管理研发流程规范、审核资源发布状态、审计全链路操作日志并监控异步任务运行状态。

### 1.2 核心业务闭环

1. **资源上传与托管**：工程师通过「手动上传」（表单 + 本地多文件拖拽/粘贴）或「AI 上传」（上传本地文件或文字描述，由大模型生成规范清单草稿并连同真实文件一起提交），把资源写入受管 Git 仓库并在 MySQL 建立草稿版本。
2. **自动测试与发布**：在资源详情页点击「运行测试」，Tool 类资源在隔离 Python 沙盒中自动执行单元测试，Prompt / Skill / Agent 类资源真实调用 DeepSeek 模型运行测试样例并由 4 维度 LLM-as-a-Judge 评分（总分 ≥ 75 分通过）。测试通过后，资源作者本人可直接确认发布，管理员也可执行人工审核发布。
3. **分阶段协作与复用**：
   - **标准研发流程**：系统内置固定的四阶段流程（`需求分析 → 系统设计 → 开发实现 → 集成测试`），工程师无需选择模板即可直接新建项目，在各阶段搜索、导出或添加好用资源，供所有标准研发项目共享。
   - **自定义工作流模板与项目管理**：团队可自由定义任意多阶段的工作流模板，基于自定义模板创建项目，并在项目推进过程中沉淀和复用阶段资源。
4. **精准检索与编码工具直连**：平台提供混合检索（BM25 关键词 + 向量召回 + 交叉重排 + 阶段/评测/使用次数加权）、AI 找资源推荐以及本地 stdio MCP Server，支持在网页端或 Claude Code / Cursor 中直接检索并导出使用。

---

## 2. 核心设计原则

1. **Git 与 MySQL 双权威分工**：受管 Git 仓库保存资源清单（`resource.yaml`）、正文文件（`PROMPT.md` / `SKILL.md` / `tool.py` / `MCP.md` / `AGENT.md` / `WORKFLOW.md`）、测试样例（`eval_cases.json`）及附带文件；MySQL 保存版本状态、自动测试报告、工作流与项目实例、使用计数及哈希链审计日志。每次提交均按写入字节实时计算 SHA-256 校验摘要。
2. **先测试、后发布**：所有新上传资源初始状态统一为 `draft`，自动测试报告与具体版本的 `artifact_hash` 强绑定；发布门禁确保线上可检索、可导出的资源具备真实运行验证证据。
3. **固定标准流程与自定义模板并行**：团队日常高频项目直接走系统内置的「标准研发流程」，零配置启动；特殊专项或跨部门协作通过「工作流模板」自由编排阶段，并在「项目管理」中独立追踪。
4. **检索结果可解释、可降级**：混合检索返回匹配总分、各分项得分与高亮片段；当外部向量或重排服务不可用时自动降级为关键词检索，并在响应头与界面上明确标示降级状态。
5. **时间与审计一致性**：服务端所有时间戳均按 UTC 存储并在 API 响应中携带明确 UTC 时区标识（`Z` / `+00:00`），前端统一换算为浏览器本地时区展示；审计日志采用前后哈希链记录关键写操作。

---

## 3. 角色与权限

平台采用简洁的两档核心角色（另保留只读成员权限用于最小访问控制）：

| 角色 | 界面身份 | 核心能力 |
| --- | --- | --- |
| 工程师（`engineer`） | 研发工程师 | 上传资源（手动/AI）、编辑本人草稿、运行自动测试、发布本人通过测试的资源、创建与管理自定义工作流模板、在「标准研发流程」与「项目管理」中新建/推进项目、关联阶段资源、导出资源、检索与使用 MCP |
| 管理员（`admin`） | 平台管理员 | 拥有工程师全部权限，额外具备跨作者审核/发布/下线资源、编辑或删除任意自定义模板、查看全站审计日志与管理系统任务等权限 |

前端左下角身份切换栏支持在开发演示环境下快速切换「工程师」「管理员」或自定义 Bearer Token，所有鉴权最终由后端接口强制校验。

---

## 4. 领域模型

### 4.1 六类能力资源

所有资源遵循统一的 JSON Schema（`schemas/resource.schema.json`，`schema_version: "1"`），核心公共字段包括 `kind`、`slug`、`name`、`version`、`description`、`tags`、`categories`、`runtimes`、`inputs`、`outputs`、`permissions`、`dependencies`、`entrypoint`、`status`、`owner_team`，并按类型携带专属配置段：

| 类型（`kind`） | 入口文件 | 典型用途 |
| --- | --- | --- |
| `prompt` | `PROMPT.md` | 系统提示词、任务指令、结构化模板与少样本示例 |
| `skill` | `SKILL.md` | 工程操作 SOP、评审清单与带约束的场景规范 |
| `tool` | `tool.py` | 可执行校验脚本或自动化小工具（可附带 `tests/test_tool.py`） |
| `mcp` | `MCP.md` | MCP 外部工具服务接入配置（支持 `stdio` / `sse` / `streamable-http`） |
| `agent` | `AGENT.md` | 具备明确角色定位、模型配置与上下文策略的智能体定义 |
| `workflow` | `WORKFLOW.md` | 多节点编排流程定义与重试/审批策略 |

支持声明的运行时环境包括：`claude-code`、`cursor`、`kiro`、`dify`、`openai-compatible-agent-runtime`。

### 4.2 资源版本生命周期

资源版本流转状态为：`draft` → `validating` → `pending_review` / `approved` → `published` → `deprecated` → `retired`。

- 上传资源后创建 `draft` 版本；
- 运行自动测试通过后可直接推进至 `approved`，由资源作者本人或管理员一键发布为 `published`；
- 未发布草稿支持撤回（`DELETE /v1/resources/{resource_id}`）；已发布版本支持标记废弃（`deprecated`）与后续退役（`retired`）。

### 4.3 工作流、项目与阶段关联模型

- **标准研发流程（系统内置）**：`category = "builtin_fixed"`，`slug = "builtin-standard-rd-flow"`，固定 4 阶段（`需求分析`、`系统设计`、`开发实现`、`集成测试`），系统自动初始化并禁止通过模板接口修改或删除。
- **自定义工作流模板（`workflow_template` + `workflow_stage`）**：团队自由创建、编辑、排序阶段与删除。
- **项目实例（`project_instance`）**：绑定到标准研发流程或某个自定义模板，记录当前所处阶段（`current_stage_id`）及状态（`active` / `completed` / `archived`）。
- **阶段资源关联（`stage_resource_binding`）**：将已发布资源关联到某流程的特定阶段，并记录来源项目、适用说明与添加人。
- **阶段使用记录（`stage_reuse_event`）**：记录工程师在某项目某阶段导出/使用资源的行为与反馈（`adopted` / `helpful` / `needs_work`），驱动阶段推荐排序与使用次数统计。

### 4.4 数据库表结构（共 39 张表）

- **基础资源与治理表（`0001_stage0_contract.sql`，16 张）**：`resource`、`resource_version`、`resource_tag`、`resource_category`、`resource_runtime`、`resource_dependency`、`resource_review`、`workflow_definition`、`workflow_run`、`job`、`job_event`、`resource_usage`、`resource_index_status`、`resource_duplicate_candidate`、`resource_evaluation`、`audit_log`。
- **身份与授权投影表（`0002_stage1_extensions.sql`，6 张）**：`user_identity_projection`、`team_identity_projection`、`team_membership_projection`、`role_capability_projection`、`resource_permission`、`authorization_grant_projection`。
- **自动测试与阶段协作表（`0003_stage_reuse_and_verification.sql`，6 张）**：`resource_verification_run`、`workflow_template`、`workflow_stage`、`project_instance`、`stage_resource_binding`、`stage_reuse_event`。
- **AI 需求分析工作台表（`0004_requirement_assistant.sql`，3 张）**：`project_requirement_session`、`project_requirement_document`、`project_requirement_message`。
- **AI 系统设计工作台表（`0005_design_assistant.sql`，3 张）**：`project_design_session`、`project_design_document`、`project_design_message`。
- **AI 开发协同工作台表（`0006_dev_assistant.sql`，2 张）**：`project_dev_session`、`project_dev_message`。
- **AI 测试报告工作台表（`0007_test_assistant.sql`，3 张）**：`project_test_session`、`project_test_document`、`project_test_message`。

---

## 5. 功能范围

### 5.1 前端控制台页面（Vue 3 + TypeScript + Vite）

控制台采用暖纸面编辑风格（Warm Editorial Paper）与左侧分组导航，共三大功能区：

| 导航分组 | 页面名称 | 路由 | 核心能力 |
| --- | --- | --- | --- |
| 工作流 | 标准研发流程 | `/standard-flow` | 固定 4 阶段单行进度条、免选模板一键新建项目；阶段 1 内置「AI 需求工作台」（需求诊断、边界澄清、初稿生成、侧边对话与定稿沉淀）；阶段 2 内置「AI 设计工作台」（自动承接阶段 1 需求或直接粘贴/导入文档、关键技术选型拍板、生成含实时 Mermaid SVG 图表的系统设计文档、AI 需求覆盖核对与 P0/P1/P2 评审及一键修订、侧边对话与定稿沉淀）；阶段 3 内置「AI 开发工作台」（AI 拆解可编辑进度对照表、按任务精准裁剪并缓存给外部编码 Agent 的执行指令、开发踩坑一键提炼为平台资源草稿及侧边对话）；阶段 4 内置「AI 测试报告工作台」（自然语言录入与 `.log/.csv/.json/.md/.docx` 实测数据上传、对照前 3 阶段覆盖核对与漏测追问、生成含 Go/Conditional Go/No-Go 准出结论条与 Mermaid 饼图的验收报告、确认定稿沉淀历史参考并支持一键结项） |
| 工作流 | 工作流模板 | `/workflows` | 浏览与新建自定义工作流模板、增删改阶段顺序、查看并管理各阶段关联资源、一键用该模板建项目 |
| 工作流 | 项目管理 | `/projects` | 统一查看与管理全部项目，支持按「全部 / 标准流程 / 自定义」及归档状态筛选、查看结项状态、推进阶段、复用资源、归档或删除项目，点击标准研发流程项目可一键直达 `/standard-flow` 对应工作台 |
| 资源库 | 搜索资源 | `/discovery` | 三栏混合检索台：左侧类型/标签/运行时筛选、中间排序结果列表与高亮、右侧打分依据与详情预览 |
| 资源库 | AI 找资源 | `/find` | 能力发现 Agent 交互入口：用自然语言描述任务，系统基于真实检索候选输出带证据的推荐结论，或给出可审计的拒答理由 |
| 资源库 | 全部资源 | `/resources` | 按类型、状态、标签分页浏览全库资源并进入详情页 |
| 资源库 | 资源详情 | `/resources/:id` | 查看资源元信息、版本切换、运行「自动测试」查看分项评分与用例详情、执行提交/发布/废弃状态流转、导出运行时压缩包 |
| 资源库 | AI 上传 | `/register/draft` | 拖拽/选择本地多文件或输入文字说明 → AI 读取文件内容生成规范清单草稿 → 在线核对差异、编辑清单与正文 → 确认并连同真实文件、附件及测试样例一起保存为草稿 |
| 资源库 | 手动上传 | `/register` | 零 JSON 填表上传：卡片选类型、拖拽/多选本地文件或填入示例模板、支持多附件与测试样例编辑、一键提交为草稿；页面底部折叠保留高级原始 JSON 提交模式 |
| 系统 | 任务监控 | `/jobs` | 查看异步任务队列状态、事件流时间线（支持 SSE 实时流与轮询兜底）、重试失败任务与取消任务 |
| 系统 | 审计日志 | `/audit` | 按操作人、动作、实体类型、结果筛选审计事件，按自然日分组以本地时间展示，并在前端校验哈希链完整性 |

此外还保留版本历史（`/resources/:id/versions`）、评审记录（`/resources/:id/reviews`）、依赖视图（`/resources/:id/dependencies`）与编排运行复盘（`/workflow-runs`）子页面。

### 5.2 自动测试（Verification Gate）

- **Tool 类资源**：在受限子进程沙盒中隔离环境变量，自动运行资源目录下的 `tests/` 单元测试并检查退出码与超时控制。
- **Prompt / Skill / Agent 类资源**：加载 `eval_cases.json`（缺失时自动生成默认业务样例），真实调用 DeepSeek（`deepseek-chat`）执行目标指令，随后由 LLM-as-a-Judge 按相关性、完整性、可执行性、格式清晰度 4 个维度打分（满分 100，≥ 75 分为通过）。
- 每次运行结果持久化写入 `resource_verification_run`，前端在资源详情页的「自动测试」面板完整展示总分、4 维得分、每条用例的模型实际输出与评语。

### 5.3 资源导出与编码工具集成

- **网页端导出**：支持在资源详情页、「标准研发流程」及「项目管理」页一键点击「导出」，下载面向目标运行时的标准压缩包（如 `claude-code`、`deepseek-harness`、`chatgpt`），同时返回内容摘要与能力兼容提示；在项目阶段中导出会自动累计该资源的使用次数。
- **内置 MCP Server（`apps/mcp_server/`）**：零第三方依赖纯 Python 标准库实现，通过 stdio 协议对接 Claude Code / Cursor，暴露 5 个工具：
  1. `list_workflow_stages`：列出工作流模板及各阶段 ID 与关联资源数
  2. `search_capabilities`：按关键词与阶段上下文检索已发布资源
  3. `recommend_capability`：调用能力发现接口获取带证据推荐
  4. `get_capability`：查看资源完整清单与内容详情
  5. `install_capability`：下载并安全解压安装资源包到本地工作区

---

## 6. 检索与阶段推荐机制

1. **三路混合召回与重排（`POST /v1/search/resources`）**：
   - 关键词通道：基于正文、名称、描述、标签、别名的 BM25 词法打分；
   - 向量通道：调用 SiliconFlow `Qwen/Qwen3-Embedding-0.6B`（1024 维）计算语义相似度；
   - 融合与重排：通过 RRF 融合候选集，并调用 `BAAI/bge-reranker-v2-m3` 交叉编码器精排。
2. **阶段优先推荐（`POST /v1/search/stage-resources`）**：
   - 在混合检索基础分之上，叠加三项工程质量信号：命中当前项目/模板阶段加权、通过自动测试及高分加权、历史跨项目使用次数对数加权；
   - 支持「只看本阶段（`strict_stage`）」与「只看已通过评测（`verified_only`）」过滤开关。
3. **能力发现 Agent（`POST /v1/discovery/recommend`）**：
   - 基于混合检索召回的真实已发布资源生成结构化推荐与适用说明；当无足够匹配候选时明确拒答并列出已考察候选，杜绝凭空捏造不存在的资源。

---

## 7. 质量指标

### 7.1 检索归档基线（`evals/results/BASELINE-stage2-retrieval-*.json`）

当前仓库已归档针对 **290 项**资源语料、**301 条查询 / 852 条相关性标注**（`evals/retrieval/stage2_queries.jsonl` 与 `stage2_qrels.jsonl`）的离线检索评测结果：

| 配置档（Profile） | 检索方式 | Hit@5 | MRR@10 | NDCG@10 | 零结果查询 | P95 延迟 |
| --- | --- | --- | --- | --- | --- | --- |
| `hybrid` | BM25 + `Qwen3-Embedding-0.6B` (1024d) + `bge-reranker-v2-m3` | `0.944` (`0.9435`) | `0.856` (`0.8556`) | `0.706` (`0.7062`) | 0 | `523` ms |
| `keyword` | 纯关键词 BM25 基线 | `0.100` (`0.0997`) | `0.098` (`0.0980`) | `0.077` (`0.0765`) | 267 | `121` ms |

### 7.2 评测数据边界说明

- **语料来源**：290 项语料中包含大量工程示例（example）资源与合成对照样本，用于稳定复现检索算法改进幅度，实际生产效果仍需结合企业真实资源持续复测。
- **标注特征**：当前 852 条相关性判断由**单标注者**完成，且部分查询**只有 1 个相关资源**（单答案查询），导致 NDCG@10 对首位排序较为敏感。
- **延迟口径**：`523` ms 为服务**预热**后的本地/上游实测 P95 值；进程首次冷启动或外部 Embedding / Rerank 接口网络波动时可能出现瞬时延迟**尖峰**。

### 7.3 工程验证基线

- 自动化测试：涵盖契约、权限、自动测试门禁、工作流与阶段复用、混合检索、多文件上传与 MCP 协议，共 800+ 单元测试用例全部通过。
- 界面无障碍与端到端验证：16 组前台配色全部满足 WCAG AA 对比度标准；Docker Compose 实库（MySQL 8.0.40 + DeepSeek + SiliconFlow）端到端测试与 MCP 实连测试全部通过。

---

## 8. 接口与集成

- **REST API（`/v1/*`）**：后端共实现 **96 个路由**，覆盖 OpenAPI 冻结契约中的 **43 个操作**（`apps/api/openapi.stage0.yaml`），以及阶段工作流（15 路由）、AI 需求分析工作台（9 路由）、AI 系统设计工作台（11 路由）、AI 开发协同工作台（9 路由）、AI 测试报告工作台（9 路由）、自动测试（2 路由）、阶段检索（1 路由）、AI 草稿与提交（3 路由）、导出（2 路由）及契约外运行态探针端点（`/health`、`/ready`、`/auth/me`）。
- **外部模型与检索服务**：通过 `.env` 配置 OpenAI 兼容接口（当前实测接入 DeepSeek `deepseek-chat` 与 SiliconFlow `Qwen/Qwen3-Embedding-0.6B` / `BAAI/bge-reranker-v2-m3`），所有外部调用支持超时保护与安全降级。
- **本地开发与 CI 门禁**：仓库配置 `.githooks/pre-commit`，提交前自动执行 Stage 0 校验（含明文密钥扫描、Schema 与契约检查）、Stage 1 校验与 `docker compose config` 检查。

---

## 9. 安全要求

1. **受管路径边界保护**：所有 Git 读写与多文件上传均执行严格相对路径规范化与目录逃逸校验，禁止绝对路径、`..` 遍历及覆盖保留文件（如 `resource.yaml`）。
2. **文件完整性校验**：所有上传正文、测试样例和附带文件均由服务端按真实写入字节计算 `sha256:` 摘要，并与 `artifact_hash` 绑定至版本记录、评审记录与自动测试报告。
3. **沙盒与密钥防护**：Tool 单元测试在隔离环境中执行并清洗敏感环境变量；仓库内置明文密钥扫描脚本阻止密钥误提交；所有 `.env` 与本地令牌文件纳入 `.gitignore`。
4. **权限强制后端校验**：前端界面按能力裁剪操作按钮，服务端接口对所有写操作独立执行角色校验与资源所有权校验。
5. **可验证审计链**：关键治理与项目阶段操作写入 `audit_log` 并串联 `previous_event_hash` 与 `event_hash`，支持客户端实时核验日志连续性。

---

## 10. 系统架构与部署

平台通过根目录 `docker-compose.yml` 一键编排 4 个容器服务：

| 服务 | 技术栈 | 端口 / 职责 |
| --- | --- | --- |
| `mysql` | MySQL 8.0 | `3306`，持久化全部 39 张业务、治理、测试、工作流与 AI 工作台表 |
| `api` | Python 3.12 + FastAPI + SQLAlchemy | `8000`，提供全部 `/v1/*` REST API、自动测试执行、混合检索与受管 Git 写入 |
| `worker` | Python 3.12 后台进程 | 异步消费 `job` 队列并写入 `job_event` |
| `web` | Vue 3 + Vite 构建 + Nginx 1.27 | `5173`，托管静态前端并将 `/v1/*` 反向代理至 `api:8000` |

### 关键基础设施组件实现情况

| 组件 | 状态 | 当前说明 |
| --- | --- | --- |
| MySQL 8.0 | 已实现并验证 | 主持久化存储，承载 0001～0007 全部 39 张表 |
| 受管 Git 仓库 | 已实现并验证 | 存储资源清单、正文、测试样例与多附件 |
| DeepSeek LLM | 已实现并验证 | 驱动自动测试执行与评分、AI 上传草稿生成、AI 找资源推荐以及标准研发流程 4 阶段 AI 工作台 |
| SiliconFlow Embedding & Rerank | 已实现并验证 | 驱动 1024 维向量检索与交叉编码器精排 |
| Qdrant | 未实现 | 当前向量索引在内存/本地计算，代码库未引入 Qdrant 客户端 |
| Redis | 未实现 | 当前任务队列与状态均直接由 MySQL 承载，代码库未引入 Redis 客户端 |

---

## 11. 实现状态

### 11.1 模块成熟度矩阵

| 领域 / 模块 | 实现状态 | 当前能力摘要 |
| --- | --- | --- |
| 资源上传（手动多文件表单 + AI 读文件上传） | 已实现并验证 | 支持 6 类资源、多附件、测试样例导入、自动算 SHA-256 与落盘入库 |
| 自动测试门禁（Python 沙盒 + LLM-as-a-Judge） | 已实现并验证 | 实测打分、4 维报告持久化、通过后支持作者本人快速发布 |
| 标准研发流程（固定 4 阶段全链路 AI 工作台） | 已实现并验证 | 内置 `需求分析 → 系统设计 → 开发实现 → 集成测试`，免选模板直接建项目；4 个阶段分别嵌入 AI 需求分析、AI 系统设计（含 Mermaid SVG 与 P0/P1/P2 评审）、AI 开发协同（进度对照表、按任务缓存外部 Agent 执行指令、踩坑提炼资源草稿）与 AI 测试报告工作台（自然语言与 `.log/.csv/.json` 数据上传、漏测核对、Go/No-Go 验收报告与一键结项）；各阶段产物自动流转并沉淀跨项目历史参考库 |
| 工作流（自定义模板与项目管理） | 已实现并验证 | 自由增删改阶段、阶段关联资源、跨项目导出复用与使用次数统计 |
| 混合检索与阶段优先推荐 | 已实现并验证 | BM25 + 向量 + 重排 + 阶段/评测/使用加权，支持降级回退 |
| 能力发现 Agent（AI 找资源） | 已实现并验证 | 基于真实已发布候选输出带证据推荐与可审计拒答 |
| MCP Server 集成 | 已实现并验证 | 提供 5 个 stdio 工具，支持 Claude Code / Cursor 检索与安装资源 |
| 审计日志、任务监控与两档角色权限 | 已实现并验证 | 哈希链审计、UTC 时区统一与本地时间渲染、SSE 任务事件流、`engineer`/`admin` 两档权限 |
| 平台评测自动化定时回归与外部 SSO 目录同步 | 未开始 | 离线检索评测脚本可手动执行；定时回归调度、外部企业 IdP/SSO 实时同步与多租户隔离规划在后续迭代 |

### 11.2 契约覆盖汇总

- OpenAPI 冻结契约（`apps/api/openapi.stage0.yaml`）：**43 个操作**（均已实现）
- 当前 API 路由总数：**96 个路由**（含冻结契约及扩展工作流/需求/设计/开发/测试工作台/自动测试/上传/导出路由）
- 契约外基础探针端点：`/health`、`/ready`、`/auth/me`
