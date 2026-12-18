/**
 * 失败原因 → 能真点到的下一步（规格 H3 三段式的第三段）。
 *
 * 判据是后端文案里的稳定标记，不是人眼读中文：文案由
 * ``service/dramaclip/infra/runtime_copy.py`` 一处生成，改它必须同步这里的
 * ``RUNTIME_MARK``（两边各有测试钉住，见 jobFailure.test.ts）。
 *
 * 为什么需要这一层：出片失败行原本只有原文——用户读完「本地运行环境不可用」
 * 也不知道去哪修，而对新用户来说这一屏就是他对产品的全部印象。
 */
export const RUNTIME_MARK = '本地运行环境不可用';

/**
 * 旧版 TTS 预检 / 引擎适配链路的环境缺失措辞。新版后端统一生成 RUNTIME_MARK
 * （见 runtime_copy.py），但历史导出账与部分适配层仍是下面这批话。
 *
 * 注意：这些旧措辞只用于「读得懂、能归并」（见 legacyRuntimeHeadline），**不再路由到
 * 运行环境修复页**——它们对应的是已退役的「隔离 Python venv + IndexTTS worker」配音链路，
 * TTS 工厂现在只按当前设置实例化 edge / audio.cpp 等引擎，runtime 页也不再提供该 venv
 * 的修复动作。给一个修不好的入口比不给更糟；重试会走当前配音引擎设置。
 */
const LEGACY_RUNTIME_MARKS = ['运行环境未就绪', '需要隔离 Python', '隔离环境的解释器不在'] as const;

export interface FailureRoute {
  /** 运行环境统一在引擎中心的 runtime 页签修复。 */
  readonly tab: 'runtime';
  readonly label: string;
}

/** 失败原文 → 落点；认不出（或属于已退役旧链路）的返回 null（缺席，不是假按钮）。 */
export function failureRoute(error: string): FailureRoute | null {
  // 只认现行 runtime_copy.py 生成的标记；LEGACY_RUNTIME_MARKS 刻意不在这里。
  if (!error.includes(RUNTIME_MARK)) return null;
  return { tab: 'runtime', label: '去运行环境修复' };
}

/** 归并键：失败原文的首句（原文照样完整显示，这里只用来数「是不是同一个原因」）。
 *
 *  运行环境类失败在原文里埋在一串前缀之后（「旁白 intro-1 合成失败（engine=…）：
 *  RuntimeError: 本地运行环境不可用（…）：…」），直接取首句会把整段异常串当标题。
 *  认得出的标记就从标记处截到下一个冒号——一句能放进横幅的人话。
 */
export function failureHeadline(error: string): string {
  const mark = error.indexOf(RUNTIME_MARK);
  if (mark >= 0) {
    const tail = error.slice(mark).split(/[。：]/)[0] ?? '';
    if (tail.trim() !== '') return tail.trim();
  }
  const legacy = legacyRuntimeHeadline(error);
  if (legacy !== null) return legacy;
  const first = error.split(/[。；]/)[0]?.trim() ?? '';
  return first === '' ? '服务端未给出原因' : first;
}

/**
 * 旧版环境错误的短标题：以命中的环境短语为锚，向前带回引擎名（IndexTTS），
 * 向后在操作指引括号/句号前截断。不同旁白段 id（long1-intro 等）因此被归一为
 * 同一句话，dominantFailure 才能把整批环境缺失聚成一条，而不是按片段各算一种。
 */
function legacyRuntimeHeadline(error: string): string | null {
  const hit = LEGACY_RUNTIME_MARKS
    .map((mark) => ({ mark, index: error.indexOf(mark) }))
    .filter((entry) => entry.index >= 0)
    .sort((a, b) => a.index - b.index)[0];
  if (hit === undefined) return null;
  const tail = error.slice(hit.index).split(/[（(。；]/)[0]?.trim() ?? '';
  if (tail === '') return null;
  const before = error.slice(0, hit.index);
  const engine = (/([A-Za-z][A-Za-z0-9_.-]*)\s*$/.exec(before))?.[1];
  return engine !== undefined && !tail.startsWith(engine) ? `${engine} ${tail}` : tail;
}

export interface FailureGroup {
  readonly headline: string;
  readonly count: number;
  readonly route: FailureRoute | null;
}

/**
 * 同一原因的多条失败 → 一条汇总。单条返回 null：单条失败自己那一行就够，
 * 再叠一句「1 条失败是同一个原因」是噪音。
 */
export function dominantFailure(errors: readonly string[]): FailureGroup | null {
  if (errors.length < 2) return null;
  const counts = new Map<string, { count: number; sample: string }>();
  for (const error of errors) {
    const headline = failureHeadline(error);
    const entry = counts.get(headline);
    if (entry === undefined) counts.set(headline, { count: 1, sample: error });
    else entry.count += 1;
  }
  let best: { headline: string; count: number; sample: string } | null = null;
  for (const [headline, entry] of counts) {
    if (best === null || entry.count > best.count) best = { headline, ...entry };
  }
  if (best === null || best.count < 2) return null;
  return { headline: best.headline, count: best.count, route: failureRoute(best.sample) };
}
