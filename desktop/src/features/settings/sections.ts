/** 系统偏好设置项（引擎类配置在「引擎」；键权威源：service config.DEFAULTS）。
 *
 * 分区口径：出片与声音 / 文案与解说 / 素材分析 / 字幕 / Agent 网关 / 下载加速 /
 * 性能与硬件。存储、常用目录、导出位置与备份是客户端能力，不在本 spec，由
 * SettingsPage 组合独立卡片。
 *
 * 键与消费端同源：界面只摆服务端登记且有真实消费方的键。subtitle.smart_match
 * 至今无消费端，不做假控件——键留在服务端等裁决。
 */

export type SettingsMap = Record<string, string>;

export interface Option {
  readonly label: string;
  readonly value: string;
}

export type FieldType =
  | 'text'
  | 'password'
  | 'number'
  | 'select'
  | 'modeMultiSelect'
  | 'switch'
  | 'info'
  | 'sizePair';

export interface PairSpec {
  /** 配对的第二个数字键（主字段是第一个，如宽/高上限）。 */
  readonly key: string;
  readonly min?: number;
  readonly max?: number;
  readonly ariaLabel: string;
}

export interface FieldSpec {
  /** 设置键；'info' 型是纯知情行没有键（不进键同源验收）。 */
  readonly key?: string;
  readonly label: string;
  readonly type: FieldType;
  readonly help?: string;
  readonly placeholder?: string;
  readonly min?: number;
  readonly max?: number;
  /** number 步长（阈值类小数用 0.01）；缺省走 InputNumber 默认。 */
  readonly step?: number;
  /** number 允许清空并写回空串（空=跟随档位默认）；缺省清空不写回，避免把有下界的 K 清空。 */
  readonly allowEmpty?: boolean;
  /** select 选项；voice 等联动字段按当前草稿值返回。 */
  readonly options?: (values: SettingsMap) => readonly Option[];
  /** 取数故障行：原因常驻可见文本 + 就地重试，不静默吞成空目录（规格 H3 §3.2.2）。 */
  readonly problem?: { readonly text: string; readonly onRetry: () => void };
  /** 收进「高级」折叠组（同分区低频/有代价的项）；折叠标题取 SectionSpec.advancedTitle。 */
  readonly advanced?: boolean;
  /** 仅当指定开关键为开时显示（如 AIGC 编码随隐式标识展开）；传数组时需全部为开。 */
  readonly revealIfOn?: string | readonly string[];
  /** sizePair：与主数字框并排的第二个数字键。 */
  readonly pair?: PairSpec;
}

export interface SectionSpec {
  readonly id: string;
  readonly title: string;
  /** 标题下的一句话说明（设计稿 panel-sub）。 */
  readonly subtitle?: string;
  /** 高级折叠组标题；存在 advanced 字段时使用。 */
  readonly advancedTitle?: string;
  readonly fields: readonly FieldSpec[];
}

/** 目录类选项的注入源（SettingsPage 异步取回后传入，spec 本身保持纯数据）。 */
export type CatalogName = 'styles' | 'presets';

export interface DynamicOptions {
  /** narration.list_styles 的风格目录（不含「自动匹配」，由 spec 自己置顶）。 */
  readonly styles: readonly Option[];
  /** subtitle.list_presets 的预设目录；取不到时为空数组，控件不编选项。 */
  readonly presets: readonly Option[];
  /** 目录取不到的原话（空串＝取到了）。裸 id 不能冒充名字，故障要说在可见文本里并可重试（规格 H3 §3.2.2）。 */
  readonly problems: Readonly<Record<CatalogName, string>>;
  readonly retry: (catalog: CatalogName) => void;
}

