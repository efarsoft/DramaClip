/**
 * 方案卡的四要素判据（规格 §4.3：角度名 · 取材集区间 · 钩子首句 · 自选理由 + 重叠率）。
 *
 * 卡片是只读的，但它把「K 条到底是不是 K 个不同卖点」这句话翻译成了界面上的字。
 * 这里钉的是翻译过程中最容易静默变形的三处：空值、零值、以及缺失字段。
 */
import { describe, expect, it } from 'vitest';
import type { NarrationPlan } from '@dramaclip/protocol';
import {
  groupPlansByMode,
  planCardView,
  quickCutCandidateIds,
  selectionStateOf,
  HOOK_MAX,
} from '../planCards';

function plan(over: Partial<NarrationPlan>): NarrationPlan {
  return {
    id: 'p1',
    project_id: 'proj',
    narration_mode: 'cross_narration',
    episode_ids: [],
    plan_data: { mode: 'cross_narration', timeline: [], narration_texts: [] },
    status: 'planned',
    created_at: 0,
    ...over,
  };
}

function withTexts(...texts: string[]): NarrationPlan {
  return plan({
    plan_data: {
      mode: 'cross_narration',
      timeline: [],
      narration_texts: texts.map((text, i) => ({ id: `n${String(i)}`, text })),
    },
  });
}

/** noUncheckedIndexedAccess 下取定长数组元素：测试里缺元素直接抛，不用非空断言。 */
function at<T>(items: readonly T[], index: number): T {
  const item = items[index];
  if (item === undefined) throw new Error(`测试数组缺少下标 ${String(index)} 的元素`);
  return item;
}

describe('quickCutCandidateIds', () => {
  it('排除未就绪与带硬阻断的方案，推荐项按原序排在其余可选项前', () => {
    const ids = quickCutCandidateIds([
      plan({ id: 'a', status: 'ready' }),
      plan({ id: 'b', status: 'ready' }),
      plan({ id: 'c', status: 'ready' }),
      plan({ id: 'blocked', status: 'ready', block_reason: '方案数据损坏' }),
      plan({ id: 'draft', status: 'draft' }),
    ]);
    // 同一模式默认推荐前两条 a、b；c 仍可出但非推荐，补在后面；坏方案不进候选。
    expect(ids).toEqual(['a', 'b', 'c']);
  });

  it('没有可出方案时返回空数组', () => {
    expect(quickCutCandidateIds([plan({ id: 'x', status: 'draft' })])).toEqual([]);
  });
});

describe('钩子首句', () => {
  it('取第一条解说文案，到句末标点为止', () => {
    const card = planCardView(withTexts('总裁不知道，她怀了他的孩子。第二句没人想看'));
    expect(card.hook).toBe('总裁不知道，她怀了他的孩子。');
  });

  it('没有句末标点时截断，不让整段独白挤爆卡片', () => {
    const card = planCardView(withTexts(`无标点${'长'.repeat(60)}`));
    expect(card.hook).toBe(`无标点${'长'.repeat(37)}…`);
  });

  it('句末标点在 40 字之后同样截断——长句不等于有边界', () => {
    const card = planCardView(withTexts(`${'句'.repeat(50)}。后面不看了`));
    expect(card.hook).toBe(`${'句'.repeat(HOOK_MAX)}…`);
  });

  it('原声模式没有解说文案 → 空串，界面据此不渲染这一行', () => {
    expect(planCardView(plan({})).hook).toBe('');
    expect(planCardView(withTexts('   ')).hook).toBe('');
  });
});

describe('取材集区间', () => {
  it('报集数而不是 id 列表', () => {
    expect(planCardView(plan({ episode_ids: ['e1', 'e2', 'e3'] })).episodes).toBe('取材 3 集');
    expect(planCardView(plan({ episode_ids: ['e1'] })).episodes).toBe('取材 1 集');
  });
});

