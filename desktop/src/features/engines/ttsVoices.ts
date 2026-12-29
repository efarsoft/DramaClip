/** 引擎音色目录：每个引擎的音色体系互不相通，故按引擎独立成键存储。
 *
 * audio.cpp 预置音色 = Kokoro GGUF 的 8 个中文音色；Edge 为微软官方中文音色名。
 * 这张表跟着 TTS 工厂的 ``supported()`` 走：工厂撤下一个引擎，这里必须一起撤，
 * 否则下拉能把业主送到一条造不出声的路上了。
 */
import type { DefaultOptionType } from 'antd/es/select';

export type TtsEngineName = 'audiocpp' | 'edge' | 'cosyvoice_cloud' | 'openai_compat';

export const TTS_ENGINES: readonly TtsEngineName[] = ['audiocpp', 'edge', 'cosyvoice_cloud', 'openai_compat'];

/** 不需要本地模型的引擎：Edge 免模型免资产。云端引擎（cosyvoice_cloud/openai_compat）
 *  以资产行为准（跟 cosyvoice_cloud 同口径：就绪卡等自检，不冒充免装）。 */
export const TTS_MODEL_FREE_ENGINES: readonly TtsEngineName[] = ['edge'];

/** 引擎短名 → 展示名（设置值只有短名，UI 上说短名等于让人猜）。 */
export const TTS_ENGINE_LABEL: Record<TtsEngineName, string> = {
  audiocpp: '本地配音',
  edge: 'Edge',
  cosyvoice_cloud: 'CosyVoice 云端',
  openai_compat: '兼容端点 TTS',
};

/** 设置值 → 展示名；未登记引擎原样回显（不编名字）。 */
export function ttsEngineLabel(engine: string): string {
  return (TTS_ENGINE_LABEL as Record<string, string>)[engine] ?? engine;
}

/** 免本地模型的引擎（云端）：这类引擎没有「缺模型」这一态。 */
export function isModelFreeEngine(engine: string): boolean {
  return (TTS_MODEL_FREE_ENGINES as readonly string[]).includes(engine);
}

/** 设置值 → 该引擎的音色下拉；未登记的引擎没有音色可给。 */
export function voiceOptions(engine: string, model = ''): DefaultOptionType[] {
  if (engine === 'cosyvoice_cloud') return cloudVoiceOptions(model);
  if (engine === 'openai_compat') return compatVoiceOptions(model);
  return (TTS_VOICE_OPTIONS as Record<string, DefaultOptionType[]>)[engine] ?? [];
}

/** 云端模型代际 → 音色表：系统音色不能跨模型版本混用；
 *  v3.5 不提供系统音色，返回空表，由输入框填写复刻/设计音色 ID。 */
export function cloudVoiceOptions(model: string): DefaultOptionType[] {
  const name = model.toLowerCase();
  if (name.includes('qwen3-tts') || name.startsWith('qwen-tts')) {
    return QWEN3_TTS_VOICES;
  }
  if (name.includes('qwen-audio')) {
    return name.includes('3.1') ? QWEN_AUDIO_31_TTS_VOICES : QWEN_AUDIO_30_TTS_VOICES;
  }
  if (name.includes('v3.5')) return [];
  if (name.includes('v3')) return COSYVOICE_V3_VOICES;
  return COSYVOICE_CLOUD;
}

/** 云端音色下拉为空时的可操作说明；有系统音色时返回普通体系提示。 */
export function cloudVoiceHint(model: string): string {
  const name = model.toLowerCase();
  if (name.includes('cosyvoice-v3.5')) {
    return 'CosyVoice v3.5 不支持系统音色：请先在百炼完成音色复刻或音色设计，再把返回的音色 ID 填入上方输入框。';
  }
  if (name.includes('qwen3-tts') || name.startsWith('qwen-tts')) {
    return 'Qwen3-TTS 使用 Cherry、Ethan 等独立音色名；也可直接填写复刻/设计音色 ID。';
  }
  if (name.includes('qwen-audio-3.1')) {
    return 'Qwen-Audio 3.1 音色需带 _v3.1 后缀；克隆/设计音色 ID 也可直接填写。';
  }
  if (name.includes('qwen-audio')) {
    return 'Qwen-Audio 3.0 与 3.1 音色不通用；克隆/设计音色 ID 可直接填写。';
  }
  return '百炼预置音色，下拉选择或填写克隆/设计音色 ID。';
}

