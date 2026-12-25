# GitHub 项目与 Skills 四轮增量调研（2026-12-25）

范围：接 `2026-12-16-竞品与Skills三轮增量调研.md`，只记录 12-16 → 12-25 的新发现与对账修正。方法：GitHub API 快照（star / license / pushed_at 逐个核实）+ 头部仓库 README 精读；匿名 API 限额耗尽，AutoClip / sielmi 的变更明细留待下轮补。触发：业主指路「GitHub 上还有很多不错的项目和 skill」。

## 结论先说

1. **Skill 生态长出了「目录层」**：awesome-claude-video-skills（4,250★，约 180 项视频 skill 带安全分级）、awesome-short-drama-skills（3,721★，121 个 skill + 16 个平台 + **两轮盲评实测**）。找 skill 的正确姿势变成「先查目录再进仓库」，采纳前的 license / 脚本尽调有了现成入口。
2. **本地 drama-skills 副本已过期**：GitHub 版是 12 个技能（12-25 仍在推送），本地 `.agents/skills` / `.zcode/skills` 只有 11 个，**缺 `short-drama-breakdown`（对标测量与成片反推）**——这正是 W6「短剧理解与反推（只读 MVP）」最贴身的参照件。
3. **WorkRally（workbuddy 内置技能的出处）是腾讯官方开源，MIT-0**（读 LICENSE 实条款：无署名义务）。前一轮摸底的烂梗捕手 / 祛味师傅就是它的产出，借起来没有许可顾虑。
4. **VideoAgent（HKUDS，EMNLP2026，2,271★，MIT）**把「镜头描述 + 带时间戳转写索引 → 自然语言检索 → 检索结果直接成剪辑」做成了产品路径，12-14~12-22 连续一周在更新 Light Mode，是 W6 理解层最直接的参照架构。
5. 竞品九天小版本：AutoClip v1.7.5 → **v1.8.2**（12-23）、sielmi v1.3.0 → **v1.4.0**（12-18）；变更说明待下轮。

---

## 一、目录层（找 skill 的新入口）

