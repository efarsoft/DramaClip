/** 系统偏好设置项（引擎类配置在「引擎中心」；键权威源：service config.DEFAULTS）。
 *
 * 分区口径（09-10 §4.6 / 卷二 #9）：「生产线默认值」与「字幕」两分区补入——
 * 键与消费端同源：K 默认 = narration.variants_per_mode（出片中心 K 下拉初值 + 服务端
 * 缺省 k），风格默认 = narration.style_id（出片中心风格选择器同键），内封字幕预设 =
 * subtitle.default_preset（export 渲染消费），烧录开关 = subtitle.burn（export 渲染
 * 只门掉生成的旁白/台词 burner，原声段原片台词字幕照常烧）。subtitle.smart_match
 * 至今无消费端，不做假控件——键留在服务端等裁决，界面不摆没人听的开关。
 */

export type SettingsMap = Record<string, string>;

export interface Option {
  readonly label: string;
  readonly value: string;
}

export type FieldType = 'text' | 'password' | 'number' | 'select' | 'switch' | 'info';

export interface FieldSpec {
  /** 设置键；'info' 型是纯知情行没有键（不进键同源验收）。 */
  readonly key?: string;
  readonly label: string;
  readonly type: FieldType;
  readonly help?: string;
  readonly placeholder?: string;
  readonly min?: number;
  readonly max?: number;
  /** select 选项；voice 等联动字段按当前草稿值返回。 */
  readonly options?: (values: SettingsMap) => readonly Option[];
  /** 取数故障行：原因常驻可见文本 + 就地重试，不静默吞成空目录（规格 H3 §3.2.2）。 */
  readonly problem?: { readonly text: string; readonly onRetry: () => void };
}