/** 兼容端点（SiliconFlow 系）系统音色：值=「模型名:音色名」，克隆音色（speech: uri）走自定义手填。
 *  模型名不含「/」时按 CosyVoice2 官方示范模型回前缀——其他服务商按各自音色体系手填。 */
export function compatVoiceOptions(model: string): DefaultOptionType[] {
  const prefix = model.includes('/') ? model : 'FunAudioLLM/CosyVoice2-0.5B';
  const voices: { label: string; value: string }[] = [
    { label: 'alex · 男声（沉稳）', value: 'alex' },
    { label: 'benjamin · 男声（低沉）', value: 'benjamin' },
    { label: 'charles · 男声（磁性）', value: 'charles' },
    { label: 'david · 男声（欢快）', value: 'david' },
    { label: 'anna · 女声（沉稳）', value: 'anna' },
    { label: 'bella · 女声（激情）', value: 'bella' },
    { label: 'claire · 女声（温柔）', value: 'claire' },
    { label: 'diana · 女声（欢快）', value: 'diana' },
  ];
  return voices.map((voice) => ({ label: voice.label, value: `${prefix}:${voice.value}` }));
}

/** 引擎 → 音色设置键。切换引擎互不覆盖各自的音色选择。 */
export function voiceSettingKey(engine: string): string {
  return `tts.voice.${engine}`;
}

/**
 * 克隆引擎的第二参考音：双人对谈里 A/B 两个角色各用一个音色。
 * 键长成 `tts.voice.audiocpp.a`，后端 `_EnginePool.voice_for_item` 按档读；
 * 不配就两人同色（那是自己跟自己对话，模式等于废了），所以这一格必须能点开。
 */
export function voiceSlotKey(engine: string, slot: 'a' | 'b'): string {
  return `${voiceSettingKey(engine)}.${slot}`;
}

function female(ids: string[]): { label: string; value: string }[] {
  return ids.map((id) => ({ label: `${id} · 女声`, value: id }));
}
function male(ids: string[]): { label: string; value: string }[] {
  return ids.map((id) => ({ label: `${id} · 男声`, value: id }));
}

const EDGE_VOICES: { label: string; value: string }[] = [
  { label: '晓晓 · 女声（温暖）', value: 'zh-CN-XiaoxiaoNeural' },
  { label: '晓伊 · 女声', value: 'zh-CN-XiaoyiNeural' },
  { label: '云希 · 男声', value: 'zh-CN-YunxiNeural' },
  { label: '云扬 · 男声（播音）', value: 'zh-CN-YunyangNeural' },
  { label: '云健 · 男声（激情）', value: 'zh-CN-YunjianNeural' },
  { label: '云夏 · 男声（少年）', value: 'zh-CN-YunxiaNeural' },
  { label: '晓北 · 女声（东北）', value: 'zh-CN-liaoning-XiaobeiNeural' },
  { label: '晓妮 · 女声（陕西）', value: 'zh-CN-shaanxi-XiaoniNeural' },
  { label: '曉佳 · 女声（粤语）', value: 'zh-HK-HiuGaaiNeural' },
  { label: '曉曼 · 女声（粤语）', value: 'zh-HK-HiuMaanNeural' },
  { label: '雲龍 · 男声（粤语）', value: 'zh-HK-WanLungNeural' },
  { label: '曉臻 · 女声（台湾）', value: 'zh-TW-HsiaoChenNeural' },
  { label: '雲哲 · 男声（台湾）', value: 'zh-TW-YunJheNeural' },
  { label: '曉雨 · 女声（台湾）', value: 'zh-TW-HsiaoYuNeural' },
];