describe('证据待核警告', () => {
  it('透传服务端落库的字符串警告', () => {
    const p = plan({
      plan_data: {
        mode: 'cross_narration',
        evidence_warnings: ['1 句支撑台词未能在转写中核实，已从证据中移除：“弼马温”'],
      } as unknown as NarrationPlan['plan_data'],
    });
    expect(planCardView(p).evidenceWarnings).toHaveLength(1);
    expect(planCardView(p).evidenceWarnings[0]).toContain('未能在转写中核实');
  });

  it('旧库行缺字段或混入脏值时归为干净字符串数组', () => {
    expect(planCardView(plan({})).evidenceWarnings).toEqual([]);
    const dirty = plan({
      plan_data: {
        evidence_warnings: ['有效警告', 3, '', null, '   '],
      } as unknown as NarrationPlan['plan_data'],
    });
    expect(planCardView(dirty).evidenceWarnings).toEqual(['有效警告']);
  });
});

describe('叙事母题徽标', () => {
  it('十二卡 id 逐一映射人读名', () => {
    const names: Record<string, string> = {
      glory_first: '先扬后揭',
      underdog: '蓄力爆发',
      folk_tale: '顺叙反转',
      cold_open_loop: '爆点回环',
      revenge_ledger: '复仇清算',
      masked_identity: '马甲揭晓',
      ticking_clock: '逼近死线',
      debt_of_love: '情感亏欠',
      onion_truth: '层层揭皮',
      rebirth_foreknowledge: '重生先知',
      fake_turns_real: '假戏成真',
      regret_hell: '追悔莫及',
    };
    for (const [arc, name] of Object.entries(names)) {
      const withArc = plan({
        plan_data: { mode: 'cross_narration', timeline: [], narration_texts: [], arc },
      });
      expect(planCardView(withArc).arc).toBe(name);
    }
  });

  it('没带母题（缺字段/空串/未知 id）不渲染徽标', () => {
    expect(planCardView(plan({})).arc).toBe('');
    const emptyArc = plan({
      plan_data: { mode: 'cross_narration', timeline: [], narration_texts: [], arc: '' },
    });
    expect(planCardView(emptyArc).arc).toBe('');
    const unknownArc = plan({
      plan_data: { mode: 'cross_narration', timeline: [], narration_texts: [], arc: 'nope' },
    });
    expect(planCardView(unknownArc).arc).toBe('');
  });
});

describe('声口徽标', () => {
  it('种子中文名随方案透传（服务端落 plan_data.style_seed）', () => {
    const withSeed = plan({
      plan_data: { mode: 'cross_narration', timeline: [], narration_texts: [], style_seed: '热评入局' },
    });
    expect(planCardView(withSeed).seed).toBe('热评入局');
    expect(planCardView(plan({})).seed).toBe('');
  });
});

describe('关系与证据资产', () => {
  it('有资产时压成一行：关系取第一条，证据带状态', () => {
    const withAssets = plan({
      plan_data: {
        mode: 'full_narration',
        timeline: [],
        narration_texts: [],
        spine: {
          protagonist: '沈修远',
          goal: '夺回药方',
          counterpart: '族长',
          cliffhanger: '真药方在谁手里',
          relationships: [
            { source: '沈修远', target: '族长', relation: '被逐出族谱的亲子与族长' },
            { source: '族长', target: '药铺掌柜', relation: '上下级' },
          ],
          evidence_props: [{ prop_id: 'recipe', name: '药方', status: '被调包' }],
        },
      },
    });
    expect(planCardView(withAssets).assets).toBe(
      '关系 沈修远→族长（被逐出族谱的亲子与族长） 等2条｜证据 药方·被调包',
    );
  });

  it('旧库方案没有 spine → 空串，卡片不占行', () => {
    expect(planCardView(plan({})).assets).toBe('');
    const emptySpine = plan({
      plan_data: {
        mode: 'full_narration',
        timeline: [],
        narration_texts: [],
        spine: { protagonist: '沈修远', goal: '夺回药方', counterpart: '族长', cliffhanger: '药方在哪' },
      },
    });
    expect(planCardView(emptySpine).assets).toBe('');
  });
});