| 目录 | 体量（核实） | 内容 | 对我方 |
|---|---|---|---|
| [zhuyansen/awesome-claude-video-skills](https://github.com/zhuyansen/awesome-claude-video-skills) | 4,250★，pushed 12-24 | 约 180 个视频 skill 按类型收录，**每项带安全分级** | 采纳任何第三方 skill 前的 license / 安全尽调入口 |
| [UnderleveledBuilder/awesome-short-drama-skills](https://github.com/UnderleveledBuilder/awesome-short-drama-skills) | 3,721★，pushed 12-22，元数据 12-21 | 121 个短剧/漫剧 skill + 16 个开源平台，人工核对，覆盖千问/豆包/OpenClaw/WorkBuddy/Claude Code/Codex 等宿主 | 短剧 skill 主地图；也证明「装进任意 Agent 就能用」已成共识 |
| GitHub `topic:micro-drama` | 53 库 | AI 短剧生成/分发/工具 | 生成线扫描入口 |
| [op7418/Humanizer-zh](https://github.com/op7418/humanizer-zh) | 25,562★，MIT | 去 AI 味原版（Humanizer 汉化） | workbuddy「祛味师傅」同族；症状词表上一轮已拿，此条记档即可 |

## 二、直接增量（可行动）

### 1. drama-skills 本地副本过期 + `short-drama-breakdown`（W6 最直接参照）

**对账事实**：本地 `.agents/skills` 与 `.zcode/skills` 各有 11 个 `short-drama-*` 技能，**无** `short-drama-breakdown`；GitHub [zenstory-ai/drama-skills](https://github.com/zenstory-ai/drama-skills)（MIT，6,235★，pushed 12-25）是 12 个技能。12-25 快照缺的这一格正是新加的。

**`short-drama-breakdown` 能做什么**（SKILL.md 精读）：
- `measure` 用 ffmpeg/ffprobe 出**代表帧缩略图拼版**并挂接字幕转写；`profile` 对多集做**同尺统计**（含开场 3 秒口径）；
- 把成片视频**反推**为标准《剧本.md》乃至全套五份制作文档（含单镜切片与首中尾静帧）；
- 与本项目**同尺比对**找节奏差距；
- 三分写法：每一项拆解都要分开写「**实测与画面事实 / 作用分析 / 待确认盲区**」，无法从静帧与文字确认的语气、声线、配乐**记为盲区、不凭猜测补全**；
- 脱敏边界：对标剧分 `study / owned / licensed` 三档登记，`study` 用途下真实剧名、角色名、逐字台词与独有桥段**严禁进入原创项目文档**。

**与我方关系**：12-24 拉片调研用的就是「ASR + 抽帧拉片」的人工版；W6 验收标准里的「证据回链集号+时间码+原句、无证据断言率=0」与其三分写法同源——W6 spec 起草时直接参照其测量口径与脱敏边界。

**行动**：升级本地副本 `npx skills add zenstory-ai/drama-skills -y -g`（或重链 12 个目录），半小时级。

### 2. VideoAgent（HKUDS）——W6 的参照架构

- [HKUDS/VideoAgent](https://github.com/HKUDS/VideoAgent)：2,271★，MIT，EMNLP2026（arXiv 2606.23327），pushed 12-25。
- Light Mode 一周连更（12-14~12-22）：`videoagent scenes` 本地镜头边界检测；索引**镜头描述 + 带时间戳转写**；自然语言**语义检索**找时刻、找相似镜头；检索结果直接加进时间线成片；支持 OpenAI 兼容端点（Ollama / vLLM / LM Studio）与本地 `faster-whisper` 转写。
- 对 W6 的含义：理解层产出物（镜头描述+转写索引）与消费方式（NL 检索 → 带时间戳证据）是「反推」最贴近的现成架构；我们的 W6 只读 MVP 可对照它设计索引与查询两层。

### 3. WorkRally（Tencent）——许可落定

- [Tencent/workrally](https://github.com/Tencent/workrally)：237★，pushed 12-16；LICENSE 实文为 **MIT-0**（无署名义务）。
- 它是 workbuddy 内置 24 个 builtin 技能的作者（烂梗捕手 / 祛味师傅 / 竖屏漫剧全流程等，见 12-25 技能摸底记录）。前一轮「借思路」的许可顾虑解除；后续要深挖或衍生其技能，可放心读源。

### 4. 盲评实测的方法论信号

awesome-short-drama-skills 的两轮实测（10 个剧本 skill / 11 个选题 skill，各写 3 次同一题，两位 AI 评审盲比，带不装 skill 的对照组，且自陈局限「只测了一个模型」「评审结论常相反」）与我方 `copy_ab` / `review_ab` 的校准结论（独立打分可用、两两盲评有位置偏好、须换位消偏）互证。**「skill 好不好」正在变成可实测的问题**，我方的 A/B 工具链在这个方向上不算超前。其榜首剧本 skill：zenstory drama-skills、[shanyin-screenwriting-master](https://github.com/Shanyin-ai/shanyin-screenwriting-master)、[jtydhr88/screenwriting-skills](https://github.com/jtydhr88/screenwriting-skills)、[adoria111/emma-screenwriting-skills](https://github.com/adoria111/emma-screenwriting-skills)。

## 三、AI 生成线参照（只记不做，素材池给 AI 研究文档 v0.2）

| 项目 | 体量（核实） | 一句话 | 备注 |
|---|---|---|---|
| [Anil-matcha/Open-AI-Micro-Drama-Generator](https://github.com/Anil-matcha/Open-AI-Micro-Drama-Generator) | 632★，pushed 11-30 | 多智能体流水线：编剧→分镜→帧→视频，集成 Seedance/Kling/Veo/Sora | 生成线工程参照 |
| [A-cat-with-carrots/OnlyShot](https://github.com/A-cat-with-carrots/OnlyShot) | 468★，pushed 11-12 | 神仙鱼 AI 短剧流水线 Claude Skill：一句话到完整短剧（即梦/Seedance） | 与 workbuddy 竖屏漫剧技能同族 |
| [gyoridavid/short-drama-skills](https://github.com/gyoridavid/short-drama-skills) | 8★，pushed 12-09 | Claude 短剧创作 skill，保持角色与世界一致性 | 一致性小体量样本 |
| [haya-hello/AI-real-person-short-drama-workflow](https://github.com/haya-hello/AI-real-person-short-drama-workflow) | 10★ | 真人短剧工作流：镜头级分镜提示词、站位连镜模板 | 站位/连镜模板可记 |
| [calderbuild/continuum](https://github.com/calderbuild/continuum) | 4★ | 串行竖屏微短剧自主 AI 编导（Qwen3+Wan+Qwen-VL） | 早期 |
| [egguy886/write-screenplay-skill](https://github.com/egguy886/write-screenplay-skill) | 22★，pushed 12-23 | 小说转商业剧本（国内短剧/出海微短剧双模式） | 剧本侧 |
| [xuliang2024/minitv](https://github.com/xuliang2024/minitv) | 1,425★，pushed 11-28 | 竖屏微短剧分发平台：CMS+H5+App，面向出海 | **分发赛道，不跟** |
| [hojiahao/cinefoundry](https://github.com/hojiahao/cinefoundry) | 10★ | 单台 DGX Spark 智能体电影工作室 | **BUSL-1.1，不借代码** |
| [Vallykrie/short-drama-finder-skill](https://github.com/Vallykrie/short-drama-finder-skill) | 5★ | 从 TikTok/Reels 链接/截图/标题反查完整短剧 | 素材溯源思路可记 |

## 四、已知竞品九天更新（版本号核实，明细待下轮）

- AutoClip：v1.7.5（12-13）→ **v1.8.2**（12-23）
- sielmi（剧枢）：v1.3.0 → **v1.4.0**（12-18）
- 变更说明因 GitHub 匿名 API 限额耗尽未取到，下轮恢复后补读；两者版本节奏未放缓。

## 五、明确不跟

- 分发平台（minitv）、BUSL 代码（cinefoundry）、生成模型编排、代理发/找剧自动化；
- 目录层本身不做——我们不建 skill 市场；但**采纳任何第三方 skill 前先过 awesome-claude-video-skills 的安全分级**再进仓库读源。

## 六、行动建议（候选，未动代码、未装新技能）

1. 升级本地 drama-skills 副本（11→12 技能），挖 `short-drama-breakdown` 的测量口径与脱敏边界进 W6 spec（半小时级，纯本地操作）。
2. `2026-12-24-AI短剧生成与角色一致性研究.md` 升 v0.2 时补「生成线参照」一节（上表素材池）。
3. W6 架构讨论时并读两份：VideoAgent 的「索引+检索」路径、breakdown 的「三分写法+脱敏边界」。
4. 下轮补：AutoClip v1.8.2 / sielmi v1.4.0 变更明细；awesome-short-drama-skills 里与解说文案直接相关的 skill 精读。

## 来源

- [zenstory-ai/drama-skills](https://github.com/zenstory-ai/drama-skills)（README 与 SKILL.md，12-25 快照）、skills 目录清单、[MIT LICENSE](https://github.com/zenstory-ai/drama-skills/blob/main/LICENSE)
- [HKUDS/VideoAgent](https://github.com/HKUDS/VideoAgent)（README 与 News 段，12-25 快照）
- [Tencent/workrally](https://github.com/Tencent/workrally)（LICENSE 实文：MIT-0）
- [zhuyansen/awesome-claude-video-skills](https://github.com/zhuyansen/awesome-claude-video-skills)、[UnderleveledBuilder/awesome-short-drama-skills](https://github.com/UnderleveledBuilder/awesome-short-drama-skills)（README 两轮实测段）、[topic:micro-drama](https://github.com/topics/micro-drama)
- [op7418/Humanizer-zh](https://github.com/op7418/humanizer-zh)、[EditAtlas/skills](https://github.com/EditAtlas/skills)（58★ Apache-2.0）
- GitHub API 快照：autoclip v1.8.2（12-23）、sielmi v1.4.0（12-18）、各仓库 star/license/pushed_at（12-25）