const ANALYSIS_SECTION: SectionSpec = {
  id: 'analysis',
  title: '素材分析',
  subtitle: '导入后的自动分析门槛与画面文字识别',
  advancedTitle: '高级：OCR 处理上限',
  fields: [
    {
      key: 'analysis.full_threshold',
      label: '自动全量分析集数上限',
      type: 'number',
      min: 1,
      max: 80,
      help: '导入扫集后：集数 ≤ 此值则自动全量分析；超过则只按集序连续自动精转前 N 集（N = 此值），其余集保持待分析，可在分析页手动发起。改完对下一次导入生效。',
    },
    {
      key: 'analysis.ocr_enabled',
      label: '硬字幕 OCR 识别',
      type: 'switch',
      help: '识别画面内嵌硬字幕并融入台词时间轴；关闭后仅使用语音转写。默认开启。',
    },
    {
      key: 'analysis.auto_naming',
      label: '分析后自动命名角色',
      type: 'switch',
      help: '每批分析完成后自动扫描自报与呼语证据：高置信、无同集同名冲突且不覆盖已有名字的标签直接采用并沉淀人物表；中低置信、AI 推断和歧义项仍保留为待确认。关闭后只在概览页手动解析与采纳。默认开启。',
    },
    {
      key: 'analysis.auto_character_ai',
      label: '自动进行 AI 全篇角色解析',
      type: 'switch',
      help: '已配置大模型时，每个分析批次收尾最多自动调用一次云端全篇角色消解；未配置、调用失败或关闭时回退到本地命名规则，不影响分析完成。关闭后 AI 解析仅由概览页按钮手动触发。默认开启。',
    },
    {
      key: 'vision.quality',
      label: '画面理解档位',
      type: 'select',
      help: '逐集抽帧给视觉模型打画面分（封面最优帧、开场画面分的数据来源）。完整=16 帧/640px，最准，单集约 8 分钟；快速采样=8 帧/448px，约 3 分钟，选帧精度略降（实验档，以真机对拍为准）；关闭=跳过画面理解，约 2 分钟，封面与开场画面分不可用。改档后下一轮分析自动按新档位补跑画面理解，转写不重跑。',
      options: () => [
        { label: '完整：16 帧 / 640px（默认）', value: 'full' },
        { label: '快速采样：8 帧 / 448px（实验）', value: 'fast' },
        { label: '关闭（最快，无画面分）', value: 'off' },
      ],
    },
    {
      key: 'analysis.ocr_device',
      label: 'OCR 加速设备',
      type: 'select',
      help: '自动（默认）优先用 DirectML 调用显卡（NVIDIA / AMD / Intel 与核显统一后端）；驱动不支持、初始化或识别异常时自动回退 CPU，不影响转写。兼容优先或显卡异常时可强制 CPU。',
      options: () => [
        { label: '自动：显卡优先，失败回退 CPU（推荐）', value: 'auto' },
        { label: '仅 CPU（兼容性最好）', value: 'cpu' },
      ],
    },
    {
      key: 'analysis.ocr_max_frames',
      label: '单集最大识别帧数',
      type: 'number',
      min: 1,
      advanced: true,
      help: '超长集抽帧上限，超出按间隔采样；默认 7200 帧。',
    },
    {
      key: 'analysis.ocr_max_chars',
      label: '单集最大识别字符',
      type: 'number',
      min: 1,
      advanced: true,
      help: 'OCR 文本入库字符上限，防止异常画面刷爆库；默认 200000 字符。',
    },
  ],
};

/** 目录取不到时的故障行规格；取到了（空串）就没有这一行——空目录不能伪装成「库里没东西」。 */
function problemOf(
  catalog: CatalogName,
  label: string,
  dynamic: DynamicOptions,
): { text: string; onRetry: () => void } | undefined {
  const problem = dynamic.problems[catalog];
  return problem === ''
    ? undefined
    : {
        text: `${label}取不到：${problem}`,
        onRetry: () => {
          dynamic.retry(catalog);
        },
      };
}

/** 有效增量自检档位：只建议 / 严格 / 关闭；对应 narration.increment_level。 */
function incrementField(): FieldSpec {
  return {
    key: 'narration.increment_level',
    label: '有效增量自检',
    type: 'select',
    help: '文案生成后逐句判断有没有原剧之外的分析/观点/背景/对比/现实延伸。仅建议（默认）只落报告和改法、不拦出片；严格档未达门槛会进入质量未达标；关闭档不调用判官、不增加耗时。',
    options: () => [
      { label: '仅建议（默认，只提示不拦片）', value: 'advisory' },
      { label: '严格（未达门槛进质量门）', value: 'strict' },
      { label: '关闭（不调用判官）', value: 'off' },
    ],
  };
}

