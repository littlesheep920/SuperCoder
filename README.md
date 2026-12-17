<h1 align="center">SuperCoder</h1>

<p align="center">
  <strong>面向研发团队的 AI 研发资源平台</strong><br>
  把工程师沉淀的 Prompt、Skill、MCP、Tool 等资源登记上来，经过自动测试验证后，按研发阶段检索、导出和复用。
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square" alt="Python 3.12">
  <img src="https://img.shields.io/badge/FastAPI-0.141-009688?style=flat-square" alt="FastAPI">
  <img src="https://img.shields.io/badge/Vue-3-42B883?style=flat-square" alt="Vue 3">
  <img src="https://img.shields.io/badge/MySQL-8.0-4479A1?style=flat-square" alt="MySQL 8.0">
  <img src="https://img.shields.io/badge/DeepSeek-LLM-4D6BFE?style=flat-square" alt="DeepSeek">
  <img src="https://img.shields.io/badge/MCP-stdio-20232A?style=flat-square" alt="MCP">
  <img src="https://img.shields.io/badge/Docker-Compose-2496ED?style=flat-square" alt="Docker Compose">
</p>

<p align="center">
  <a href="#项目预览">项目预览</a> ·
  <a href="#核心功能">核心功能</a> ·
  <a href="#系统流程">系统流程</a> ·
  <a href="#技术栈">技术栈</a> ·
  <a href="#本地运行">本地运行</a> ·
  <a href="#接入-claude-code--cursor">MCP 接入</a> ·
  <a href="./docs/PRD.md">产品文档</a>
</p>

---

## 项目预览

<p align="center">
  <img src="docs/images/design-review.png" width="100%" alt="标准研发流程：系统设计阶段的 Mermaid 图表与 AI 设计评审">
</p>

「标准研发流程」把项目固定为 `需求分析 → 系统设计 → 开发实现 → 集成测试` 四个阶段，每个阶段既能检索、导出团队沉淀的资源，也内置了专属 AI 工作台：需求阶段查漏补缺并生成需求初稿；设计阶段做关键选型、生成带 Mermaid 图表的设计文档并按 P0/P1/P2 评审与一键修订；开发阶段拆解进度对照表、按任务生成给外部编码 Agent 的执行指令并把踩坑提炼为资源草稿；测试阶段结合日志与实测数据核对漏测，生成带 Go / Conditional Go / No-Go 准出结论的验收报告并一键结项。

<table>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="docs/images/discovery.png"><img src="docs/images/discovery.png" width="100%" alt="混合检索工作台"></a><br>
      <b>搜索资源</b><br>
      <sub>关键词 + 向量 + 重排混合检索，打分依据可解释</sub>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="docs/images/verification.png"><img src="docs/images/verification.png" width="100%" alt="自动测试报告"></a><br>
      <b>自动测试</b><br>
      <sub>沙盒跑单元测试 / 模型实跑样例 + 4 维度评分</sub>
    </td>
  </tr>
  <tr>
    <td width="50%" align="center" valign="top">
      <a href="docs/images/requirement-workbench.png"><img src="docs/images/requirement-workbench.png" width="100%" alt="AI 需求工作台"></a><br>
      <b>AI 需求工作台</b><br>
      <sub>对照检查项找遗漏，指出含糊边界，生成可编辑初稿</sub>
    </td>
    <td width="50%" align="center" valign="top">
      <a href="docs/images/design-decisions.png"><img src="docs/images/design-decisions.png" width="100%" alt="AI 设计工作台关键选型"></a><br>
      <b>AI 设计工作台</b><br>
      <sub>提炼关键技术选型，列出方案优缺点供拍板</sub>
    </td>
  </tr>
</table>

<details>
<summary>更多界面截图</summary>

**AI 开发协同工作台**

![AI 开发协同工作台](docs/images/dev-workbench.png)

**AI 测试报告工作台**

![AI 测试报告工作台](docs/images/test-workbench.png)

**手动上传资源**

![手动上传资源](docs/images/register.png)

**系统设计文档中的 Mermaid 架构图**

![系统设计文档中的 Mermaid 架构图](docs/images/design-mermaid.png)

**AI 找资源**

![AI 找资源](docs/images/find.png)

**自定义工作流模板**

![自定义工作流模板](docs/images/workflows.png)

</details>

---

## 核心功能

团队里很多好用的提示词、规范和脚本只躺在某个人的本地目录里，别人不知道、找不到，也不敢直接用。SuperCoder 围绕「**登记 → 验证 → 按阶段组织 → 精准找到 → 直接用上**」这条链路，提供四层能力。

### 📦 资源登记与自动测试

> 上传的资源先跑测试，有真实运行证据才能发布，保证别人拿到的东西确实能用。

