/**
 * 失败原因 → 下一步的落点。这是「读得懂但不知道去哪」的那一段：出片失败原文只
 * 有一句话，用户（尤其新用户）读完就流失了。判据是后端文案的稳定标记，所以两边
 * 必须同源：Python 侧 service/dramaclip/infra/runtime_copy.py 的 MISSING_RUNTIME_MARK。
 */
import { describe, expect, it } from 'vitest';
import { RUNTIME_MARK, dominantFailure, failureHeadline, failureRoute } from '../jobFailure';

const TTS_ERROR =
  '旁白 intro-1 合成失败（engine=indextts2）：RuntimeError: 本地运行环境不可用（IndexTTS · 隔离 Python 3.11.16）：隔离环境的解释器不在：D:/x/python.exe。下一步：到「引擎中心 · 运行环境」页点「修复运行环境」——按已有依赖重跑一遍，已装的轮子不会重下；或者先把配音引擎临时换成免安装的 Edge / Kokoro，把这一条出完再修。';

const ASR_ERROR =
  '本地运行环境不可用（本地转写）：隔离环境的解释器不在：D:/x/python.exe。下一步：到「引擎中心 · 运行环境」页点「修复运行环境」；或者先把识别引擎切到云端。';

describe('failureRoute：认得出就给人话入口，认不出就什么都不加', () => {
  it('配音侧失败 → 去统一运行环境页', () => {
    expect(failureRoute(TTS_ERROR)).toEqual({ tab: 'runtime', label: '去运行环境修复' });
  });

  it('识别侧失败 → 去统一运行环境页', () => {
    expect(failureRoute(ASR_ERROR)).toEqual({ tab: 'runtime', label: '去运行环境修复' });
  });

  it('别的原因不给假按钮', () => {
    expect(failureRoute('素材读取失败：ffmpeg 找不到音频流')).toBeNull();
    expect(failureRoute('')).toBeNull();
  });

  it('标记与后端同源（改一处必须改两处，这条测试就是那道闸）', () => {
    expect(RUNTIME_MARK).toBe('本地运行环境不可用');
  });
});

describe('dominantFailure：把「六条全红」收成一句人话', () => {
  it('同一原因的两条以上 → 给归并结果与修法', () => {
    const group = dominantFailure([TTS_ERROR, TTS_ERROR]);
    expect(group?.count).toBe(2);
    expect(group?.route?.tab).toBe('runtime');
    // 标题是一句能放进横幅的人话，不是整段异常串
    expect(group?.headline).toBe('本地运行环境不可用（IndexTTS · 隔离 Python 3.11.16）');
  });

  it('只有一条失败不归并（单行自己就够，再叠一句是噪音）', () => {
    expect(dominantFailure([TTS_ERROR])).toBeNull();
    expect(dominantFailure([])).toBeNull();
  });

  it('原因各不相同时不给归并结论', () => {
    expect(dominantFailure(['模型文件损坏', '磁盘已满'])).toBeNull();
  });

  it('取条数最多的那一组，不是第一条', () => {
    const group = dominantFailure(['磁盘已满', ASR_ERROR, ASR_ERROR, ASR_ERROR]);
    expect(group?.count).toBe(3);
  });

  it('首句为空也不吞掉失败（空串照样是一条账）', () => {
    expect(failureHeadline('')).toBe('服务端未给出原因');
    expect(dominantFailure(['', ''])).toEqual({
      headline: '服务端未给出原因',
      count: 2,
      route: null,
    });
  });
});

describe('旧版 TTS 预检措辞（2026-12 真机导出账）', () => {
  const LEGACY =
    '导出失败：旁白 long2-intro 合成失败（engine=indextts2）：RuntimeError: IndexTTS 运行环境未就绪：需要隔离 Python 3.11 venv（引擎页「安装运行环境」）。';

  it('只做识别与归并，不再路由到已退役的 Python/IndexTTS 修复页', () => {
    // TTS 工厂已切到 edge/audio.cpp，runtime 页不再提供该 venv 修复；给入口是死路。
    expect(failureRoute(LEGACY)).toBeNull();
  });

  it('短标题去掉旁白段 id 与操作指引括号，保留引擎与根因', () => {
    expect(failureHeadline(LEGACY)).toBe(
      'IndexTTS 运行环境未就绪：需要隔离 Python 3.11 venv',
    );
  });

  it('不同旁白段的同一环境缺失聚合成一条，但聚合组不带修复路由', () => {
    const other = LEGACY.replace('long2-intro', 'dual-1');
    const group = dominantFailure([LEGACY, other]);
    expect(group?.count).toBe(2);
    expect(group?.headline).toBe('IndexTTS 运行环境未就绪：需要隔离 Python 3.11 venv');
    expect(group?.route).toBeNull();
  });
});