describe('纯原片故事线卡面摘要（线内取场）', () => {
  it('有线内取场窗口 → 集号 + 爆点/停在台词摘录', () => {
    const withLine = plan({
      narration_mode: 'raw_clip',
      plan_data: {
        mode: 'raw_clip',
        timeline: [],
        narration_texts: [],
        storyline: {
          beats: [{ episode: 1, quote: '胎记在左手' }],
          climax: { episode: 4, quote: '这就是当年抱错的证据，你自己看！' },
          ending: { episode: 4, quote: '那我的亲生女儿到底在哪？' },
          windows: [
            { episode: 1, quote: '胎记在左手', start: 0, end: 3, role: 'beat' },
            { episode: 4, quote: '这就是当年抱错的证据，你自己看！', start: 10, end: 14, role: 'climax' },
            { episode: 4, quote: '那我的亲生女儿到底在哪？', start: 20, end: 23, role: 'ending' },
          ],
        },
      },
    });
    const line = planCardView(withLine).storyline;
    expect(line).toContain('线内取场 第1/4集');
    expect(line).toContain('爆点 第4集「这就是当年抱错的证据，你自己…」');
    expect(line).toContain('停在第4集「那我的亲生女儿到底在哪？」');
  });

  it('旧库没有 storyline → 空串，卡片不占行', () => {
    expect(planCardView(plan({})).storyline).toBe('');
    const malformed = plan({
      plan_data: {
        mode: 'raw_clip',
        timeline: [],
        narration_texts: [],
        storyline: '坏数据',
      } as unknown as NarrationPlan['plan_data'],
    });
    expect(planCardView(malformed).storyline).toBe('');
  });
});

describe('叙事任务徽标', () => {
  it('三种任务逐一映射人读名', () => {
    expect(
      planCardView(
        plan({ plan_data: { mode: 'full_narration', timeline: [], narration_texts: [], promo_task: 'pull_new' } }),
      ).task,
    ).toBe('投流切片');
    expect(
      planCardView(
        plan({ plan_data: { mode: 'full_narration', timeline: [], narration_texts: [], promo_task: 'follow_next' } }),
      ).task,
    ).toBe('结尾钩子片');
    expect(
      planCardView(
        plan({ plan_data: { mode: 'full_narration', timeline: [], narration_texts: [], promo_task: 'retain' } }),
      ).task,
    ).toBe('二创回顾');
  });

  it('旧库方案没有任务 → 空串，不占徽标', () => {
    expect(planCardView(plan({})).task).toBe('');
    expect(
      planCardView(
        plan({ plan_data: { mode: 'full_narration', timeline: [], narration_texts: [], promo_task: '' } }),
      ).task,
    ).toBe('');
  });
});

describe('重叠率', () => {
  it('null = 组内首条，没有兄弟可比，说清楚而不是显示空白', () => {
    expect(planCardView(plan({ overlap_max: null })).overlap).toBe('组内首条');
  });

  it('0 是「一点没重」，不能被当成缺失', () => {
    expect(planCardView(plan({ overlap_max: 0 })).overlap).toBe('取材重叠 0%');
  });

  it('比率按百分比读，60% 是服务端拒绝的上界', () => {
    expect(planCardView(plan({ overlap_max: 0.6 })).overlap).toBe('取材重叠 60%');
    expect(planCardView(plan({ overlap_max: 0.234 })).overlap).toBe('取材重叠 23%');
  });

  it('字段整个缺失（未带角度的旧模式方案）→ 与首条同一口径，不显示 NaN', () => {
    expect(planCardView(plan({})).overlap).toBe('组内首条');
  });
});

describe('角度名与理由', () => {
  it('透传模型给的角度名和自选理由', () => {
    const card = planCardView(
      plan({ angle: '误会式强拆', angle_reason: '全剧冲突最密的一段' }),
    );
    expect(card.angle).toBe('误会式强拆');
    expect(card.reason).toBe('全剧冲突最密的一段');
  });

  it('缺失时落到空串，不出现 undefined 字样', () => {
    const card = planCardView(plan({}));
    expect(card.angle).toBe('');
    expect(card.reason).toBe('');
  });
});

describe('剧本清洗丢弃段数', () => {
  function withDropped(count: number | undefined): NarrationPlan {
    return plan({
      plan_data: { mode: 'dialogue_narration', timeline: [], narration_texts: [], dropped_segments: count },
    });
  }

  it('丢掉几段是句要说的话——实测真机吃掉 22-23% 而界面上毫无痕迹', () => {
    expect(planCardView(withDropped(3)).dropped).toBe('剧本丢弃 3 段');
  });

  it('0 段不占卡片位置，缺失字段（非剧本模式）同样不占', () => {
    expect(planCardView(withDropped(0)).dropped).toBe('');
    expect(planCardView(withDropped(undefined)).dropped).toBe('');
    expect(planCardView(plan({})).dropped).toBe('');
  });
});

