/** `speaker.mapping` 的键规则：`集号|角色标签`（全前端唯一定义点）。
 *
 * 集号是必须的：同一个「角色A」在第 1 集和第 9 集指两个不同的人；不带集号的
 * 裸标签键是 0.2.5 前人工建的老形式，作为跨集覆盖继续生效。
 *
 * 服务端同口径的唯一定义点在 `engines/analysis/speaker_identity.py`
 * （`speaker_key` / `speaker_name_of`）。两边各拼一遍的结果此前已经演过一次：
 * 查表顺序在五处不一致，谁先漂谁就静默认错人。
 */

export function speakerKeyOf(episodeNumber: number, label: string): string {
  return `${String(episodeNumber)}|${label}`;
}

/** 解析带集号的键；不是该形式（人工裸键）或集号不可解析时返回 null。 */
export function parseSpeakerKey(key: string): { episode: number; label: string } | null {
  const cut = key.indexOf('|');
  if (cut <= 0) {
    return null;
  }
  const episode = Number(key.slice(0, cut));
  const label = key.slice(cut + 1);
  if (!Number.isFinite(episode) || label === '') {
    return null;
  }
  return { episode, label };
}

/** 查名字：带集号键优先，回落裸标签；空串视作没名字（与服务端同口径）。 */
export function speakerNameOf(
  mapping: Record<string, string> | undefined,
  episodeNumber: number | undefined,
  label: string,
): string | undefined {
  if (mapping === undefined) {
    return undefined;
  }
  if (episodeNumber !== undefined) {
    const scoped = (mapping[speakerKeyOf(episodeNumber, label)] ?? '').trim();
    if (scoped !== '') {
      return scoped;
    }
  }
  const bare = (mapping[label] ?? '').trim();
  return bare !== '' ? bare : undefined;
}