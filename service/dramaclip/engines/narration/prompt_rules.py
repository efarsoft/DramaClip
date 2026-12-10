# 规则原文注册表：同 key 长短版合并保留最长（超集）——短版引用运行时拿长版，语义同源
RULE_TEXTS: dict[str, str] = {
    'no_same_ending_adjacent': '相邻段禁止同款收尾；同稿关键词、句式与悬念类型不得机械复读',
    'adjacent_episode_jump': '换集优先取相邻集，大跨度跳集只许跳往确有关键爆点的集，且前集段尾必须把跨集因果说破，禁止无因果跳切；',
    'hook_concrete_contrast': 'hook 必须含一个具体反差事实（身份/生死/数字），从现场瞬间或人物处境切入，禁上帝视角复盘，禁「他竟然…」式空泛悬念；',
    'question_ending_cap': '全稿以问号收尾的段至多两个。',
    'core_motif_cap': '核心意象（数字+物件，如两千斤玄铁锅）全稿至多完整点名两次，再提只讲它带来的新后果。',
    'info_gain': '每段都要让信息、关系或风险真的变化；不得只调换原句顺序或替换修饰词重复同一事实，再提必须带新的后果、关系变化或情绪升级；',
    'body_sensation_sparse': '每三到四段落一个人物的体感或心理瞬间；优先从冲突正在发生的现场瞬间切入，用环境、肢体体感、刺痛细节表现情绪，禁直呼「愤怒/悲伤」这类情绪名词',
    'json_only': '只输出 JSON，不要多余文字。',
    'every_segment_episode': '每个片段都必须带 episode，一个都不能漏；',
    'time_within_transcript': 'start 与 end 取自选段表里那些真实存在的段（按号落位），不得越过该集上界；end 允许跨到下一集（跨集段按集裁窗），但同一段不要连跨两集以上；',
    'timeline_sorted_no_overlap': '同集内按时间递增且互不重叠；',
    'no_spoiler_climax': '最大反转的谜底与人物结局留在全片之外：结果可以先摔给观众看（她当众撕婚书、他跪在雨里），但「为什么」和「后来」只留缺口、不给答案；禁空喊关注/点赞/收藏/二维码；',
    'cta_three_part': 'cta 是可选项，不强制：多数题材靠剧情、故事性与吸引力让人自己点进去，收尾自然停在悬念或情绪最高点就成立，不必加导看口播；确实需要（连播、合集这类要指路的形态）才写，写了要承接本段情绪、导看动作单独成句、话术随情绪变化，禁固定模板复读',
    'speaker_tag_realname': '台词前的[角色X]只是声纹标签，说明「谁在说话」，不是名字也不是称呼：写文案时用「剧里怎么喊人」里给的词，那一集没有这个词就用「那人/她/对方」，不许自己起名，也不许把标签写进正文；',
    'metanarrative': '禁元叙述（零容忍）：解说员在讲故事不在讲文件——「第X集」「画面里」「镜头」「素材」这类字眼一个不许有，观众不该意识到这是被剪出来的视频。',
    'numerals_cn': '数字一律写中文（两千斤/八年/四十七块）：「2,000斤」是报表写法，配音念出来全毁。',
    'person_consistent': '人称二选一并全篇统一，禁止中途切换。',
    'no_fabrication': '所有情节、细节、台词必须来自给定转写，禁止编造转写外的事件或设定；',
    'anchor_from_transcript': '真实锚点（年份/金额/物件/称呼）只能原样摘自转写，转写里没有就少写，禁止为凑数发明',
    'characters_recognizable': '每个出场的人都要让观众认得出来（身份或关系随出场带一句）；同一人物全稿只用一个写法；人物要有当下欲望、顾虑或一丝矛盾，不做纯工具人',
    'lines_cover_all_slots': 'lines 必须覆盖全部槽位 id；',
    'slot_contract': '文案必须完成该槽位的「要做的事」，不得答非所问；每槽写成完整口播句，不输出四字标签或半截残句；',
}


#: 不进生成提示词、由确定性后处理直接修的规则；审查仍保留作兜底。
#: 数字中文化在 scriptwriter / copywriter / flow_writer / pipeline 四处收口，
#: 再让模型「记得写中文」只会白占注意力，也挡不住它偶尔写成阿拉伯数字。
DETERMINISTIC_RULES: frozenset[str] = frozenset({"numerals_cn"})


def assemble(template: str) -> str:
    """{key} 占位 → 规则原文。不用 str.format：提示词含字面花括号。"""
    for key, text in RULE_TEXTS.items():
        template = template.replace("{" + key + "}", text)
    return template
