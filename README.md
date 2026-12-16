# AI 团播资产画布

面向团播运营的模板化素材生产工作台：**选主播 → 选模板 → 批量生成候选 → 单选采用 → 一键出片**。提供 **Web 端** 与 **桌面端** 两种形态，共享同一套 FastAPI 服务、数据格式与模型配置。

## 功能一览

- **无限画布**：节点 DAG（图片输入 / AI 生图 / 抠图 / 遮罩 / 视频生成）、端口连线、等比/自由缩放、小地图、框选、复制粘贴、撤销重做、节点运行、批准模式（人工审核通过后继续下游）、历史版本。
- **运营生产台**：主播库、模板库、多主播 × 多候选并行抽卡、候选网格缩略图、单选采用、按主播出片、停止批次、失败/中断/取消候选重试。
- **统一模型目录**：图片模型（11 个）与视频渠道（6 个）由后端 `/api/models` 单源下发，前端参数面板、设置弹窗、MCP 工具共用。
- **任务治理**：Idempotency-Key 幂等提交（防重复扣费）、节点/批次取消、RunningHub 图片/视频/抠图任务进程重启后自动续跑、不可续跑任务标记为 interrupted、统一错误码与日志脱敏。
- **提示词库**：内置 7 个标准 JSON 提示词来源（后端缓存、搜索、按来源/标签筛选、刷新、自定义来源），一键复制或套用到画布节点。
- **存储治理**：状态数据原子写入、`schemaVersion` 文档版本、画布 ZIP 导出/导入（含引用素材并重命名）、素材统计、孤儿文件检查与安全清理、缩略图 WebP 缓存。
- **MCP 接入**：内置零依赖 stdio MCP 服务，可让 Claude Code / Codex 等 Agent 读取/编辑画布、创建生成流程、查询生成状态。
- **生成偏好**：默认图片模型/尺寸/比例、视频渠道/时长/分辨率/比例、批量候选数，设置页持久化。

## 快速开始

### 1. 安装依赖

```bash
python3 -m pip install -r requirements.txt
# 桌面端原生窗口（可选；未安装时自动回退系统浏览器）
python3 -m pip install -r requirements-desktop.txt
cp .env.example .env   # 按需填写 API Key 等配置
```

### 2. Web 端

```bash
# 本机使用
python3 launcher.py web                      # http://127.0.0.1:8001

# 公司内网访问（务必在 .env 设置 API_KEY）
python3 launcher.py web --host 0.0.0.0 --port 8001
```

### 3. 桌面端

```bash
python3 launcher.py desktop                  # 原生桌面窗口
python3 launcher.py desktop --browser        # 强制使用系统浏览器
python3 launcher.py desktop --data-dir ~/ICTB-data   # 指定数据目录
```

桌面端内部自动选择空闲端口并启动本地服务，关闭窗口后自动退出；数据目录默认当前目录（可用 `--data-dir` 指定）。

### 4. Docker（内网部署）

```bash
docker compose up -d --build
# 数据挂载在 ./data，配置读取 .env
```

## 配置说明（`.env`）

| 变量 | 说明 |
|---|---|
| `OPENAI_API_KEY` / `OPENAI_BASE_URL` / `XHUB_*` | gpt-image-2 同步渠道及兜底渠道 |
| `RUNNINGHUB_API_KEY` / `RUNNINGHUB_BASE_URL` | RunningHub 视频与工作流生图/抠图 |
| `API_KEY` | 非空时所有 `/api/*` 请求需 `X-API-Key` 或 `api_key` 参数（前端会提示输入） |
| `HOST` / `PORT` | 服务监听地址与端口（`launcher.py web` 使用） |
| `PROMPT_SOURCES_BASE_URL` | 提示词来源 JSON 镜像基址（内网可替换） |
| `PROMPT_PREFETCH` / `PROMPT_CACHE_TTL` | 启动后台预热与缓存时长 |
| `FAKE_GENERATION` | 测试/演示模式：跳过真实外部 AI 调用，生成本地占位产物（生产勿开） |

## 目录结构

