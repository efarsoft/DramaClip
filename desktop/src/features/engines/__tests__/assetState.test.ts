// 资产状态：UI 上每一句「就绪 / 缺模型 / 不完整 / 待接入」都必须能回溯到
// models.list 的 engine_ready + status + size_bytes 与 models.verify 的体检结论，
// 而不是前端写死的常量。
import { describe, expect, it } from 'vitest';
import type { ModelInfo } from '@dramaclip/protocol';
import {
  activateById,
  activateSettings,
  activeAsset,
  assetState,
  assetSummary,
  canActivate,
  cardStateNote,
  deleteNote,
  downloadFailureNote,
  domainStats,
  externalAssets,
  failureNote,
  formatBytes,
  partitionAssets,
  reportsOf,
  displayState,
  humanAgo,
  usageNote,
  stateLabel,
  warnCount,
  warnNote,
  warnSummary,
  localDomainModels,
} from '../assetState';
import type { ModelDownloadState } from '../../../stores/ui';
import { externalRecord, importRecord, model, report, selftestOk } from './fixtures';

describe('就绪的旁注：说你用过它没有，而不是再说一遍没证明', () => {
  const NOW = 1_700_000_000_000;

  it('没试听过 → 「还没试听过」，不再写「还没真跑过」（与「就绪」读着打架）', () => {
    const text = usageNote(model(), NOW);
    expect(text).toBe('还没试听过');
    expect(text).not.toContain('真跑过');
  });

  it('试听或出片跑通 → 「多久之前合成过」', () => {
    expect(usageNote(model({ last_run: { ts: NOW - 12 * 60_000, ok: true, note: '' } }), NOW)).toBe(
      '12 分钟前合成过',
    );
  });

  it('跑挂过 → 状态词本身降级成「上次没跑通」，绿点子不再替失败打掩护', () => {
    const failedRun = model({
      last_run: { ts: NOW - 3 * 3_600_000, ok: false, note: 'RuntimeError: 环境不可用' },
    });
    expect(displayState(failedRun, 'ready')).toBe('failed');
    expect(stateLabel('failed')).toBe('上次没跑通');
    expect(usageNote(failedRun, NOW)).toBe('3 小时前没跑通');
  });

  it('没跑过不降级：文件和加载都验过，第一次出片本来就是用它', () => {
    expect(displayState(model(), 'ready')).toBe('ready');
  });

  it('其他状态不受运行账本影响', () => {
    const failedRun = model({ last_run: { ts: NOW, ok: false, note: '' } });
    expect(displayState(failedRun, 'untested')).toBe('untested');
  });

  it('人话刻度：一分钟内给刚刚，超过一天给天', () => {
    expect(humanAgo(NOW - 30_000, NOW)).toBe('刚刚');
    expect(humanAgo(NOW - 90 * 60_000, NOW)).toBe('1 小时前');
    expect(humanAgo(NOW - 3 * 86_400_000, NOW)).toBe('3 天前');
  });
});

describe('assetState', () => {
  it('已装 + 引擎接入 + 校验通过 + 自检通过 → ready（唯一能报「就绪」的组合，§10.1）', () => {
    expect(assetState(model(), report(), selftestOk())).toBe('ready');
  });

  it('校验通过但自检没过/没跑 → untested：文件在 ≠ 能推，不冒充就绪', () => {
    expect(assetState(model(), report())).toBe('untested');
    expect(assetState(model(), report(), { ok: false, error: 'cuDNN 找不到' })).toBe('untested');
    expect(stateLabel('untested')).toBe('待自检');
  });

  it('没有能力层自检的引擎 → unsupported，不冒充失败也不要求自检', () => {
    const nano = model({ engine: 'fun_asr_nano', selftest_supported: false });
    expect(assetState(nano, report(), { ok: false, unsupported: true })).toBe('unsupported');
    expect(stateLabel('unsupported')).toBe('不支持自检');
  });

  it('已装但体检不通过 → incomplete（自检救不了文件层的 fail）', () => {
    const broken = report({
      ok: false,
      checks: [
        { name: '必需文件齐全', status: 'fail', detail: '缺 3 项：tokenizer.json' },
        { name: '权重完整', status: 'fail', detail: '疑似下载中断' },
      ],
    });
    expect(assetState(model(), broken, selftestOk())).toBe('incomplete');
    expect(canActivate(model(), broken)).toBe(false);
  });

  it('引擎未接入 → reserve，且装没装都不能生效', () => {
    const wired = model({ engine_ready: false });
    expect(assetState(wired, report({ engine_ready: false }))).toBe('reserve');
    expect(assetState(wired, undefined)).toBe('reserve');
    expect(canActivate(wired, report({ engine_ready: false }))).toBe(false);
  });

  it('验收用例：目录被改名后 status 变 not_installed → 缺模型且不得生效', () => {
    const movedAway = model({ status: 'not_installed', size_bytes: 0 });
    expect(assetState(movedAway, undefined)).toBe('missing');
    expect(stateLabel('missing')).toBe('缺模型');
    expect(canActivate(movedAway, undefined)).toBe(false);
  });

  it('未校验 → unverified：不冒充就绪，也不给「选为生效」（§10.1 缺陷 4：绿灯必须有证据）', () => {
    expect(assetState(model(), undefined)).toBe('unverified');
    expect(canActivate(model(), undefined)).toBe(false);
  });

  it('warn 级异常不禁用生效（残留/无从对账照样可选），fail 才禁', () => {
    const withWarn = report({
      ok: true,
      checks: [{ name: '中断残留', status: 'warn', detail: '1 个 .incomplete（192MB）' }],
    });
    expect(canActivate(model(), withWarn)).toBe(true);
  });
});