// CosyVoice-v2 云端音色（只适用于 v2 代模型；逐条核对官方音色列表 help.aliyun.com/zh/model-studio/cosyvoice-voice-list；
// 克隆音色在控制台/接口创建后填 id 同样可用）
const COSYVOICE_CLOUD = [
  { label: 'longwan_v2 · 女声（知性上进）', value: 'longwan_v2' },
  { label: 'longhua_v2 · 女声（活力甜美）', value: 'longhua_v2' },
  { label: 'longxiaochun_v2 · 女声（知性积极）', value: 'longxiaochun_v2' },
  { label: 'longxiaoxia_v2 · 女声（沉稳权威）', value: 'longxiaoxia_v2' },
  { label: 'longxiaobai_v2 · 女声（沉稳播报）', value: 'longxiaobai_v2' },
  { label: 'longyue_v2 · 女声（温暖磁性·有声书）', value: 'longyue_v2' },
  { label: 'longjing_v2 · 女声（新闻播报）', value: 'longjing_v2' },
  { label: 'longmiao_v2 · 女声（抑扬顿挫·解说感）', value: 'longmiao_v2' },
  { label: 'loongstella_v2 · 女声（干练利落）', value: 'loongstella_v2' },
  { label: 'longqiang_v2 · 女声（浪漫甜魅）', value: 'longqiang_v2' },
  { label: 'longcheng_v2 · 男声（睿智青年）', value: 'longcheng_v2' },
  { label: 'longshu_v2 · 男声（沉稳青年）', value: 'longshu_v2' },
  { label: 'longxiaocheng_v2 · 男声（磁性低音）', value: 'longxiaocheng_v2' },
  { label: 'longfei_v2 · 男声（激情磁性）', value: 'longfei_v2' },
  { label: 'longlaotie_v2 · 男声（东北直率·方言）', value: 'longlaotie_v2' },
];

// CosyVoice v3 系音色（官方音色列表 v3 代命名；短剧解说向精选——旁白知性/磁性 + 台词情感/沧桑）
const COSYVOICE_V3_VOICES = [
  { label: 'longanyang · 男声（龙安洋·阳光标杆）', value: 'longanyang' },
  { label: 'longanwen_v3 · 女声（优雅知性）', value: 'longanwen_v3' },
  { label: 'longxiaochun_v3 · 女声（知性积极）', value: 'longxiaochun_v3' },
  { label: 'longwan_v3 · 女声（细腻柔声）', value: 'longwan_v3' },
  { label: 'longanrou_v3 · 女声（温柔闺蜜）', value: 'longanrou_v3' },
  { label: 'longxing_v3 · 女声（温婉邻家）', value: 'longxing_v3' },
  { label: 'longyingling_v3 · 女声（温和共情）', value: 'longyingling_v3' },
  { label: 'longxiu_v3 · 男声（博才说书）', value: 'longxiu_v3' },
  { label: 'longtian_v3 · 男声（磁性理智）', value: 'longtian_v3' },
  { label: 'longsanshu_v3 · 男声（沉稳质感）', value: 'longsanshu_v3' },
  { label: 'longanzhi_v3 · 男声（睿智轻熟）', value: 'longanzhi_v3' },
  { label: 'longshu_v3 · 男声（沉稳青年）', value: 'longshu_v3' },
  { label: 'longcheng_v3 · 男声（智慧青年）', value: 'longcheng_v3' },
  { label: 'longanhuan_v3 · 女声（欢脱元气·台词）', value: 'longanhuan_v3' },
  { label: 'longhan_v3 · 男声（温暖痴情·台词）', value: 'longhan_v3' },
  { label: 'longhao_v3 · 男声（多情忧郁·台词）', value: 'longhao_v3' },
  { label: 'longlaobo_v3 · 男声（沧桑岁月·台词）', value: 'longlaobo_v3' },
];

// Qwen3-TTS 官方音色（qwen-tts-voice-list）：独立的首字母大写音色名。
const QWEN3_TTS_VOICES = [
  { label: 'Cherry · 芊悦（阳光亲切女声）', value: 'Cherry' },
  { label: 'Serena · 苏瑶（温柔女声）', value: 'Serena' },
  { label: 'Ethan · 晨煦（阳光活力男声）', value: 'Ethan' },
  { label: 'Chelsie · 千雪（二次元女声）', value: 'Chelsie' },
  { label: 'Momo · 茉兔（活泼女声）', value: 'Momo' },
  { label: 'Moon · 月白（率性男声）', value: 'Moon' },
  { label: 'Kai · 凯（低沉男声）', value: 'Kai' },
  { label: 'Ryan · 甜茶（戏感男声）', value: 'Ryan' },
  { label: 'Eldric Sage · 沧明子（沉稳老年男声）', value: 'Eldric Sage' },
  { label: 'Vincent · 田叔（沙哑烟嗓男声）', value: 'Vincent' },
  { label: 'Neil · 阿闻（新闻主持男声）', value: 'Neil' },
  { label: 'Bellona · 燕铮莺（洪亮叙事女声）', value: 'Bellona' },
];