- **六类资源统一管理** — `Prompt`、`Skill`、`Tool`、`MCP`、`Agent`、`Workflow` 共用一套 JSON Schema 清单；正文和附件写入受管 Git 仓库，版本状态、测试报告写入 MySQL。
- **两种上传方式** — 「手动上传」选类型、拖文件即可，无需手写 JSON；「AI 上传」读取本地文件或一段描述，由大模型生成规范清单草稿，核对后连同真实文件一起提交。
- **自动测试门禁** — Tool 在隔离沙盒中运行 `tests/` 单元测试；Prompt / Skill / Agent 加载 `eval_cases.json` 真实调用模型执行样例，再由 LLM-as-a-Judge 按 4 个维度打分，总分 ≥ 75 才算通过。
- **防篡改** — 每个文件按真实写入字节计算 SHA-256，测试报告与具体版本的 `artifact_hash` 绑定，内容变了就需要重新测试。

```text
draft ──运行测试──▶ validating ──通过──▶ approved ──发布──▶ published ──▶ deprecated ──▶ retired
```

### 🔍 可解释的混合检索

> 让工程师用一句自然语言就能找到合适的资源，并且知道为什么排在前面。

- **三路召回 + 精排** — BM25 关键词、`Qwen3-Embedding-0.6B` 向量召回经 RRF 融合，再由 `bge-reranker-v2-m3` 交叉编码器精排。
- **阶段感知加权** — 在基础分上叠加「命中当前阶段」「通过自动测试」「跨项目使用次数」三项信号，支持只看本阶段、只看已通过测试。
- **优雅降级** — 向量或重排服务不可用时自动退回关键词检索，并在响应和界面上标出降级状态。
- **AI 找资源** — 基于真实检索候选给出带证据的推荐；没有合适资源时明确拒答并列出考察过的候选，不编造不存在的资源。

在 290+ 项资源、301 条查询 / 852 条相关性标注的离线评测上：

| 检索方式 | Hit@5 | MRR@10 | NDCG@10 | P95 延迟 |
| :--- | :---: | :---: | :---: | :---: |
| 混合检索（BM25 + 向量 + 重排） | **0.944** | **0.856** | **0.706** | 523 ms |
| 纯关键词 BM25 | 0.100 | 0.098 | 0.077 | 121 ms |

### 🧭 标准研发流程与自定义工作流

> 同类项目的阶段划分基本一致，前一个项目在某阶段沉淀的资源，后一个项目到了同一阶段就能直接用。

- **标准研发流程** — 系统内置固定四阶段，无需选模板即可新建项目，各阶段资源在所有标准研发项目间共享。
- **自定义工作流模板** — 团队可自由定义任意阶段的模板，基于模板建项目、推进阶段，在项目中把好用的资源挂到对应阶段。
- **使用反馈驱动排序** — 在项目阶段中导出资源会记录使用次数和反馈（采纳 / 有帮助 / 待改进），反过来影响该阶段的推荐排序。

### 🤖 阶段内置 AI 工作台

> 不只是存资源，还在关键阶段直接帮工程师干活，产出的定稿又会成为后续项目的参考。

- **需求分析** — 上传 `.md / .txt / .docx` 或粘贴原始需求，AI 对照检查清单找出遗漏、指出描述含糊需要确认的地方，再结合过往定稿需求和模板生成可编辑的需求初稿。
- **系统设计** — 自动承接上一阶段的需求定稿（也可单独导入），AI 提炼 3~6 个关键技术选型并给出方案对比；生成带 Mermaid 架构图、状态机的设计文档，页面实时渲染为图表。
- **AI 设计评审** — 输出需求覆盖核对表与 P0/P1/P2 隐患清单，勾选意见后一键修订出新版本。
- **开发实现** — 基于上游需求与设计自动拆解可编辑的开发进度对照表，按任务精准裁剪并缓存给外部编码 Agent（如 Claude Code / Cursor）的执行指令，开发踩坑后可一键提炼为平台资源草稿。
- **集成测试** — 支持自然语言录入与 `.log / .csv / .json / .md / .docx` 实测数据上传，对照前 3 阶段做覆盖核对与漏测追问，生成含 Go / Conditional Go / No-Go 准出结论与 Mermaid 图表的验收报告，定稿后支持一键结项。
- **侧边对话 + 版本管理** — 各阶段右侧对话框均共享当前项目上下文，可直接把修改应用到文档；支持多版本切换、导出 `.md`、确认定稿。
- **跨项目沉淀** — 定稿的需求、系统设计与验收报告会按相关度自动推荐给后续相似项目，下游阶段也能直接展开查阅上游定稿。

---

## 系统流程