describe('failureNote', () => {
  it('汇总 fail 项供横幅使用', () => {
    const note = failureNote(
      report({
        ok: false,
        checks: [
          { name: '必需文件齐全', status: 'fail', detail: '缺 3 项' },
          { name: '依赖组', status: 'pass' },
        ],
      }),
    );
    expect(note).toContain('必需文件齐全');
    expect(note).not.toContain('依赖组');
  });

  it('通过或未体检 → undefined', () => {
    expect(failureNote(report())).toBeUndefined();
    expect(failureNote(undefined)).toBeUndefined();
  });
});

describe('warn 上卡（§10.1 降级的另一半：可见 + 有修法）', () => {
  const withWarns = report({
    ok: true,
    checks: [
      { name: '中断残留', status: 'warn', detail: '1 个 .incomplete 半截文件（192MB）' },
      { name: '唯一路径', status: 'warn', detail: '另有 1 处同名缓存', paths: ['D:\\x'] },
      { name: '权重非空', status: 'pass' },
    ],
  });

  it('warnCount/warnSummary：只数 warn，摘要只列判据名（行内窄）', () => {
    expect(warnCount(withWarns)).toBe(2);
    expect(warnSummary(withWarns)).toBe('2 项待修：中断残留、唯一路径');
    expect(warnCount(report())).toBe(0);
    expect(warnSummary(undefined)).toBeUndefined();
  });

  it('warnNote：详情带后端原话，供 title 展开', () => {
    expect(warnNote(withWarns)).toContain('192MB');
    expect(warnNote(report())).toBeUndefined();
  });
});

describe('partitionAssets', () => {
  it('按 engine_ready 分「可用 / 储备」，而不是按下载进度', () => {
    const { usable, reserve } = partitionAssets([
      model(),
      model({ model_id: 'indextts2', engine: 'indextts2', engine_ready: false }),
    ]);
    expect(usable.map((m) => m.model_id)).toEqual(['audiocpp-kokoro']);
    expect(reserve.map((m) => m.model_id)).toEqual(['indextts2']);
  });

  it('储备项下载完成后仍留在储备分区（除非 engine_ready 真变了）', () => {
    const reserveModel = model({ model_id: 'indextts2', engine_ready: false });
    expect(partitionAssets([reserveModel]).usable).toHaveLength(0);
  });
});

describe('formatBytes', () => {
  it('0 显示破折号，不留个假的 0GB', () => {
    expect(formatBytes(0)).toBe('—');
  });

  it('不足 1GB 用 MB，其余用 GB 两位小数', () => {
    expect(formatBytes(480 * 1024 * 1024)).toBe('480MB');
    expect(formatBytes(630783979)).toBe('602MB');
    expect(formatBytes(1024 ** 3)).toBe('1.00GB');
    expect(formatBytes(9.75 * 1024 ** 3)).toBe('9.75GB');
  });
});

