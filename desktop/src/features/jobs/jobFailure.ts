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

export interface FailureRoute {
  /** 目标 tab：修法落在哪个域，就送去哪个域。 */
  readonly tab: 'tts' | 'asr';
  readonly label: string;
}

/** 失败原文 → 落点；认不出的返回 null（缺席，不是假按钮）。 */
export function failureRoute(error: string): FailureRoute | null {
  if (!error.includes(RUNTIME_MARK)) return null;
  // 识别侧的修法在 ASR 页，配音侧在配音页——送错页等于没修。
  if (error.includes('语音识别')) return { tab: 'asr', label: '去 ASR 页修复' };
  return { tab: 'tts', label: '去配音页修复' };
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
  const first = error.split(/[。；]/)[0]?.trim() ?? '';
  return first === '' ? '服务端未给出原因' : first;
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