/** 同一角度的多稿竞争：每个角度写 N 稿、全批走完质检取最优；对应 narration.drafts_per_variant。 */
function draftRaceField(): FieldSpec {
  return {
    key: 'narration.drafts_per_variant',
    label: '每个角度写几稿择优',
    type: 'number',
    min: 1,
    max: 3,
    step: 1,
    help: '同一方案角度连续写 N 稿，每稿都过质检与复述检查，按可渲染状态→硬缺陷数→缺陷总数取最优一稿，其余只留记录。默认 2（两稿择优）；设 1 退回单稿。写稿阶段模型调用和 token 约按 N 倍增加，走你配置的文案 LLM。',
  };
}

function productionSection(dynamic: DynamicOptions): SectionSpec {
  return {
    id: 'production',
    title: '文案与解说',
    subtitle: '出片方案数量、风格声口与文案质检默认值；出片时可在剧内覆盖',
    fields: [
      {
        type: 'info',
        label: '文案引擎',
        help: '八种出片模式里，七种需要先在「引擎」配置文案 LLM；只有「纯原片剪辑」免 LLM 可用。未配置时其余模式会明确提示，不会静默失败。',
      },
      {
        type: 'info',
        label: '配音引擎',
        help: 'Edge 免安装但需联网（解说文本会发送至微软）；本地配音在本机运行，预置音色或克隆模型在引擎页按需安装。',
      },
      {
        key: 'narration.variants_per_mode',
        label: '每个模式出几条方案 (K)',
        type: 'number',
        min: 1,
        max: 8,
        help: '出片中心「每个模式 N 条」的初值；不显式传 K 时服务端也按这个数出方案。',
      },
      draftRaceField(),
      {
        key: 'narration.style_id',
        label: '解说风格默认',
        type: 'select',
        help: '与出片中心的风格选择器同键同源；改动对下一次规划生效。',
        options: () => [{ label: '自动匹配（推荐）', value: 'auto' }, ...dynamic.styles],
        problem: problemOf('styles', '风格目录', dynamic),
      },
      {
        key: 'narration.style_seed',
        label: '风格种子（声口差异化）',
        type: 'select',
        help: '每次规划随机抽一种叙事声口（克制白描/热评/悬念倒叙等），同一部剧两次生成的解说天然不同，降低平台「与已发表视频高度相似」判定。不影响风格档与出片质量约束。',
        options: () => [
          { label: '开（每次随机，推荐）', value: '' },
          { label: '关', value: 'off' },
        ],
      },
      {
        key: 'narration.angle_shift',
        label: '选题避开热门桥段',
        type: 'select',
        help: '开启后选题往次级冲突/支线人物/前期铺垫偏移，减少与同行解说选段撞车；经典桥段本身更抓人，与吸引力有取舍，默认关。',
        options: () => [
          { label: '关（默认，经典桥段优先）', value: '' },
          { label: '开（偏移避开热门桥段）', value: '1' },
        ],
      },
      {
        key: 'narration.evidence_mode',
        label: '选题证据校验',
        type: 'select',
        help: '选题要求模型摘录的起支撑作用的台词能对回转写。宽松（默认）容忍 ASR 同音错字、虚词差异和合理演绎，单句对不上只移出证据并提示，不再判死整条角度；严格逐句核对，对不上就重掷、多次失败后判错；仅警告不阻断，卡片标「证据待核」。人物表各档都要有出处，关系/道具信息在宽松与仅警告档缺项只提示。规划底栏还能按本次任务临时覆盖档位。',
        options: () => [
          { label: '宽松（默认，合理演绎放行，单句对不上只提示）', value: 'loose' },
          { label: '严格（逐句核对，对不上重掷/判错）', value: 'strict' },
          { label: '仅警告（不阻断，卡片提示证据待核）', value: 'warn' },
        ],
      },
      {
        key: 'narration.evidence_match_threshold',
        label: '证据相似度阈值',
        type: 'number',
        step: 0.01,
        min: 0.5,
        max: 0.95,
        allowEmpty: true,
        advanced: true,
        placeholder: '留空跟随档位（宽松 0.72 / 严格 0.88）',
        help: '引文与转写句的字面相似度放行线（0.50~0.95）。越高越严格；留空时宽松档用 0.72、严格档用 0.88。仅影响字面匹配，不做语义裁判。',
      },
      {
        key: 'narration.evidence_min_quotes',
        label: '每条最少证据句数',
        type: 'number',
        step: 1,
        min: 1,
        max: 4,
        allowEmpty: true,
        advanced: true,
        placeholder: '留空跟随档位（宽松 1 句 / 严格 2 句）',
        help: '每条角度至少要摘几句可接地的台词（1~4）；留空时宽松档为 1 句、严格档为 2 句。宽松与仅警告档不足句数只产生提示，不会判失败。',
      },
      // 自动预合成配音（业主裁决 2026-12-10）：默认关——方案还没经你确认就跑配音
      // 不合适（预热的是本批全部方案，多半只挑一条，改稿还白烧）。开关只挡「自动
      // 预热」，出片照常真合成。
      {
        key: 'narration.presynth_auto',
        label: '规划后自动预合成配音',
        type: 'switch',
        help: '开启后规划收官就在后台把本批方案的配音缓存热好，点出片时不用等合成（预热逐段让位给正在跑的导出，不抢资源）。默认关闭：方案还没确认就跑配音会白占显卡、改了稿还得重来。关闭时点「出片」照常合成配音，功能不受影响。',
      },
      {
        key: 'narration.retell_check',
        label: '成稿复述检测',
        type: 'switch',
        help: '文案生成后检测与原台词 / 参考稿的复述重合度，超标自动进入改写。默认开启。',
      },
      {
        key: 'narration.rewrite_loop',
        label: '不达标自动改写循环',
        type: 'switch',
        help: '复述 / 结构检查未过时按反馈自动改写；默认开启。关闭后问题方案直接进入待审查，由你处理。',
      },
      incrementField(),
      {
        key: 'narration.script_audit',
        label: '文案合规审计',
        type: 'switch',
        help: '生成链路末尾跑一遍违禁与平台风险审计并写入方案报告。默认开启。',
      },
    ],
  };
}