```
main.py                 FastAPI 入口与全部 HTTP 路由
launcher.py             Web / 桌面统一启动器
mcp_server.py           零依赖 stdio MCP 服务
config.py               环境变量配置
models_catalog.py       模型目录单一来源
canvas_ops.py           画布文档纯操作与校验（后端）
archive_service.py      画布 ZIP 导出导入 + 孤儿清理 + 存储统计
prompt_service.py       提示词来源缓存/搜索/自定义来源
settings_service.py     生成偏好持久化
idempotency.py          Idempotency-Key 持久化
storage.py              本地存储适配（原子写/统计/删除/路径安全）
thumbnail.py            缩略图生成与缓存
utils.py                原子写/读取/日志脱敏
node_types.py / port_resolver.py / executors/ / clients/
                        类型化节点输入、端口解析、执行器与模型客户端
orchestrator/           DAG 引擎、registry(SQLite)、批量编排
static/js/              原生 JS 模块：state/api/ops_engine/canvas/ops/project/material/prompt/workspace/init
index.html / static/styles.css
tests/                  pytest 单元与端到端测试；tests/js 为 Node 纯函数测试
```

## 测试

```bash
# 1) 纯函数/后端单元测试（离线）
python3 -m pytest tests/test_canvas_ops.py tests/test_platform_services.py \
  tests/test_task_governance.py tests/test_mcp_server.py \
  tests/test_registry_sqlite.py tests/test_resume_interrupted.py \
  tests/test_mask_edit_approval.py tests/test_launcher.py -q

# 2) 前端画布纯操作测试
node --test tests/js/ops_engine.test.mjs

# 3) 端到端测试（先启动离线服务，避免消耗真实 API 额度）
FAKE_GENERATION=true PROMPT_PREFETCH=false python3 launcher.py web --port 8001 &
python3 -m pytest tests/test_e2e_mature.py tests/test_e2e.py -q
```

> 说明：沙箱环境下若 `pytest` 内置 `tmp_path` 创建失败，可追加 `--basetemp=tmp_test/pytest_run`。

## MCP 接入（外部 Agent）

1. 启动本地服务（Web/桌面均可）。
2. 打开页面右上角「设置 → MCP 接入」，复制配置到 Claude Code / Codex 等客户端的 MCP 配置。
3. 可用工具：`canvas_list`、`canvas_get_state`、`canvas_get_nodes`、`canvas_list_models`、`canvas_apply_ops`、`canvas_create_generation_flow`、`generation_get_status`、`prompts_search`、`assets_list`、`batch_list`、`batch_get`。

## 稳定性与数据安全

- 画布/模板/批次/素材等 JSON 全部通过临时文件 + 原子替换写入，避免半写文件。
- 画布保存/运行校验节点 ID、类型、坐标与连线合法性；读取旧画布自动剔除悬空/重复连线。
- 任务记录落 SQLite（WAL），启动时自动续跑或收尾；节点写回带 `run_token` 防止旧任务覆盖新一轮结果。
- 日志统一脱敏（API Key、Bearer、data URL、长 Base64）；外部 Agent 工具返回精简状态与固定错误码。
- 删除业务记录不会自动删除素材文件；请在「设置 → 存储管理」定期检查并清理未被任何记录引用的孤儿文件。
- 生产环境暴露到内网时请在 `.env` 设置 `API_KEY`，并通过反向代理限制来源。

## 界面与交互设计

界面采用暖石中性（Studio）设计系统，默认浅色并可在左下角切换深色；强调色使用墨色而非高饱和霓虹，仅以低饱和语义色区分节点类型与状态。交互借鉴：

- **无限画布（basketikun/infinite-canvas）**：左侧资源导航、底部创建 Dock、左下缩放控制、选中/未选中与状态表达、空格平移与撤销重做语义、设置弹窗信息架构。
- **Linear / Figma / tldraw 等工具类 Web 前端**：克制的边框与阴影层次、紧凑的工具栏密度、节点悬浮快捷操作条、单色主按钮、清晰的空状态引导与可发现的快捷键面板（按 `?` 查看）。

快捷键：`空格+拖动` 平移、`滚轮` 缩放、`Shift+拖动` 框选、`Ctrl/⌘+A` 全选、`Ctrl/⌘+C/V` 复制粘贴、`Ctrl/⌘+Z` 撤销、`Ctrl/⌘+Shift+Z` 重做、`Delete` 删除选中、`Ctrl/⌘+S` 保存、`F` 适应全部节点、`Ctrl/⌘+0` 复位视图、`Esc` 取消选择/关闭浮层。