describe('activateSettings', () => {
  it('audio.cpp ASR 按具体候选生效，且能被 activeAsset 原样找回', () => {
    const item = model({ model_id: 'audiocpp-moss-asr', kind: 'asr', engine: 'audiocpp' });
    const values = activateSettings(item);
    expect(values).toEqual({ 'asr.engine': 'audiocpp', 'asr.model': 'audiocpp-moss-asr' });
    expect(activeAsset([item], 'asr', values)?.model_id).toBe('audiocpp-moss-asr');
    // 老库只有 asr.engine 时仍能找回，升级不把生效卡清空。
    expect(activeAsset([item], 'asr', { 'asr.engine': 'audiocpp' })?.model_id).toBe('audiocpp-moss-asr');
  });

  it('TTS 生效写回引擎名与具体候选，并能用同一份设置找回这件资产', () => {
    const item = model({ kind: 'tts' });
    const values = activateSettings(item);
    expect(values).toEqual({ 'tts.engine': 'audiocpp', 'tts.audiocpp_model': 'audiocpp-kokoro' });
    expect(activeAsset([item], 'tts', values)?.model_id).toBe('audiocpp-kokoro');
  });

  it('选了配音候选就按候选找资产，没选（老库）仍按音色类型猜家族', () => {
    const models = [
      model({ model_id: 'audiocpp-indextts2', kind: 'tts', engine: 'audiocpp', status: 'installed' }),
      model({ model_id: 'audiocpp-ming3-tts', kind: 'tts', engine: 'audiocpp', status: 'installed' }),
    ];
    expect(
      activeAsset(models, 'tts', {
        'tts.engine': 'audiocpp',
        'tts.audiocpp_model': 'audiocpp-ming3-tts',
        'tts.voice.audiocpp': 'C:/ref.wav',
      })?.model_id,
    ).toBe('audiocpp-ming3-tts');
    expect(
      activeAsset(models, 'tts', { 'tts.engine': 'audiocpp', 'tts.voice.audiocpp': 'C:/ref.wav' })?.model_id,
    ).toBe('audiocpp-indextts2');
  });

  it('audio.cpp 按音色选择对应已装家族：预置音色取 Kokoro，参考音频取克隆家族', () => {
    const models = [
      model({ model_id: 'audiocpp-indextts2', kind: 'tts', engine: 'audiocpp', name: 'IndexTTS2' }),
      model({ model_id: 'audiocpp-kokoro', kind: 'tts', engine: 'audiocpp', name: 'Kokoro' }),
    ];
    expect(
      activeAsset(models, 'tts', { 'tts.engine': 'audiocpp', 'tts.voice.audiocpp': 'zf_xiaobei' })?.model_id,
    ).toBe('audiocpp-kokoro');
    expect(
      activeAsset(models, 'tts', { 'tts.engine': 'audiocpp', 'tts.voice.audiocpp': 'C:/ref.wav' })?.model_id,
    ).toBe('audiocpp-indextts2');
    // 选了克隆候选但音色仍是预置：实际合成走 Kokoro，生效卡也必须显示 Kokoro。
    expect(
      activeAsset(models, 'tts', {
        'tts.engine': 'audiocpp',
        'tts.audiocpp_model': 'audiocpp-indextts2',
        'tts.voice.audiocpp': 'zf_xiaobei',
      })?.model_id,
    ).toBe('audiocpp-kokoro');
    expect(
      activeAsset(models, 'tts', {
        'tts.engine': 'audiocpp',
        'tts.audiocpp_model': 'audiocpp-kokoro',
        'tts.voice.audiocpp': 'C:/ref.wav',
      })?.model_id,
    ).toBe('audiocpp-indextts2');
  });
});

describe('本地导入的两种货：清单内多一个来源标记，清单外另起一组', () => {
  it('只有认不出身份的登记算「外部资产」，且按能力分到本域', () => {
    const records = [
      importRecord(),
      externalRecord({ kind: 'tts' }),
      externalRecord({ model_id: 'faster-whisper-medium' }),
      externalRecord(),
    ];

    expect(externalAssets(records, 'asr')).toEqual([externalRecord()]);
  });

  it('删除提示按落位方式说真话：搬进库的删文件，只登记的不动业主的盘', () => {
    expect(deleteNote(model())).toBe('删除后可随时重新下载。');
    expect(deleteNote(model({ imported: importRecord() }))).toContain('库里这一份');
    expect(deleteNote(model({ imported: importRecord({ mode: 'move' }) }))).toContain('库里这一份');
    expect(deleteNote(model({ imported: externalRecord() }))).toContain('自己盘上');
  });

  it('向导交回的 model_id 折算成设置值；库里查不到这一行就不猜', () => {
    expect(activateById([model()], 'audiocpp-kokoro')).toEqual({
      'tts.engine': 'audiocpp',
      'tts.audiocpp_model': 'audiocpp-kokoro',
    });
    expect(activateById([], 'audiocpp-kokoro')).toBeNull();
  });
});