/** 字幕分区：只放真有消费端的键（export 渲染时取 default_preset 烧录内封字幕）。 */
function subtitleSection(dynamic: DynamicOptions): SectionSpec {
  return {
    id: 'subtitle',
    title: '字幕',
    subtitle: '内封字幕预设与烧录行为',
    fields: [
      {
        key: 'subtitle.default_preset',
        label: '内封字幕默认预设',
        type: 'select',
        help: '出片时烧录内封字幕所用的预设（取不到目录时此处会另起一行说明）。',
        options: () => dynamic.presets,
        problem: problemOf('presets', '预设目录', dynamic),
      },
      {
        key: 'subtitle.burn',
        label: '烧录生成字幕',
        type: 'switch',
        help: '关闭后成片不烧录我们生成的旁白/台词字幕；原声段保留的原片台词字幕不受影响，照常烧。默认开启。',
      },
    ],
  };
}

const EXPORT_SECTION: SectionSpec = {
  id: 'export',
  title: '出片与声音',
  subtitle: '响度、编码、画面标识、混音、通知与渲染恢复',
  advancedTitle: '高级：渲染恢复与配音校验',
  fields: [
    {
      key: 'export.loudness_target_lufs',
      label: '成片响度目标 (LUFS)',
      type: 'number',
      min: -24,
      max: -6,
      help: '整片两遍归一的落点；移动端短剧建议 -16 ~ -12。数值越大越响，过大只会让平台压得更狠。',
    },
    {
      key: 'export.loudness_true_peak_dbtp',
      label: '真峰值上限 (dBTP)',
      type: 'number',
      min: -6,
      max: 0,
      help: '防爆音的天花板，一般不用改。',
    },
    {
      key: 'export.encoder',
      label: '视频编码',
      type: 'select',
      help: '自动=按平台真试编选择硬编（NVENC / AMF / QSV / VideoToolbox），全不可用才 libx264；固定编码器不探测，失败会按段级回退并在回执中写明。',
      options: () => [
        { label: '自动（推荐）', value: 'auto' },
        { label: 'NVIDIA GPU（NVENC）', value: 'h264_nvenc' },
        { label: 'AMD GPU（AMF）', value: 'h264_amf' },
        { label: 'Intel 核显（QSV）', value: 'h264_qsv' },
        { label: '纯 CPU（libx264）', value: 'libx264' },
      ],
    },
    {
      key: 'export.x264_preset',
      label: '软编速度档',
      type: 'select',
      help: '仅纯 CPU（libx264）路径生效，硬编不吃此键。medium=画质优先（默认，同 CRF 观感最好，编码时间约为 veryfast 的两倍）；fast 约快三成；veryfast 最快、观感需对比样片确认。CRF 随档 20/19/18 补偿。改档后下一段渲染生效，已渲段按新档重渲一次。',
      options: () => [
        { label: 'medium：画质优先（默认）', value: 'medium' },
        { label: 'fast：约快三成', value: 'fast' },
        { label: 'veryfast：最快', value: 'veryfast' },
      ],
    },
    // 画布跟随源画幅（ADR-010）：这两个键只是**上限**，不是成片尺寸——横屏源出 16:9、
    // 竖屏源出 9:16，不足处补黑。宽高并排一行（设计稿），label 不承诺固定尺寸。
    {
      key: 'export.width',
      label: '画布宽 / 高上限 (px)',
      type: 'sizePair',
      min: 480,
      max: 2160,
      help: '成片画幅跟随源视频（横屏 16:9、竖屏 9:16），不足处补黑；这里只定大小上限，不是固定成片尺寸。',
      pair: { key: 'export.height', min: 480, max: 2160, ariaLabel: '画布高上限 (px)' },
    },
    // AI 生成标注（业主裁决 2026-10-15）：用户开关、默认关闭。
    {
      key: 'export.ai_label',
      label: 'AI 生成标注',
      type: 'switch',
      help: '开启后成片右上角烧制「AI 生成」字样；部分平台对 AI 合成内容有标注要求。默认关闭，由你按发布平台自行决定。',
    },
    // AIGC 隐式标识（业主裁决 2026-11-09）：默认关；编码行随开关展开。
    {
      key: 'export.aigc_metadata',
      label: 'AIGC 隐式标识',
      type: 'switch',
      help: '开启后在成片文件元数据写入 AI 生成合成标识（擦源元数据、留标识信息）；需填写下方服务提供者编码。默认关闭。',
    },
    {
      key: 'export.aigc_producer_code',
      label: 'AIGC 服务提供者编码',
      type: 'text',
      placeholder: '22 位提供者编码',
      revealIfOn: 'export.aigc_metadata',
      help: '在全国人工智能生成合成内容标识服务平台注册获取；开启隐式标识时必填，为空会在提交导出时明确拦截。',
    },
    // 剧名常驻层（业主裁决 2026-11-09）。
    {
      key: 'export.drama_name_layer',
      label: '剧名常驻层',
      type: 'switch',
      help: '开启后成片全程左上角烧制剧名（项目名），与右上角 AI 标注避让；出品方要求推广切片全程带剧名时开启。默认关闭。',
    },
    // 逐片段微扰动（业主裁决 2026-11-18）：默认关，产品立场不替用户做规避动作。
    {
      key: 'export.dedup_jitter',
      label: '逐片段微扰动',
      type: 'switch',
      help: '开启后每片段带微量变速/缩放/亮度对比扰动（同素材多人出片时降低画面重复感）；这类全域扰动可能被平台识别为刻意规避，反而增加限流风险。默认关闭，开启与否如实记进出片成绩单。',
    },
    // BGM 总开关（默认开）：关掉后整片不铺床；与 bgm_mode 是两层（总开关 + 铺法）。
    {
      key: 'export.bgm',
      label: '混入 BGM',
      type: 'switch',
      help: '关闭后整片不铺背景音乐，只保留人声与原片原声。默认开启；曲库为空时本来就不会铺乐，开关不改变无曲用户的出片。',
    },
    // BGM 床形态（0.2.8 E1）。
    {
      key: 'audio.bgm_mode',
      label: 'BGM 铺法',
      type: 'select',
      help: '按情绪分段=剧情情绪反转时换曲（同一情绪至少 8 秒、整片最多 3 种情绪，避免听成串烧）；整片一床=从开头到结尾同一首，用于对照试听或回退。',
      options: () => [
        { label: '按情绪分段（推荐）', value: 'cue' },
        { label: '整片一床', value: 'single' },
      ],
    },
    // 转场音效（0.2.8 E2）：默认关、只有开关没有音量。
    {
      key: 'audio.sfx.enabled',
      label: '转场音效',
      type: 'switch',
      help: '在三个位置各响一声：开场第一段、金句收尾（最后一段开头）、情绪换曲点。素材随包自带，响度比 BGM 床高 2dB、不压人声；默认关闭，打开后也只在这三个位置出现。',
    },
    // 旁白人声统一链（0.2.8 E3）：只挂配音/旁白那一路。
    {
      key: 'audio.voice_chain',
      label: '旁白人声统一处理',
      type: 'switch',
      help: '开启后旁白统一去掉 70Hz 以下低频、轻减 250Hz 混浊、再做一次轻压缩，让不同音色的旁白听起来像同一条生产线出来的；只影响配音/旁白，原片原声不受影响。默认开启，关掉会让已剪好的段重渲一次。',
    },
    // 导出终态桌面通知（渲染层消费；仅窗口在后台时由通知模块决定是否弹）。
    {
      key: 'desktop.notify_export_done',
      label: '导出完成系统通知',
      type: 'switch',
      help: '窗口不在前台时，成片渲染完成或导出失败发一条系统通知，方便长任务切窗后召回；手动取消的任务不通知。默认开启。',
    },
    // 无人值守链召回通知：与逐条导出通知分开，避免关掉成片提示后漏掉硬阻断。
    {
      key: 'desktop.notify_autopilot',
      label: '自动出片待处理通知',
      type: 'switch',
      help: '窗口不在前台时，自动出片因缺音色或引擎、预算触顶、连续失败或致命错误停下等你处理，或整剧出片完成，发一条系统通知；点击通知回到该剧对应位置。手动暂停或终止不通知。默认开启。',
    },
    // 高级：自动续渲与回环校验（低频/有代价）。
    {
      key: 'export.auto_resume',
      label: '服务启动时自动续渲',
      type: 'switch',
      advanced: true,
      help: '上次服务中断时正在跑的导出，在服务重启后自动重新入队继续；只恢复启动清扫判定为「中断」的任务，你手动失败或取消的导出不会自动复活。默认开启。',
    },
    {
      key: 'export.tts_verify',
      label: '配音回环校验',
      type: 'switch',
      advanced: true,
      help: '合成旁白后过一遍本地 ASR 与文案比对，用于排查吞字/错读并写进自检；会显著增加出片耗时，云端 ASR 时自动跳过。默认关闭。',
    },
  ],
};