export interface SectionSpec {
  readonly id: string;
  readonly title: string;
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
  title: '智能分析',
  fields: [
    {
      key: 'analysis.prescreen_threshold',
      label: '预筛高分线（仅标注）',
      type: 'number',
      min: 0,
      max: 100,
      help: '预筛综合分 ≥ 此值的集在列表里标「高分」。它不决定放行：进精转的集按集序连续取前「自动全量分析集数上限」集，避免跳集断剧情。',
    },
    {
      key: 'analysis.full_threshold',
      label: '自动全量分析集数上限',
      type: 'number',
      min: 1,
      max: 80,
      help: '导入扫集后：集数 ≤ 此值则自动全量分析；超过则先预筛，再按集序连续取前 N 集精转（N = 此值）。改完对下一次导入生效。',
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

function productionSection(dynamic: DynamicOptions): SectionSpec {
  return {
    id: 'production',
    title: '生产线默认值',
    fields: [
    {
      type: 'info',
      label: '模式与文案引擎',
      help: '九种出片模式里，八种需要先配置文案 LLM；只有「纯原片剪辑」免 LLM 可用。未配置时其余模式会明确提示，不会静默失败',
    },
    {
      type: 'info',
      label: '配音引擎联网与下载',
      help: 'Edge 免安装但需联网（解说文本会发送至微软）；本地引擎（Kokoro / IndexTTS / CosyVoice）需下载模型与运行环境（引擎中心按需安装）。导出阶段的视频切分与渲染在本机完成',
    },
      {
        key: 'narration.variants_per_mode',
        label: '每个模式出几条方案 (K)',
        type: 'number',
        min: 1,
        max: 8,
        help: '出片中心「每个模式 N 条」的初值；不显式传 K 时服务端也按这个数出方案',
      },
      {
        key: 'narration.style_id',
        label: '解说风格默认',
        type: 'select',
        help: '与出片中心的风格选择器同键同源；改动对下一次规划生效',
        options: () => [{ label: '自动匹配（推荐）', value: 'auto' }, ...dynamic.styles],
        problem: problemOf('styles', '风格目录', dynamic),
      },
      {
        key: 'narration.style_seed',
        label: '风格种子（声口差异化）',
        type: 'select',
        help: '每次规划随机抽一种叙事声口（克制白描/热评/悬念倒叙等），同一部剧两次生成的解说天然不同，降低平台「与已发表视频高度相似」判定。不影响风格档与出片质量约束',
        options: () => [
          { label: '开（每次随机，推荐）', value: '' },
          { label: '关', value: 'off' },
        ],
      },
      {
        key: 'narration.angle_shift',
        label: '选题避开热门桥段',
        type: 'select',
        help: '开启后选题往次级冲突/支线人物/前期铺垫偏移，减少与同行解说选段撞车；经典桥段本身更抓人，与吸引力有取舍，默认关',
        options: () => [
          { label: '关（默认，经典桥段优先）', value: '' },
          { label: '开（偏移避开热门桥段）', value: '1' },
        ],
      },
      // 自动预合成配音（业主裁决 2026-12-10）：默认关——方案还没经你确认就跑配音
      // 不合适（预热的是本批全部方案，多半只挑一条，改稿还白烧）。开关只挡「自动
      // 预热」，出片照常真合成。
      {
        key: 'narration.presynth_auto',
        label: '规划后自动预合成配音',
        type: 'switch',
        help: '开启后规划收官就在后台把本批方案的配音缓存热好，点出片时不用等合成（预热逐段让位给正在跑的导出，不抢资源）。默认关闭：方案还没确认就跑配音会白占显卡、改了稿还得重来。关闭时点「出片」照常合成配音，功能不受影响',
      },
    ],
  };
}

/** 字幕分区：只放真有消费端的键（export 渲染时取 default_preset 烧录内封字幕）。 */
function subtitleSection(dynamic: DynamicOptions): SectionSpec {
  return {
    id: 'subtitle',
    title: '字幕',
    fields: [
      {
        key: 'subtitle.default_preset',
        label: '内封字幕默认预设',
        type: 'select',
        help: '出片时烧录内封字幕所用的预设（取不到目录时此处会另起一行说明）',
        options: () => dynamic.presets,
        problem: problemOf('presets', '预设目录', dynamic),
      },
      {
        key: 'subtitle.burn',
        label: '烧录生成字幕',
        type: 'switch',
        help: '关闭后成片不烧录我们生成的旁白/台词字幕；原声段保留的原片台词字幕不受影响，照常烧。默认开启',
      },
    ],
  };
}

const EXPORT_SECTION: SectionSpec = {
  id: 'export',
  title: '出片',
  fields: [
    {
      key: 'export.loudness_target_lufs',
      label: '成片响度目标 (LUFS)',
      type: 'number',
      min: -24,
      max: -6,
      help: '整片两遍归一的落点；移动端短剧建议 -16 ~ -12。数值越大越响，过大只会让平台压得更狠',
    },
    {
      key: 'export.loudness_true_peak_dbtp',
      label: '真峰值上限 (dBTP)',
      type: 'number',
      min: -6,
      max: 0,
      help: '防爆音的天花板，一般不用改',
    },
    {
      key: 'export.encoder',
      label: '视频编码',
      type: 'select',
      help: '自动=按平台真试编选择硬编（NVENC / AMF / QSV / VideoToolbox），全不可用才 libx264；固定编码器不探测，失败会按段级回退并在回执中写明',
      options: () => [
        { label: '自动（推荐）', value: 'auto' },
        { label: 'NVIDIA GPU（NVENC）', value: 'h264_nvenc' },
        { label: 'AMD GPU（AMF）', value: 'h264_amf' },
        { label: 'Intel 核显（QSV）', value: 'h264_qsv' },
        { label: '纯 CPU（libx264）', value: 'libx264' },
      ],
    },
    // 画布跟随源画幅（ADR-010）：这两个键只是**上限**，不是成片尺寸——横屏源出 16:9、
    // 竖屏源出 9:16，不足处补黑。label 若写成「输出宽度」就是在承诺一个已经不存在的固定尺寸。
    {
      key: 'export.width',
      label: '画布宽上限 (px)',
      type: 'number',
      min: 480,
      max: 2160,
      help: '成片画幅跟随源视频（横屏源出 16:9、竖屏源出 9:16），这里只定大小上限',
    },
    { key: 'export.height', label: '画布高上限 (px)', type: 'number', min: 480, max: 2160 },
    // AI 生成标注（业主裁决 2026-10-15）：用户开关、默认关闭——平台标注要求因平台
    // 而异，是否标注由使用者按发布平台自行决定。开启后成片右上角烧「AI 生成」。
    {
      key: 'export.ai_label',
      label: 'AI 生成标注',
      type: 'switch',
      help: '开启后成片右上角烧制「AI 生成」字样；部分平台对 AI 合成内容有标注要求。默认关闭，由你按发布平台自行决定',
    },
    // AIGC 隐式标识（业主裁决 2026-11-09）：默认关、用户可开——与显式烧录独立，
    // 写法定元数据（生成合成属性/提供者编码/内容编号）进成片文件。
    {
      key: 'export.aigc_metadata',
      label: 'AIGC 隐式标识',
      type: 'switch',
      help: '开启后在成片文件元数据写入 AI 生成合成标识（擦源元数据、留标识信息）；需填写下方服务提供者编码。默认关闭，由你按发布平台自行决定',
    },
    {
      key: 'export.aigc_producer_code',
      label: 'AIGC 服务提供者编码',
      type: 'text',
      placeholder: '22 位提供者编码',
      help: '在全国人工智能生成合成内容标识服务平台注册获取；开启隐式标识时必填',
    },
    // 剧名常驻层（业主裁决 2026-11-09）：默认关、用户可开；出品方要求推广切片全程带剧名。
    {
      key: 'export.drama_name_layer',
      label: '剧名常驻层',
      type: 'switch',
      help: '开启后成片全程左上角烧制剧名（项目名），与右上角 AI 标注避让；出品方要求推广切片全程带剧名。默认关闭',
    },
    // 逐片段微扰动（业主裁决 2026-11-18）：默认关、用户可开——全域低幅扰动是平台
    // 判重算法公开打击的规避模式，可能反成限流诱因；默认=产品立场不替用户做规避
    // 动作，开启与否如实记进自检成绩单（成片可自证）。
    {
      key: 'export.dedup_jitter',
      label: '逐片段微扰动',
      type: 'switch',
      help: '开启后每片段带微量变速/缩放/亮度对比扰动（同素材多人出片时降低画面重复感）；注意：这类全域扰动可能被平台识别为刻意规避，反而增加限流风险。默认关闭，开启与否会如实记进出片成绩单',
    },
    // 旁白人声统一链（0.2.8 E3）：默认开、用户可关——链只挂在配音/旁白那一路，
    // 原声段一个字都不动；关掉=按合成原样混入，出片速度不变（链在混音层，不碰 TTS 缓存）。
    {
      key: 'audio.voice_chain',
      label: '旁白人声统一处理',
      type: 'switch',
      help: '开启后旁白统一去掉 70Hz 以下低频、轻减 250Hz 混浊、再做一次轻压缩，让不同音色的旁白听起来像同一条生产线出来的；只影响配音/旁白，原片原声不受影响。默认开启，关掉会让已剪好的段重渲一次',
    },
    // BGM 床形态（0.2.8 E1）：默认按情绪分段；单曲是 0.2.7 的旧行为，留给 A/B 与回退。
    {
      key: 'audio.bgm_mode',
      label: 'BGM 铺法',
      type: 'select',
      help: '按情绪分段=剧情情绪反转时换曲（同一情绪至少 8 秒、整片最多 3 种情绪，避免听成串烧）；整片一床=从开头到结尾同一首，用于对照试听或回退',
      options: () => [
        { label: '按情绪分段（推荐）', value: 'cue' },
        { label: '整片一床', value: 'single' },
      ],
    },
    // 转场音效（0.2.8 E2）：默认关、只有开关没有音量——响度在素材里定死，
    // 多一个滑杆只会多一种「这版声音为什么不对」。
    {
      key: 'audio.sfx.enabled',
      label: '转场音效',
      type: 'switch',
      help: '在三个位置各响一声：开场第一段、金句收尾（最后一段开头）、情绪换曲点。素材随包自带，响度比 BGM 床高 2dB、不压人声；默认关闭，打开后也只在这三个位置出现',
    },
  ],
};

const DOWNLOAD_SECTION: SectionSpec = {
  id: 'download',
  title: '下载加速',
  fields: [
    {
      key: 'download.hf_mirror',
      label: 'HuggingFace 镜像站',
      type: 'text',
      placeholder: 'https://hf-mirror.com',
      help: '模型下载的国内镜像；镜像站失效时可自行替换',
    },
    {
      key: 'download.ms_base',
      label: 'ModelScope 站点',
      type: 'text',
      placeholder: 'https://modelscope.cn',
    },
  ],
};

/** Agent 网关：本机回环 HTTP 工具面（外部 agent 调用文案审查与标题出稿）。 */
const AGENT_GATEWAY_SECTION: SectionSpec = {
  id: 'agent-gateway',
  title: 'Agent 网关',
  fields: [
    {
      key: 'agent_gateway.enabled',
      label: '启用 Agent 网关',
      type: 'switch',
      help: '在本机 127.0.0.1 起 HTTP 工具面，外部 agent 可调用文案审查与标题出稿；保存后立即生效',
    },
    {
      key: 'agent_gateway.port',
      label: '端口',
      type: 'number',
      min: 1024,
      max: 65535,
      help: '监听端口；改动保存即重启监听',
    },
    {
      key: 'agent_gateway.token',
      label: '访问 Token',
      type: 'password',
      help: '调用方携带 Authorization: Bearer <token>；留空保存时自动生成并回填；显示为掩码，原样保存不会覆写',
    },
  ],
};

const HARDWARE_SECTION: SectionSpec = {
  id: 'hardware',
  title: '硬件',
  fields: [
    {
      key: 'hardware.max_parallel_jobs',
      label: '最大并行任务数',
      type: 'number',
      min: 1,
      max: 8,
      help: '重启服务后完全生效',
    },
    // 配音槽位（2026-12-09 事故后补的入口）：本地克隆引擎一个槽位 = 一个常驻 worker
    // = 一整份模型内存（IndexTTS-2.5 约 10.2GB）。默认串行：机器不是只跑配音。
    // 「自动」保留但得自己选——它按可用内存扣掉系统预留再算，小机器仍会落到 1。
    {
      key: 'hardware.tts_parallel',
      label: '配音并行数',
      type: 'select',
      help: '串行=一段一段配音，最省内存（默认）；自动=按可用内存与核数算，会先扣掉给系统的预留；固定 2–4 需要足够空闲内存，否则会换页甚至卡死在就绪握手',
      options: () => [
        { label: '串行（推荐）', value: '1' },
        { label: '自动', value: '0' },
        { label: '2 个并行', value: '2' },
        { label: '3 个并行', value: '3' },
        { label: '4 个并行', value: '4' },
      ],
    },
  ],
};

/** 分区按使用频率排序：出片 → 生产线默认值 → 分析 → 字幕 → Agent 网关 → 下载 → 硬件（DSS §4.1）。 */
export function buildSections(dynamic: DynamicOptions): readonly SectionSpec[] {
  return [
    EXPORT_SECTION,
    productionSection(dynamic),
    ANALYSIS_SECTION,
    subtitleSection(dynamic),
    AGENT_GATEWAY_SECTION,
    DOWNLOAD_SECTION,
    HARDWARE_SECTION,
  ];
}
