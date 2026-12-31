---
name: dramaclip-agent
description: 短剧解说成片的 Agent 工具网关——通过 HTTP 或 MCP（stdio）调用 DramaClip 的项目发现、剧集分析摘要与单集证据、故事理解、文案审查、复述质检、候选标题与发布物料、方案详情、生产链编排、导出记录与任务状态查询。需要审查短剧解说文案、检查可懂度、读取分析/故事结果、生成标题/发布物料，或把 DramaClip 能力接进其他 agent 流程时使用。
license: MIT
compatibility: >-
  DramaClip 桌面客户端（Windows 10/11）或源码部署（Python 3.12+ 与 uv，service/.venv 就绪）；
  文本审查端点零配置可用，出稿/复述端点需配置文案 LLM；生产链端点仅桌面内建网关可用。
metadata:
  owner: efarsoft
  version: "0.3.1"
  source: https://github.com/efarsoft/DramaClip
---

# DramaClip Agent

短剧解说能力的本机工具面：**部署本项目 → 起网关 → HTTP 或 MCP 调用**，用完即停。

## 能力面

### 文本工具面（独立 CLI 即可全功能）

| 端点 | 作用 | 需要 LLM |
|------|------|---------|
| `POST /tools/audit_script` | 审查解说剧本（空钩/编造锚点/跨集因果/集号缺失/剧透等） | 否 |
| `POST /tools/audit_copy` | 审查逐槽文案（槽位覆盖/收尾句/数字读法/元叙述等） | 否 |
| `POST /tools/retell_check` | 闭卷复述测试（只听一遍能否复述主线，输出卡点与通过结论） | 是 |
| `POST /tools/draft_titles` | 六类句式候选标题 ×8 + 发布文案 + 话题标签 | 是 |

### 生产链面（仅桌面内建网关可用）

| 端点 | 作用 |
|------|------|
| `POST /tools/list_projects` | 列出本机项目与 `project_id`，作为项目级调用入口 |
| `POST /tools/get_project` | 读取项目设置与已登记剧集（只读，不触发扫描） |
| `POST /tools/list_modes` | 读取八个基础模式、模板卡 id 与当前覆盖 |
| `POST /tools/list_analysis_episodes` | 读取各集分析状态、转写/高光计数与音量摘要 |
| `POST /tools/get_analysis_episode` | 按集读取 ASR、高光、冲突分、画面轨与人物表 |
| `POST /tools/get_story_understanding` | 读取已生成的故事理解证据层及 stale 状态（不触发生成） |
| `POST /tools/list_jobs` | 查询最近任务列表，可按进行中过滤；不开放取消/清理 |
| `POST /tools/produce_chain` | 分析到终态 → 规划到终态；可用 `auto_export=true` + `max_exports`（1..3）自动批量导出 |
| `POST /tools/list_plans` | 列出项目已落库方案，取 `plan_id` |
| `POST /tools/get_plan` | 读取单条方案详情、文案槽位、门禁状态与成本账 |
| `POST /tools/publish_pack` | 读取标题、简介、标签、CTA 与发布自查清单 |
| `POST /tools/list_exports` | 列出项目导出记录与自检结果 |
| `POST /tools/export_submit` | 按 `plan_id` 提交出片 |
| `POST /tools/job_status` | 查分析/规划/出片 job 的状态与进度 |
| `POST /tools/export_status` | 查单条出片记录终态与自检成绩单 |

`produce_chain` 默认 `auto_export=false`，此时只到方案为止、不提交导出；显式开启自动导出
才由网关调用批次导出器。文本工具零配置开箱即用；LLM 类端点需要 `llm.*` 配置。

## 安装引导：先选路线

| | 路线一：已用桌面客户端 | 路线二：源码部署 |
|---|---|---|
| 适合 | 已装/想要桌面产品（GUI 全流程出片） | 只想要 agent 工具面，不要 GUI |
| 额外前置 | 无（网关内置于客户端） | git + Python 3.12+ + uv |
| LLM 配置来源 | 客户端「引擎中心」配一次 | 命令行写入本机库（见下） |
| clone 仓库 | HTTP 调用不需要 | 需要（完整）；MCP 桥接脚本也在仓库内 |

### 路线一：已装（或准备装）桌面客户端（零 clone、零 Python）

1. 打开桌面应用的「偏好设置 → Agent 网关」，启用并保存（端口默认 8340；token 首次启用
   自动生成并回填显示，改动热生效）。
2. 调用：`curl http://127.0.0.1:8340/health` 应返回 ok；`/tools/*` 请求携带
   `Authorization: Bearer <设置页显示的 token>`。
3. 出稿/复述需要先在客户端「引擎中心」配置文本模型；审查端点无此要求。

### 路线二：源码部署

前置：git、Python 3.12+、uv（`pip install uv` 或官方安装脚本）。

```bash
git clone https://github.com/efarsoft/DramaClip.git
cd DramaClip/service
uv sync --extra dev          # 文案/审查/标题只需 dev；--extra ml 仅整条分析管线才要
```

配置 `llm.*`（仅出稿/复述需要；审查可跳过），两种方式任选：

