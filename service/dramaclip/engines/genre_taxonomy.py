"""题材单一真相源：一个类目 = 名称 + 分类边界 + 表达重点 + 默认风格。

消费者只读这张表，不再各自维护一份标签/映射：

- ``semantic.genre``：用 ``GENRE_SPECS`` 拼分类器提示词，用 ``GENRES`` 校验答案
- ``narration``：用 ``GENRE_EMPHASIS`` 注入"这部戏该把镜头对准什么"
- ``styles``：用 ``GENRE_STYLE_MAP`` 做 auto 风格的通用底

新增或调整题材只改这里；漏改会被 ``tests/engines/semantic/test_genre_taxonomy.py`` 拦下。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class GenreSpec:
    name: str
    boundary: str
    emphasis: str
    style_id: str = "general"


GENRE_SPECS: tuple[GenreSpec, ...] = (
    GenreSpec(
        "逆袭爽剧",
        "主角从被轻视到翻身，靠能力或身份揭晓赢回位置。",
        "处境落差、翻盘的筹码怎么一步步攒够、打脸落点的节奏",
        "shuanggan",
    ),
    GenreSpec(
        "复仇虐渣",
        "主角要让伤害过自己的人付出代价。",
        "恨意的来处、证据与代价的升级、反杀那一口气、不轻易原谅的收束",
        "shuanggan",
    ),
    GenreSpec(
        "甜宠言情",
        "两人关系如何推进是主线。",
        "心动落到具体动作、两人需求的不对称、边界被推近的每一小步",
        "sweet",
    ),
    GenreSpec(
        "总裁豪门",
        "身份、资源、权力差本身是主线。",
        "身份与资源差、豪门规矩怎么压人、马甲/继承权揭穿的时点、情感选择背后的代价",
        "general",
    ),
    GenreSpec(
        "家庭伦理",
        "代际与血缘关系里的债与控制。",
        "照护债、同一件事的两套记忆、物件归谁、以爱为名的控制",
        "emotional",
    ),
    GenreSpec(
        "古装权谋",
        "礼法与权力结构里的博弈，无超自然力量。",
        "礼法与身份的束缚、宅门/朝堂的利害交换、台词里的刀、时代细节的可信",
        "immersive",
    ),
    GenreSpec(
        "玄幻仙侠",
        "有超自然力量体系，力量规则与代价是主线。",
        "力量体系的规则与代价、师门/血脉/因果债、升级与奇观、强者也会被规则反噬",
        "immersive",
    ),
    GenreSpec(
        "悬疑推理",
        "真相与证据的揭示是主线。",
        "谁看见什么、证据能不能自洽、动机藏在哪、反转要公平",
        "suspense",
    ),
    GenreSpec(
        "年代生活",
        "时代背景本身是压力源，日子怎么过是主线。",
        "匮乏年代里的具体选择、厂区/家庭的烟火气、时代事件怎么落到个人身上",
        "emotional",
    ),
    GenreSpec(
        "乡村种田",
        "土地、收成、乡土关系是主线。",
        "土地与收成、致富路径的具体步骤、宗族与乡邻的人情账、金手指的代价",
        "general",
    ),
    GenreSpec(
        "女性成长",
        "她要不要为自己活是主线。",
        "她决定为自己活的触发点、被谁定义又怎么拒绝、事业与关系的真实代价、不靠拯救者",
        "inspiring",
    ),
    GenreSpec(
        "萌宝亲情",
        "孩子是情感核心或行动主体。",
        "孩子的眼睛看见什么、护崽的本能、亲情与算计的对照、萌点别盖过危机",
        "emotional",
    ),
    GenreSpec(
        "中老年情感",
        "主角处于退休/丧偶/隔代阶段，被看见是主线。",
        "退休/丧偶后的具体处境、子女与伴侣的两难、被看见的情感需求、别用年轻偶像剧语感",
        "emotional",
    ),
    GenreSpec(
        "都市职场",
        "公司、项目、职位里的规则与代价是主线。",
        "规则与潜规则、项目/业绩的具体压力、阶层碰撞、选择的代价",
        "general",
    ),
    GenreSpec(
        "其他",
        "以上都不成立，或文旅/非遗/主旋律/体育/漫剧等低频类型。",
        "按素材自身的冲突重心提炼，不套类型模板",
        "general",
    ),
)

GENRES: tuple[str, ...] = tuple(spec.name for spec in GENRE_SPECS)
GENRE_EMPHASIS: dict[str, str] = {spec.name: spec.emphasis for spec in GENRE_SPECS}
GENRE_STYLE_MAP: dict[str, str] = {spec.name: spec.style_id for spec in GENRE_SPECS}


def genre_emphasis_block(genre: str) -> str:
    """题材侧重行：未知题材不注入，避免替模型编一个不存在的类型。"""
    text = GENRE_EMPHASIS.get(genre.strip(), "")
    return f"\n本题材表达重点：{text}" if text else ""
