/** 本集「剧里怎么喊人」（前端只读）：转写卡上用一行字告诉人这套台词怎么称呼角色。
 *
 *  为什么界面需要它：说话人只有「角色A/B/C」（声纹聚类），用户看不到任何名字，
 *  判断「这个角色到底是谁」全靠自己读台词。台词里本来天天在喊人——「大哥：洗头不？」
 *  「老公，我们怎么办」——把词捞出来摆在卡片上，比让用户逐行找省事。
 *
 *  规则与服务端 `engines/analysis/hotwords.cast_terms` 同源（那边的结果进模型提示词，
 *  这边只给人看）：冒号前 2~4 汉字优先；不带冒号但在台词里出现两次以上的称呼也算。
 *  **只给词，不给归属**：真机上同一个「角色A」的台词能冒出大哥/老板/先生三种呼语，
 *  按前缀指认说话人必错，所以这里不画「谁是谁」的线。
 */

/** 冒号前出现这些词不算称呼（代词、虚词、口头语）。 */
const TEXT_STOP = new Set([
  '你们', '我们', '他们', '她们', '大家', '自己', '别人', '这个', '那个',
  '什么', '怎么', '为什么', '不是', '没有', '知道', '觉得', '告诉', '现在',
  '刚才', '今天', '明天', '昨天', '以后', '以前', '时候', '东西', '事情',
  '不行', '可以', '真的', '就是', '还是', '但是', '因为', '所以', '如果',
  '一个', '两个', '这么', '那么', '多少', '哪里', '这儿', '那儿',
]);

/** 剧里喊人的称呼词（带冒号不带冒号都认）。 */
const APPELLATIONS = [
  '老公', '老婆', '媳妇', '丈夫', '妻子', '儿子', '女儿', '爸爸', '妈妈',
  '哥哥', '姐姐', '弟弟', '妹妹', '叔叔', '阿姨', '爷爷', '奶奶', '外公',
  '外婆', '老板', '总裁', '经理', '嫂子', '姐夫', '妹夫', '婆婆', '公公',
  '岳父', '岳母', '孩子', '宝贝', '医生', '警察', '律师', '老师', '师父',
];

const LEAD = /^\s*([\u4e00-\u9fa5]{2,4})\s*[：:]/;

/** 单集台词的叫法表，最多 6 个（服务端同口径）。 */
export function castTermsOf(texts: readonly string[]): string[] {
  const prefixCounts = new Map<string, number>();
  const termCounts = new Map<string, number>();
  for (const raw of texts) {
    const line = raw.trim();
    if (line === '') continue;
    const head = LEAD.exec(line)?.[1];
    if (head !== undefined && !TEXT_STOP.has(head)) {
      prefixCounts.set(head, (prefixCounts.get(head) ?? 0) + 1);
    }
    for (const term of APPELLATIONS) {
      if (line.includes(term)) termCounts.set(term, (termCounts.get(term) ?? 0) + 1);
    }
  }
  const ordered = [...prefixCounts.entries()]
    .sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1))
    .map(([word]) => word);
  const extra = [...termCounts.entries()]
    .filter(([, count]) => count >= 2)
    .sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1))
    .map(([word]) => word)
    .filter((word) => !ordered.includes(word));
  return [...ordered, ...extra].slice(0, 6);
}