```mermaid
sequenceDiagram
    autonumber
    actor A as 工程师 A（项目 1）
    actor B as 工程师 B（项目 2）
    participant Web as Vue 控制台
    participant API as FastAPI
    participant Git as 受管 Git 仓库
    participant DB as MySQL
    participant LLM as DeepSeek
    participant Search as 混合检索

    A->>Web: 上传资源（文件 / AI 生成清单）
    Web->>API: 提交草稿
    API->>Git: 写入清单、正文与附件
    API->>DB: 创建 draft 版本 + SHA-256 摘要

    A->>API: 运行自动测试
    alt Tool 资源
        API->>API: 隔离沙盒运行单元测试
    else Prompt / Skill / Agent
        API->>LLM: 实跑测试样例
        API->>LLM: LLM-as-a-Judge 4 维度评分
    end
    API->>DB: 保存测试报告（与 artifact_hash 绑定）
    A->>API: 测试通过 → 发布，并挂到「需求分析」阶段

    B->>Web: 项目 2 推进到「需求分析」
    Web->>Search: 按阶段检索
    Search-->>Web: 本阶段 + 已测试 + 常用资源优先
    B->>API: 导出资源（或通过 MCP 直接安装到本地）
    API->>DB: 记录使用次数与反馈，反哺排序
```

## 技术栈

| 层次 | 技术 | 用途 |
| :--- | :--- | :--- |
| Web | Vue 3、TypeScript、Vite、Mermaid | 控制台、AI 工作台、图表实时渲染 |
| API | Python 3.12、FastAPI、SQLAlchemy 2、Pydantic 2 | REST API、权限校验、自动测试编排、受管 Git 写入 |
| 异步任务 | Python Worker + MySQL 任务队列、SSE | 资源校验与编排任务、实时事件流 |
| 数据与存储 | MySQL 8.0、Git | 版本状态、测试报告、工作流与审计日志；资源正文与附件 |
| AI 与检索 | DeepSeek、SiliconFlow `Qwen3-Embedding-0.6B` / `bge-reranker-v2-m3` | 自动测试与评分、AI 上传、AI 工作台、向量召回与精排 |
| 编码工具集成 | 纯标准库 stdio MCP Server | 在 Claude Code / Cursor 中检索、查看、安装资源 |
| 部署 | Docker Compose、Nginx | 一键编排 MySQL、API、Worker、Web |

---

## 本地运行

### 环境要求

| 组件 | 要求 | 说明 |
| :--- | :--- | :--- |
| Docker | Compose v2 | 一键启动 MySQL、API、Worker、Web |
| DeepSeek API Key | 可选 | 自动测试评分、AI 上传、AI 找资源与 AI 工作台需要 |
| SiliconFlow API Key | 可选 | 向量召回与重排需要；不配置时自动降级为关键词检索 |
| Python | 3.12 | 仅本地跑测试或 MCP Server 时需要 |
| Node.js | 22+ | 仅本地开发前端时需要 |

### 1. 准备配置

```powershell
Copy-Item .env.example .env
Copy-Item scripts/dev_tokens.example.json scripts/dev_tokens.json
```

> macOS / Linux 使用 `cp` 即可。`.env` 与 `scripts/dev_tokens.json` 均已加入 `.gitignore`，不要提交真实密钥。

在 `.env` 中按需开启外部服务：

```dotenv
# 允许上传资源写入本地 Git 仓库（默认只读，上传会被拒绝）
SUPERCODER_GIT_READ_ONLY=false

# 大模型：自动测试、AI 上传、AI 找资源、AI 工作台
SUPERCODER_EXTERNAL_LLM_ENABLED=true
SUPERCODER_EXTERNAL_LLM_PROVIDER=deepseek
SUPERCODER_EXTERNAL_LLM_BASE_URL=https://api.deepseek.com
SUPERCODER_EXTERNAL_LLM_MODEL=deepseek-chat
SUPERCODER_EXTERNAL_LLM_MAX_OUTPUT_TOKENS=4096
SUPERCODER_LLM_API_KEY=<你的 DeepSeek Key>

# 向量召回 + 重排
SUPERCODER_SEARCH_REMOTE_ENABLED=true
SUPERCODER_EMBEDDING_ENABLED=true
SUPERCODER_RERANK_ENABLED=true
SUPERCODER_SEARCH_API_KEY=<你的 SiliconFlow Key>
```

### 2. 启动服务

```bash
docker compose up --build -d
```

首次启动会自动执行 `infra/migrations/` 下的全部迁移（共 39 张表），并由 `seed` 服务导入 `resources/` 下的示例资源。确认服务可用：

```bash
curl http://localhost:5173/v1/health
```

返回 `"status": "ok"` 且 `missing_tables` 为空即表示数据库就绪。