describe('转化门禁', () => {
  it('ready 可出片', () => {
    const card = planCardView(plan({ status: 'ready' }));
    expect(card.pickable).toBe(true);
    expect(card.gate).toBe('');
  });

  it('draft 不能勾选，原因优先用 block_reason', () => {
    const card = planCardView(plan({ status: 'draft', block_reason: '收尾没有指向看全集' }));
    expect(card.pickable).toBe(false);
    expect(card.gate).toBe('收尾没有指向看全集');
  });

  it('ready 但带 block_reason 仍不可勾选', () => {
    const card = planCardView(plan({ status: 'ready', block_reason: '方案数据损坏' }));
    expect(card.pickable).toBe(false);
    expect(card.gate).toBe('方案数据损坏');
  });

  it('软提醒 advisories 不阻止勾选，只透出到卡面（T0-5）', () => {
    const card = planCardView(
      plan({ status: 'ready', advisories: ['开场不足半秒，钩子站不住'] }),
    );
    expect(card.pickable).toBe(true);
    expect(card.gate).toBe('');
    expect(card.advisories).toEqual(['开场不足半秒，钩子站不住']);
  });

  it('坏 plan_data 缺 narration_texts 时不炸，钩子为空', () => {
    const card = planCardView(
      plan({
        status: 'ready',
        block_reason: '方案数据损坏',
        plan_data: {} as NarrationPlan['plan_data'],
      }),
    );
    expect(card.hook).toBe('');
    expect(card.pickable).toBe(false);
    expect(card.gate).toBe('方案数据损坏');
  });
});

describe('批量选择三态', () => {
  it('候选为空按未选，不显示成全选', () => {
    expect(selectionStateOf([], [])).toBe('none');
    expect(selectionStateOf(['x'], [])).toBe('none');
  });

  it('按候选集合判定 none/some/all，忽略候选外的已选 id', () => {
    const candidates = ['a', 'b', 'c'];
    expect(selectionStateOf([], candidates)).toBe('none');
    expect(selectionStateOf(['a'], candidates)).toBe('some');
    expect(selectionStateOf(['a', 'b', 'c', 'ghost'], candidates)).toBe('all');
  });
});

describe('按解说模式分组', () => {
  function modePlan(id: string, narration_mode: NarrationPlan['narration_mode'], over: Partial<NarrationPlan> = {}) {
    return plan({ id, narration_mode, ...over });
  }

  it('按给定模式顺序排列，未知模式垫后并保持首次出现顺序', () => {
    const groups = groupPlansByMode(
      [
        modePlan('u1', 'inner_monologue'),
        modePlan('c1', 'cross_narration'),
        modePlan('u2', 'dual_host_chat'),
        modePlan('f1', 'full_narration'),
      ],
      ['full_narration', 'cross_narration'],
    );
    expect(groups.map((g) => g.mode)).toEqual([
      'full_narration',
      'cross_narration',
      'inner_monologue',
      'dual_host_chat',
    ]);
    expect(at(groups, 1).plans.map((p) => p.id)).toEqual(['c1']);
  });

  it('selectableIds 排除过不了门禁的方案，issueCount 只数文案体检结论', () => {
    const groups = groupPlansByMode([
      modePlan('ok', 'cross_narration', { status: 'ready' }),
      modePlan('blocked', 'cross_narration', { status: 'ready', block_reason: '数据损坏' }),
      modePlan('copy-issue', 'cross_narration', {
        status: 'ready',
        defects: [
          {
            target: 'copy',
            rule_id: 'COPY_SENTENCE_LENGTH',
            layer: 'copy',
            severity: 'soft',
            location: 'n0',
            message: '句子太长',
            fix_hint: '',
            needs_human: true,
          },
        ],
      }),
      modePlan('script-issue', 'cross_narration', {
        status: 'ready',
        defects: [
          {
            target: 'script',
            rule_id: 'SCRIPT_GAP',
            layer: 'script',
            severity: 'hard',
            location: 'n0',
            message: '取材窗口接不上',
            fix_hint: '',
            needs_human: false,
          },
        ],
      }),
    ]);
    expect(groups).toHaveLength(1);
    const only = at(groups, 0);
    expect(only.selectableIds).toEqual(['ok', 'copy-issue', 'script-issue']);
    expect(only.issueCount).toBe(1);
  });
});