/** 无人值守自动链总闸与成本帽；键由 flows/autopilot 解析、扫集后 enroll 消费。 */
const AUTOPILOT_SECTION: SectionSpec = {
  id: 'autopilot',
  title: '无人值守出片',
  subtitle: '导入新剧后自动分析、规划并连续提交配音渲染，只在硬阻断与费用上限处停下叫人',
  fields: [
    {
      key: 'autopilot.enabled_global',
      label: '导入新剧后自动出片',
      type: 'switch',
      help: '默认开启。保存为开启后，每次导入扫集完成都会自动建立一条生产链，按下面预算连续完成分析、规划、配音与渲染，无需逐集确认；达到预算或单剧上限、音色或引擎不可用、鉴权或磁盘错误、连续失败熔断时会自动暂停，并在剧内顶部状态条叫你处理。关闭只影响之后新导入的自动登记，已建立的链仍可在剧内继续、暂停或终止；已有项目不会补跑，可进入该剧手动开启。',
    },
    {
      key: 'autopilot.batch_exports',
      label: '每批自动提交条数',
      type: 'number',
      min: 1,
      max: 20,
      revealIfOn: 'autopilot.enabled_global',
      help: '一轮最多连续提交多少条方案的配音与渲染；服务端硬顶为 20。',
    },
    {
      key: 'autopilot.max_exports_per_project',
      label: '单剧累计出片上限',
      type: 'number',
      min: 1,
      max: 500,
      revealIfOn: 'autopilot.enabled_global',
      help: '同一部剧跨批次累计自动提交的总帽（失败重试也计入，手动取消的不计）；达到上限且没有在途渲染时停下叫人，避免无限产生配音与渲染开销。',
    },
    {
      key: 'autopilot.max_auto_replans',
      label: '质量不达标自动换角度重生成',
      type: 'number',
      min: 0,
      max: 3,
      revealIfOn: 'autopilot.enabled_global',
      help: '整批方案都被质量门拦下且没有在途渲染时，自动避开旧角度重新规划的最大轮数；0 表示不自动重生成并直接转人工。音色、鉴权、预算和磁盘等问题不会靠重写文案重试。',
    },
    {
      key: 'autopilot.global_pause',
      label: '暂停所有自动推进',
      type: 'switch',
      help: '紧急总闸，默认关闭。开启后后台不再发起新的分析续段、规划、配音导出或渲染推进；已经在配音、渲染中的任务会跑完，链停在当前阶段，关闭后从断点自动续上。它不会替你处理缺音色、预算触顶等待办，也不改变单条链的暂停或待处理状态；手动操作不受影响。',
    },
    {
      key: 'autopilot.default_plan_enabled',
      label: '新导入剧沿用统一规划规模',
      type: 'switch',
      revealIfOn: 'autopilot.enabled_global',
      help: '默认开启。关闭时，每部新剧第一次开启时都在授权弹窗里选择解说模式与每模式条数。开启时，扫集自动建立的链直接携带下方规划参数，不再停在规划前等待；关闭本开关即恢复逐剧确认，已保存的模式与条数保留但不再用于新导入。也可在某次授权弹窗勾选「作为以后导入新剧的默认规模」自动写入这里。',
    },
    {
      key: 'autopilot.default_plan_modes',
      label: '新剧默认解说模式',
      type: 'modeMultiSelect',
      revealIfOn: ['autopilot.enabled_global', 'autopilot.default_plan_enabled'],
      help: '扫集自动 enroll 时快照进链的模式集合，默认勾选剧情解说；多选与每模式条数会直接影响文案、配音与渲染产量，留空时不会自动规划，链停在规划前等待选择。',
    },
    {
      key: 'autopilot.default_plan_k',
      label: '每模式候选方案数',
      type: 'number',
      min: 1,
      max: 8,
      revealIfOn: ['autopilot.enabled_global', 'autopilot.default_plan_enabled'],
      help: '每个选中模式一次生成的候选方案数（服务端硬顶 8）；候选再多也仍受每批提交条数与单剧累计上限约束。',
    },
  ],
};

