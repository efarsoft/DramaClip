---
name: dramaclip-produce
description: 短剧成片生产链一条龙执行——把已导入素材的剧从「分析→规划→出片」无人值守跑完，并查询各阶段任务状态。当需要为 DramaClip 项目批量出片、跑完整生产链、或查询分析/规划/出片任务的进度与结果时使用。
license: MIT
compatibility: >-
  DramaClip 服务已启动（网关需服务内 Router，独立 CLI 会如实回 501），项目已建且素材已导入；
  未配文案 LLM 时用 raw_clip 这个免文案模式。
metadata:
  owner: efarsoft
  version: "0.3.1"
  source: https://github.com/efarsoft/DramaClip
---

# DramaClip 生产链

复用服务内网关（`/tools/produce_chain` 一条龙 + 独立阶段端点），与桌面端同一份库函数，契约零漂移。**本 skill 不改提示词不改规则**——文案质量请用 `dramaclip-narration`。

## 前置条件

- 服务已启动（网关需要服务内 Router；独立 CLI 会如实回 501 不假绿）
- 项目已建且素材已导入（`project_id` 在手）

## 一条龙执行

```text
工具：/tools/produce_chain（MCP：dramaclip_produce_chain）
入参：project_id（必填）、modes（非空数组，如 ["raw_clip"] 免文案 / ["full_narration"] 需文案 LLM）、k（每模式条数，默认 1）
可选：auto_export（默认 false）、max_exports（auto_export=true 时必填，整数 1..3）、analysis_timeout_s / plan_timeout_s（默认 3600）
返回：analysis_job_id / plan_job_id（调用返回时分析与规划均已到终态）
```

- 默认 `auto_export=false`：`export_submitted=false`，本端点不出片；按 `batch_id` 用 `list_plans` 取方案后再 `export_submit`
- `auto_export=true`：规划终态后由网关调用批次导出器，≤ `max_exports` 条；响应含 `summary`（submitted/deduped/rejected/failed_transient/failed_fatal 等）、`exports`、`failures`、`stop_reason`
- 规划 job 失败但已有方案落库时按部分成功导出，并带 `plan_warning`；零方案且错误不可恢复时才整体失败
- 分析阶段幂等：已分析过的集自动跳过，不重转写
- 模式选择：未配文案 LLM 时只能用 `["raw_clip"]`（纯原片剪辑）——它是唯一免文案模式
- 配了文案 LLM：可选全部八种模式（另有内置模板卡：单冲突高密版 / 跨集高光混剪 / 金句大字 / 观点角度 / 盘点角度），K=3 起步（候选互异 + 评分排序）
- 独立 CLI（`tools/agent_server.py`）没有生产运行时：`produce_chain` / `list_plans` / `export_submit` / `job_status` / `export_status` 如实回 501，不静默假绿

## 任务状态查询

| 端点（MCP 工具） | 入参 | 用途 |
|---|---|---|
| `/tools/job_status`（`dramaclip_job_status`） | job_id | 单任务进度与终态（包装 jobs.get） |
| `/tools/export_status`（`dramaclip_export_status`） | export_id | 出片记录与自检（包装 export.get） |
| `/tools/list_plans`（`dramaclip_list_plans`） | project_id (+batch_id) | 产出方案列表（原样返回数组） |
| `/tools/export_submit`（`dramaclip_export_submit`） | plan_ids | 按方案提交出片，返回 exports/rejected |

任务终态：completed / failed / cancelled。失败行 error 字段是原文原因，处置见对应页面。
完整 HTTP 契约见 `skills/dramaclip-agent/references/api.md`；MCP 接入见 `dramaclip-agent`。

## 出片

规划产出方案后按 plan_id 提交导出：

```text
工具：/tools/export_submit（MCP：dramaclip_export_submit）
入参：plan_ids（数组）
返回：exports[]（export_id + job_id）与 rejected[]——出片完成后作品进「作品库」
```

提交前服务端会做音色能力预检：模型固定音色不支持克隆，参考音色需可克隆模型；
预检不过会拒绝受理。不要靠换音色绕过，必须显式选择并告知用户。

## 出片后自检（必做，不许跳）

出片完成不等于能交。每条片子**先读成绩单，再判能不能交**——判据在服务端，本 skill 不重写阈值：

```text
工具：export.get（或 export.list）
入参：export_id
看：selfcheck 里的五项硬判 duration / narration / silence / freeze / loudness，
    外加安全区劝告 safe_zone（推断遮罩，只提示、不影响交付结论）
判：五项硬判都 pass=true 且无 pass=null → 可交；任一项 pass=false → 不能交；
    有 pass=null → 未测，先补测再判；safe_zone 只进「劝告」，不参与判定
```

要看完整判据（含「未测不算通过」与实测 vs 阈值原文），跑脚本：

```text
python scripts/verify_export.py --db <data.db> --export-id <id>
python scripts/verify_export.py --receipt <成绩单.json>   # 无库时直接喂整条记录或 selfcheck 本体
退出码：0=五项硬判全绿无未测（安全区劝告不影响） / 1=有越界或从未自检 / 2=无越界但有未测（判不了）
```

- 有 `selfcheck.contact_sheet` 时打开它（16 格拼图）：画面整体错没错，一眼能看出来，别拖时间轴逐段找
- 退出码非 0 时，把「没过：X——实测 vs 阈值」原文贴给用户，不要改成「大致可以」

## 不可违反

- 不覆盖源素材；中间件只落 `data/` 下派生目录
- 不在本 skill 里重写阈值（dB / 秒 / LU 一律读回执，改阈值只改服务端）
- 不静默换引擎或音色：换就是一次显式选择，并在回报里写明换了什么
- 自检修不过不得宣称成功；同一片重跑最多 3 次，仍不过交人处置

## 失败处置

- 失败原因看 job.error 原文，不要凭错误类型猜
- 下载类失败（「连接被拒」）：代理/VPN 方向排查后重试，断点会续
- 规划批失败：按当前选择整批重跑（桌面端与网关同链路）
- 反复失败带同一 reason：停手检查环境，不要盲目重投