### 3. 打开控制台

浏览器访问 `http://localhost:5173`，在左下角切换「工程师 / 管理员」身份即可体验：

1. 在「手动上传」或「AI 上传」登记一个资源，进入详情页点击「运行测试」；
2. 在「标准研发流程」新建项目，在需求分析、系统设计、开发实现、集成测试四个阶段使用 AI 工作台，并在「项目管理」统一查看、归档或清理全部项目；
3. 在「搜索资源」或「AI 找资源」中用自然语言查找资源并导出。

| 服务 | 地址 |
| :--- | :--- |
| Web 控制台 | `http://localhost:5173` |
| API | `http://localhost:8000`（Web 已将 `/v1/*` 反向代理到此） |
| MySQL | `localhost:3306`（仅本地调试） |

### 常见问题

| 现象 | 处理方式 |
| :--- | :--- |
| 上传资源时返回 503 | `.env` 中设置 `SUPERCODER_GIT_READ_ONLY=false`，然后 `docker compose up -d api` 重建 |
| AI 功能提示模型未启用 | 检查 `SUPERCODER_EXTERNAL_LLM_ENABLED` 与 `SUPERCODER_LLM_API_KEY`，修改后重建 `api` 与 `worker` |
| 拉取新代码后 `/v1/health` 报缺表 | 已有数据卷不会自动执行新增迁移，按顺序手动导入缺失的迁移文件（`0004`～`0007`），例如：<br>`Get-Content -Raw infra/migrations/0007_test_assistant.sql \| docker exec -i piworksupercoder-mysql-1 mysql -uroot -proot supercoder` |
| 检索结果标记「降级」 | 未配置或无法访问 SiliconFlow，已自动退回关键词检索；补充 `SUPERCODER_SEARCH_API_KEY` 后重建 `api` |
| 接口返回 401 | 确认已创建 `scripts/dev_tokens.json`，请求头使用 `Authorization: Bearer dev-engineer-token` |

停止服务：

```bash
docker compose down
```

该命令保留 MySQL 数据卷；需要完全重置时使用 `docker compose down --volumes`。

---

## 接入 Claude Code / Cursor

`apps/mcp_server/` 是一个零第三方依赖的 stdio MCP Server，提供 5 个工具：`list_workflow_stages`、`search_capabilities`、`recommend_capability`、`get_capability`、`install_capability`。在编码工具的 MCP 配置中加入：

```json
{
  "mcpServers": {
    "supercoder": {
      "command": "python",
      "args": ["-m", "apps.mcp_server.server"],
      "env": {
        "SUPERCODER_API_BASE_URL": "http://localhost:8000",
        "SUPERCODER_API_TOKEN": "dev-engineer-token",
        "SUPERCODER_MCP_INSTALL_DIR": "./.claude/skills"
      }
    }
  }
}
```

只有设置了 `SUPERCODER_MCP_INSTALL_DIR` 才会开放安装工具，且写入严格限制在该目录内。详见 [MCP Server 说明](apps/mcp_server/README.md)。

---

## 目录结构

```text
SuperCoder
├── apps/
│   ├── api/             # FastAPI 后端：领域模型、服务、路由、自动测试与检索
│   ├── web/             # Vue 3 控制台
│   ├── worker/          # 异步任务消费者
│   └── mcp_server/      # stdio MCP Server
├── resources/           # 受管资源仓库（prompts / skills / tools / mcp / agents / workflows）
├── schemas/             # 资源清单 JSON Schema
├── infra/migrations/    # MySQL 迁移脚本（0001 ~ 0007）
├── evals/               # 检索、去重、推荐与工作流离线评测数据
├── scripts/             # 种子数据、校验、实测与评测脚本
├── tests/               # 单元与 API 集成测试
├── docs/                # 产品文档、技术规格与截图
└── docker-compose.yml   # 本地一键编排
```

## 测试与开发规范

```bash
python -m unittest discover -s tests -p "test_*.py"   # 全量单元与 API 测试
python scripts/validate_stage0.py --root .             # 契约、Schema 与明文密钥扫描
cd apps/web && npm ci && npm run build                 # 前端类型检查与生产构建
```

- 仓库自带 `.githooks/pre-commit`（`git config core.hooksPath .githooks` 启用），提交前自动执行契约校验、密钥扫描与 Compose 配置检查。
- GitHub Actions 运行 `python`、`web`、`compose`、`adapters` 四个门禁。
- `scripts/check_*_live.py` 是针对真实 Docker 栈与真实模型的端到端实测脚本，需要先启动服务并配置好 API Key。
- 完整功能范围、数据模型与实现状态见 [产品需求文档](docs/PRD.md)，其他技术规格见 [文档索引](docs/README.md)。