const DOWNLOAD_SECTION: SectionSpec = {
  id: 'download',
  title: '下载加速',
  subtitle: '模型与运行时下载源；引擎包体在「引擎」页管理',
  fields: [
    {
      key: 'download.hf_mirror',
      label: 'HuggingFace 镜像站',
      type: 'text',
      placeholder: 'https://hf-mirror.com',
      help: '模型下载的国内镜像；镜像站失效时可自行替换。',
    },
    {
      key: 'download.ms_base',
      label: 'ModelScope 站点',
      type: 'text',
      placeholder: 'https://modelscope.cn',
      help: '魔搭模型下载源地址。',
    },
  ],
};

/** Agent 网关：本机回环 HTTP 工具面（外部 agent 调用文案审查与标题出稿）。 */
const AGENT_GATEWAY_SECTION: SectionSpec = {
  id: 'agent-gateway',
  title: 'Agent 网关',
  subtitle: '本机回环 HTTP 工具面，供外部 agent 调用文案审查与标题出稿',
  fields: [
    {
      key: 'agent_gateway.enabled',
      label: '启用 Agent 网关',
      type: 'switch',
      help: '在本机 127.0.0.1 起 HTTP 工具面，外部 agent 可调用文案审查与标题出稿；保存后立即生效。',
    },
    {
      key: 'agent_gateway.port',
      label: '端口',
      type: 'number',
      min: 1024,
      max: 65535,
      help: '监听端口；改动保存即重启监听。',
    },
    {
      key: 'agent_gateway.token',
      label: '访问 Token',
      type: 'password',
      help: '调用方携带 Authorization: Bearer <token>；留空保存时自动生成并回填；显示为掩码，原样保存不会覆写。',
    },
  ],
};