describe('质量门三色分级', () => {
  const defect = (over: Record<string, unknown> = {}) => ({
    target: 'quality' as const,
    rule_id: 'quality_hook_failed',
    reason_code: 'quality_hook_failed',
    layer: 'quality',
    severity: 'hard' as const,
    dimension: 'Q1' as const,
    quality_level: 'L1' as const,
    message: '开场是问候/自介，前 3 秒留不住人',
    fix_hint: '第一句直接抛冲突',
    location: 'timeline[0]',
    evidence: ['hook_power=5'],
    ...over,
  });

  it('质量未达标：橙色分级、不可勾选但可强制导出，问题单带维度证据改法', () => {
    const view = planCardView(plan({ status: 'needs_review', defects: [defect()] }));
    expect(view.grade).toBe('quality');
    expect(view.qualityState).toBe('fail');
    expect(view.qualityLabel).toBe('质量未达标');
    expect(view.pickable).toBe(false);
    expect(view.forceable).toBe(true);
    expect(view.gate).toContain('质量未达标');
    expect(view.gate).toContain('强制导出');
    expect(view.qualityIssues).toHaveLength(1);
    expect(view.qualityIssues[0]?.dimensionLabel).toBe('开场钩子');
    expect(view.qualityIssues[0]?.evidence).toEqual(['hook_power=5']);
    expect(view.qualityIssues[0]?.fix).toBe('第一句直接抛冲突');
  });

  it('质检未测：与未达标分开标注，同样需人工确认', () => {
    const view = planCardView(
      plan({
        status: 'needs_review',
        defects: [defect({ rule_id: 'quality_hook_untested' })],
      }),
    );
    expect(view.qualityState).toBe('untested');
    expect(view.qualityLabel).toBe('质检未测');
    expect(view.forceable).toBe(true);
  });

  it('评分服务暂不可用单独出现时不拦截勾选，只保留劝告级问题说明', () => {
    const unavailable = defect({
      rule_id: 'quality_score_unavailable',
      reason_code: 'quality_score_unavailable',
      message: '方案评分调用失败（限流/超时/网络）——质量未验证，可照常出片',
      fix_hint: '等模型服务恢复后重试评分即可',
    });
    const p = plan({ status: 'needs_review', defects: [unavailable] });
    const view = planCardView(p);

    expect(view.qualityState).toBe('untested');
    expect(view.qualityLabel).toBe('评分暂不可用');
    expect(view.grade).toBe('advisory');
    expect(view.pickable).toBe(true);
    expect(view.forceable).toBe(false);
    expect(view.gate).toBe('');
    expect(view.qualityIssues[0]?.rule).toBe('评分服务暂不可用');
    expect(quickCutCandidateIds([p])).toEqual(['p1']);
  });

  it('评分缺失叠加真实质量失败时仍按质量门拦截', () => {
    const view = planCardView(
      plan({
        status: 'needs_review',
        defects: [
          defect({ rule_id: 'quality_score_unavailable', reason_code: 'quality_score_unavailable' }),
          defect(),
        ],
      }),
    );

    expect(view.qualityState).toBe('fail');
    expect(view.qualityLabel).toBe('质量未达标');
    expect(view.grade).toBe('quality');
    expect(view.pickable).toBe(false);
    expect(view.forceable).toBe(true);
    expect(view.gate).toContain('强制导出');
  });

  it('评分缺失叠加其他未测项时不按“仅评分缺失”放行', () => {
    const view = planCardView(
      plan({
        status: 'needs_review',
        defects: [
          defect({ rule_id: 'quality_score_unavailable', reason_code: 'quality_score_unavailable' }),
          defect({ rule_id: 'quality_retell_untested', reason_code: 'quality_retell_untested' }),
        ],
      }),
    );

    expect(view.qualityState).toBe('untested');
    expect(view.pickable).toBe(false);
    expect(view.forceable).toBe(true);
    expect(view.gate).toContain('质检未测');
  });

  it('只有 L2 建议时保持可勾选，归为劝告级', () => {
    const view = planCardView(
      plan({
        status: 'ready',
        defects: [defect({ rule_id: 'MODE_ORDER_INVERTED', quality_level: 'L2', severity: 'soft' })],
      }),
    );
    expect(view.qualityState).toBe('pass');
    expect(view.pickable).toBe(true);
    expect(view.forceable).toBe(false);
    expect(view.grade).toBe('advisory');
  });

  it('硬伤阻断：红色分级，不可勾选也不可强制导出', () => {
    const view = planCardView(plan({ status: 'draft', block_reason: '空时间轴' }));
    expect(view.grade).toBe('blocked');
    expect(view.pickable).toBe(false);
    expect(view.forceable).toBe(false);
  });

  it('一键出片候选排除质量未达标方案', () => {
    const ids = quickCutCandidateIds([
      plan({ id: 'ok', status: 'ready' }),
      plan({ id: 'held', status: 'needs_review', defects: [defect()] }),
    ]);
    expect(ids).toEqual(['ok']);
  });
});