// Qwen-Audio 3.0 官方音色（qwen-audio-tts-voice-list）；3.0/3.1 不能混用。
const QWEN_AUDIO_30_TTS_VOICES = [
  { label: 'longanhuan_v3.6 · 女声（龙安欢）', value: 'longanhuan_v3.6' },
  { label: 'longanlingxin · 女声（龙安灵心）', value: 'longanlingxin' },
  { label: 'longanfengyue · 女声（龙安风悦）', value: 'longanfengyue' },
  { label: 'longanyuanfei · 女声（龙安元妃）', value: 'longanyuanfei' },
  { label: 'longchuanshu_v3.6 · 男声（龙川叔）', value: 'longchuanshu_v3.6' },
  { label: 'longhuohuo_v3.6 · 男声（龙火火）', value: 'longhuohuo_v3.6' },
  { label: 'longanlufeng · 男声（龙安鲁风）', value: 'longanlufeng' },
  { label: 'longjielidou_v3.6 · 男声（龙杰力豆）', value: 'longjielidou_v3.6' },
];

// Qwen-Audio 3.1 官方音色：系统音色统一带 _v3.1 后缀。
const QWEN_AUDIO_31_TTS_VOICES = [
  { label: 'longanhuan_v3.1 · 女声（龙安欢）', value: 'longanhuan_v3.1' },
  { label: 'longanlingxin_v3.1 · 女声（龙安灵心）', value: 'longanlingxin_v3.1' },
  { label: 'longanfengyue_v3.1 · 女声（龙安风悦）', value: 'longanfengyue_v3.1' },
  { label: 'xunanchuan_v3.1 · 男声（许南川）', value: 'xunanchuan_v3.1' },
  { label: 'anmingyuan_v3.1 · 男声（安明远·旁白）', value: 'anmingyuan_v3.1' },
  { label: 'longshu_v3.1 · 男声（龙书·新闻）', value: 'longshu_v3.1' },
  { label: 'longcheng_v3.1 · 男声（龙橙）', value: 'longcheng_v3.1' },
  { label: 'longmiao_v3.1 · 女声（龙妙·有声书）', value: 'longmiao_v3.1' },
];

const AUDIOCPP_KOKORO_FEMALE_IDS = [
  'zf_xiaobei', 'zf_xiaoni', 'zf_xiaoxiao', 'zf_xiaoyi',
];
const AUDIOCPP_KOKORO_MALE_IDS = [
  'zm_yunjian', 'zm_yunxi', 'zm_yunxia', 'zm_yunyang',
];
const AUDIOCPP_KOKORO_VOICES: readonly DefaultOptionType[] = [
  { label: '女声', options: female(AUDIOCPP_KOKORO_FEMALE_IDS) },
  { label: '男声', options: male(AUDIOCPP_KOKORO_MALE_IDS) },
];
const AUDIOCPP_PRESET_VOICES = new Set<string>([
  ...AUDIOCPP_KOKORO_FEMALE_IDS,
  ...AUDIOCPP_KOKORO_MALE_IDS,
]);

export function isAudiocppPresetVoice(voice: string): boolean {
  return AUDIOCPP_PRESET_VOICES.has(voice);
}

export const TTS_VOICE_OPTIONS: Record<TtsEngineName, DefaultOptionType[]> = {
  audiocpp: [...AUDIOCPP_KOKORO_VOICES],
  edge: EDGE_VOICES,
  cosyvoice_cloud: COSYVOICE_CLOUD,
  openai_compat: [], // 音色随模型走（compatVoiceOptions(model) 分支先行），静态表只保 Record 完整
};