```bash
# 方式 A：命令行直接写（把 sk-xxx 换成你的 key；DeepSeek 官方端点实测可用）
uv run python -c "
import sqlite3
from pathlib import Path
from dramaclip.infra.storage import db
from dramaclip.infra.storage.repos import settings as repo
conn = db.connect(Path('../data/data.db'))
db.migrate(conn)
for k, v in {'llm.base_url': 'https://api.deepseek.com', 'llm.model': 'deepseek-chat', 'llm.api_key': 'sk-xxx'}.items():
    repo.set_value(conn, k, v)
print('llm 配置完成')
"

# 方式 B：起一次桌面应用，在「引擎中心」配置（会写入同一个库）
```

## 启动网关（两路线共用）

```bash
uv run python tools/agent_server.py          # 默认 127.0.0.1:8340
# 输出两行：网关地址 + AGENT_TOKEN=xxx（token 每次启动随机生成，记下来；Ctrl+C 停止）
```

健康检查（无需 token）：`curl http://127.0.0.1:8340/health`

## HTTP 调用

所有 `/tools/*` 端点须带 `Authorization: Bearer <AGENT_TOKEN>`。完整字段契约与错误码见
[references/api.md](references/api.md)。

```bash
# 审查逐槽文案（零配置即用）
curl -s -X POST http://127.0.0.1:8340/tools/audit_copy \
  -H "Authorization: Bearer $AGENT_TOKEN" -H "Content-Type: application/json" \
  -d '{"lines": [{"id": "s1", "text": "开场文案"}], "slots": [{"id": "s1", "task": "开场抛反差", "start": 0, "end": 12.5, "lines": "区间内台词"}]}'

# 生成候选标题 + 发布物料（需 llm 配置；中文 body 建议 UTF-8 文件体：--data-binary @body.json）
curl -s -X POST http://127.0.0.1:8340/tools/draft_titles \
  -H "Authorization: Bearer $AGENT_TOKEN" -H "Content-Type: application/json" \
  -d '{"narration_texts": ["把这条片的解说文案整段贴在这里。"]}'
```

## MCP 接入（stdio）

仓库根 `.mcp.json` 已把 `service/tools/mcp_server.py` 配成 stdio MCP server；它不运行业务，
只把 MCP 工具调用转发到本机 Agent 网关。先在客户端启用网关（或在 `service/` 起
`tools/agent_server.py`），再让 MCP 客户端加载 `.mcp.json` 即可。

- 工具名：`dramaclip_audit_script`、`dramaclip_audit_copy`、`dramaclip_retell_check`、
  `dramaclip_draft_titles`、`dramaclip_list_projects`、`dramaclip_get_project`、
  `dramaclip_list_modes`、`dramaclip_list_analysis_episodes`、
  `dramaclip_get_analysis_episode`、`dramaclip_get_story_understanding`、
  `dramaclip_list_jobs`、`dramaclip_produce_chain`、`dramaclip_list_plans`、
  `dramaclip_get_plan`、`dramaclip_publish_pack`、`dramaclip_list_exports`、
  `dramaclip_export_submit`、`dramaclip_job_status`、`dramaclip_export_status`
- 配置：`DRAMACLIP_AGENT_URL`（默认 `http://127.0.0.1:8340`）、`DRAMACLIP_AGENT_TOKEN`；
  未显式传 token 时，按 `DRAMACLIP_DATA/data.db` 或项目根 `data/data.db` 的
  `agent_gateway.*` 设置读取。MCP 进程与桌面版数据目录不同时，用环境变量显式指定 token。
- 独立使用：`cd service && uv run python tools/mcp_server.py --url http://127.0.0.1:8340 --token <token>`
- 生产链工具同样只在桌面内建网关有完整能力；独立 CLI 的生产链端点如实返回 501

## 注意事项

- 网关只绑 127.0.0.1 回环 + Bearer token；token 不要写进任何文件或提交。
- 端口被占换端口：`--port 8341`。Git Bash 下 curl 发中文 body 是本地码页编码，服务端
  拒绝非 UTF-8——中文请求体写成 UTF-8 文件用 `--data-binary @file` 发送。
- **端点面分两档**：文本工具面（audit/draft/retell）独立 CLI 即可全功能；项目、分析结果、
  故事理解、任务列表、方案、发布包、导出与生产链端点复用服务内统一 RPC dispatcher/执行池，
  需桌面内建网关注入，独立 CLI 起则**如实 501**
  （`reason: not_implemented_in_this_gateway`），不静默假绿。
- **只读优先**：`list_projects`、`get_project`、`list_modes`、`list_analysis_episodes`、
  `get_analysis_episode`、`get_story_understanding`、`list_jobs`、`list_plans`、`get_plan`、
  `publish_pack`、`list_exports`、`job_status`、`export_status` 不提交渲染、不触发分析重建或
  故事理解生成；只有 `produce_chain` 与 `export_submit` 会创建作业，自动导出还受显式
  `max_exports` 上限约束。
- 文案规则的单一真相源在引擎常量；`skills/dramaclip-narration/` 是给本项目内 agent 的
  方法论 skill（规则快照自动导出，漂移有测试守卫）。改规则改常量，勿改文档。
- 仅供学习研究；遵守目标平台条款，控制请求频率。