describe('有效增量自检视图', () => {
  it('旧方案/缺省显示未检测', () => {
    const view = planCardView(plan({}));
    expect(view.increment.status).toBe('none');
    expect(view.increment.label).toBe('有效增量 · 未检测');
  });

  it('通过报告展示主观点与指标；待加强报告展示问题单', () => {
    const ok = planCardView(plan({
      increment: {
        level: 'advisory',
        status: 'ok',
        thesis: '她要的是一句认错',
        metrics: {
          increment_units: 2,
          increment_ratio: 0.25,
          viewpoint_clarity: 4,
          ungrounded_external_claims: 0,
        },
        issues: [],
        rewrite_hints: [],
      },
    }));
    expect(ok.increment.label).toBe('有效增量 · 通过');
    expect(ok.increment.metricsLine).toContain('增量句 2');
    expect(ok.increment.metricsLine).toContain('观点 4/5');
    const warn = planCardView(plan({
      increment: {
        level: 'advisory',
        status: 'warn',
        thesis: '',
        metrics: { increment_units: 0, increment_ratio: 0, viewpoint_clarity: 1, ungrounded_external_claims: 1 },
        issues: [{ rule: 'increment.low_units', location: '全篇', evidence: '', impact: '几乎全是复述', fix: '补一句分析' }],
        rewrite_hints: ['补一句分析'],
      },
    }));
    expect(warn.increment.label).toBe('有效增量 · 待加强');
    expect(warn.increment.issues[0]?.impact).toBe('几乎全是复述');
    expect(warn.increment.hints).toEqual(['补一句分析']);
  });

  it('对白驱动模式把 advisory 观点占比报告折叠为桥接模式视图', () => {
    const card = planCardView(plan({
      narration_mode: 'dialogue_narration',
      increment: {
        level: 'advisory',
        status: 'warn',
        thesis: '',
        metrics: { increment_units: 0, increment_ratio: 0, viewpoint_clarity: 1 },
        issues: [{
          rule: 'increment.low_units',
          location: '全篇',
          evidence: '',
          impact: '几乎全是复述',
          fix: '补观点',
        }],
        rewrite_hints: ['补观点'],
      },
    }));

    expect(card.increment.status).toBe('dialogue');
    expect(card.increment.label).toBe('对白驱动 · 旁白桥接模式');
    expect(card.increment.issues).toEqual([]);
  });

  it('对白模式的 strict 失败仍保留阻断视图', () => {
    const card = planCardView(plan({
      narration_mode: 'dual_host_chat',
      increment: {
        level: 'strict',
        status: 'fail',
        thesis: '',
        metrics: { increment_units: 0, increment_ratio: 0, viewpoint_clarity: 1 },
        issues: [{
          rule: 'increment.low_units',
          location: '全篇',
          evidence: '',
          impact: '几乎全是复述',
          fix: '补观点',
        }],
        rewrite_hints: ['补观点'],
      },
    }));

    expect(card.increment.status).toBe('fail');
    expect(card.increment.issues).toHaveLength(1);
  });
});