describe('assetSummary', () => {
  it('已装数、实占字节、不完整数、未接入数各自独立', () => {
    const models = [
      model(),
      model({ model_id: 'faster-whisper-medium', kind: 'asr', engine: 'faster_whisper', size_bytes: 1024 }),
      model({ model_id: 'indextts2', engine: 'indextts2', engine_ready: false }),
      model({
        model_id: 'faster-whisper-small',
        kind: 'asr',
        engine: 'faster_whisper',
        status: 'not_installed',
        size_bytes: 0,
      }),
    ];
    const reports = reportsOf([report({ model_id: 'faster-whisper-medium', ok: false })]);

    const summary = assetSummary(models, reports);
    // 未安装那项：既不计入已装数，也不贡献字节。
    expect(summary.installed).toBe(3);
    expect(summary.bytes).toBe(350 * 1024 * 1024 * 2 + 1024);
    expect(summary.incomplete).toBe(1);
    expect(summary.reserve).toBe(1);
  });
});

describe('domainStats', () => {
  const ttsModels: ModelInfo[] = [
    model({ kind: 'tts' }),
    model({ kind: 'tts', model_id: 'indextts2', engine: 'indextts2', engine_ready: false }),
  ];

  it('可用 = 本域引擎已接入的件数，未接入的储备项不计入', () => {
    expect(domainStats(ttsModels, reportsOf([]), 'tts')).toEqual({ wired: 1, incomplete: 0 });
  });

  it('待修 = 本域体检不通过的件数，别域的不串进来', () => {
    const withAsr = [
      ...ttsModels,
      model({ kind: 'asr', model_id: 'faster-whisper-medium', engine: 'faster_whisper' }),
      // 「缺模型照样计入可用」：计的是 engine_ready，不是安装态。
      model({
        kind: 'asr',
        model_id: 'faster-whisper-large-v3',
        engine: 'faster_whisper',
        status: 'not_installed',
        size_bytes: 0,
      }),
    ];
    const broken = report({
      model_id: 'faster-whisper-medium',
      kind: 'asr',
      engine: 'faster_whisper',
      ok: false,
    });
    expect(domainStats(withAsr, reportsOf([broken]), 'asr')).toEqual({ wired: 2, incomplete: 1 });
    expect(domainStats(withAsr, reportsOf([broken]), 'tts')).toEqual({ wired: 1, incomplete: 0 });
  });
});


describe('localDomainModels（E-2 云端不再混入本地资产库）', () => {
  it('cloud 标记的条目不进本地域清单，其余原序保留', () => {
    const rows = [
      model({ model_id: 'kokoro', kind: 'tts', name: 'Kokoro' }),
      model({
        model_id: 'cosyvoice-cloud', kind: 'tts', engine: 'cosyvoice_cloud',
        name: '百炼语音合成（云端）', cloud: true,
      }),
      model({ model_id: 'paraformer', kind: 'asr', name: 'Paraformer' }),
      model({
        model_id: 'dashscope-cloud-asr', kind: 'asr', engine: 'dashscope_cloud',
        name: '百炼语音识别（云端）', cloud: true,
      }),
    ];
    expect(localDomainModels(rows, 'tts').map((m) => m.model_id)).toEqual(['kokoro']);
    expect(localDomainModels(rows, 'asr').map((m) => m.model_id)).toEqual(['paraformer']);
  });
});

describe('downloadFailureNote · 下载失败的原话交给宿主行（规格 H3 §3.1.2）', () => {
  const dl = (over: Partial<ModelDownloadState>): ModelDownloadState => ({
    percent: 0,
    status: 'failed',
    speed: '',
    eta: '',
    message: '',
    ...over,
  });

  it('failed → 分类原话整句给出，宿主行直接当可见文本渲染（不再只挂悬停）', () => {
    expect(downloadFailureNote(dl({ message: '网络超时或连接被断——稍后重试' }))).toBe(
      '下载失败：网络超时或连接被断——稍后重试',
    );
  });

  it('failed 但后端分类不出原因 → 如实说没给原因，不留一条静默空态', () => {
    expect(downloadFailureNote(dl({ message: '' }))).toContain('服务端未给出分类原因');
  });

  it('下载中 / 已完成 / 压根没下过 → 不占这一行', () => {
    expect(downloadFailureNote(dl({ status: 'downloading', message: 'x' }))).toBeUndefined();
    expect(downloadFailureNote(dl({ status: 'done', message: 'x' }))).toBeUndefined();
    expect(downloadFailureNote(undefined)).toBeUndefined();
  });

  it('cardStateNote：最近一次下载失败优先于体检补充行，没失败才回到原口径', () => {
    const broken = report({ ok: false, checks: [{ name: '必需文件齐全', status: 'fail', detail: '缺 config.json' }] });
    expect(cardStateNote('incomplete', broken, dl({ message: '磁盘空间不足' }))).toBe('下载失败：磁盘空间不足');
    expect(cardStateNote('incomplete', broken, undefined)).toContain('缺 config.json');
    expect(cardStateNote(null, undefined, undefined)).toBeUndefined();
  });
});