/** 并发档位下拉：0=自动（服务端按硬件解析），显式 1~4。 */
function parallelOptions(autoLabel: string): readonly Option[] {
  return [
    { label: autoLabel, value: '0' },
    { label: '1', value: '1' },
    { label: '2', value: '2' },
    { label: '3', value: '3' },
    { label: '4', value: '4' },
  ];
}

const HARDWARE_SECTION: SectionSpec = {
  id: 'hardware',
  title: '性能与硬件',
  subtitle: '并行度与配音资源占用；GPU、运行时与模型安装在「引擎」页',
  fields: [
    {
      type: 'info',
      label: 'GPU 与运行时',
      help: 'GPU 型号、CUDA / Vulkan 后端、语音与视觉运行时状态，请在「引擎」页查看与安装。',
    },
    {
      key: 'hardware.max_parallel_jobs',
      label: '最大并行任务数',
      type: 'number',
      min: 1,
      max: 8,
      help: '分析 / 渲染等作业的全局并发上限；重启服务后完全生效。',
    },
    // 分析重作业闸（flows/analysis 信号量）：只闸 ASR/OCR 精转作业，与上面的作业线程池
    // 是两层；单剧内多集仍串行，文案必须说清不是集间并行、且重启生效。
    {
      key: 'hardware.analysis_parallel',
      label: '分析作业并发',
      type: 'select',
      help: '同时进行的语音转写 / OCR 精转作业数（不同剧或批量分析）；自动按 CPU 核数取 1–2。同一部剧内的多集仍按顺序分析（全剧热词要先汇总），这不是集间并行。修改后重启服务生效。',
      options: () => parallelOptions('自动（按 CPU，推荐）'),
    },
    {
      key: 'analysis.ocr_workers',
      label: 'OCR 帧识别并发',
      type: 'select',
      help: '单集字幕识别同时处理的帧数；自动按 CPU 核数取 1–4。用显卡（DirectML）时多个识别请求多在同一队列排队，建议 1–2；调高后若变慢或卡顿，降回自动或 1。',
      options: () => parallelOptions('自动（按 CPU，推荐）'),
    },
    {
      key: 'export.segment_parallel',
      label: '导出片段并发',
      type: 'select',
      help: '单条成片内并行编码的片段数；自动为 2。软件编码会按并发数均分每段线程，硬件编码受编码器并发上限约束，开太高可能变慢；调整不会使已缓存片段失效。',
      options: () => parallelOptions('自动（当前 2，推荐）'),
    },
    // 配音槽位（2026-12-09 事故后补的入口）：一个克隆引擎 worker 约占一整份模型内存。
    {
      key: 'hardware.tts_parallel',
      label: '本地配音并行数',
      type: 'select',
      help: '本地克隆引擎串行=一段一段配音，最省内存（默认）；自动=按可用内存与核数算，会先扣掉给系统的预留；固定 2–4 需要足够空闲内存，否则会换页甚至卡死在就绪握手。',
      options: () => [
        { label: '串行（推荐）', value: '1' },
        { label: '自动', value: '0' },
        { label: '2 个并行', value: '2' },
        { label: '3 个并行', value: '3' },
        { label: '4 个并行', value: '4' },
      ],
    },
    {
      key: 'hardware.cloud_tts_parallel',
      label: '云端配音并行数',
      type: 'select',
      help: '百炼、OpenAI 兼容等云端配音主要等待网络，默认自动取 1–4；实际并发还会受服务商限流、Retry-After 和熔断保护约束。若频繁 429 或服务商计费压力明显，可手动降为串行。',
      options: () => [
        { label: '自动（推荐）', value: '0' },
        { label: '串行', value: '1' },
        { label: '2 个并行', value: '2' },
        { label: '3 个并行', value: '3' },
        { label: '4 个并行', value: '4' },
      ],
    },
  ],
};

/** 分区按使用频率排序：出片 → 文案 → 分析 → 字幕 → 网关 → 下载 → 硬件（DSS §4.1）。
 * 注意：锚点导航把「网关与下载」合并为一个入口，但 spec 仍是两个独立分区。 */
export function buildSections(dynamic: DynamicOptions): readonly SectionSpec[] {
  return [
    EXPORT_SECTION,
    AUTOPILOT_SECTION,
    productionSection(dynamic),
    ANALYSIS_SECTION,
    subtitleSection(dynamic),
    AGENT_GATEWAY_SECTION,
    DOWNLOAD_SECTION,
    HARDWARE_SECTION,
  ];
}
