// @vitest-environment node
import { describe, expect, it } from 'vitest';
import { createLineDecoder, LineBufferOverflowError } from './ndjson';

describe('createLineDecoder', () => {
  it('单条完整行', () => {
    const decode = createLineDecoder();
    expect(decode('{"a":1}\n')).toEqual(['{"a":1}']);
  });

  it('跨块半行拼接', () => {
    const decode = createLineDecoder();
    expect(decode('{"js')).toEqual([]);
    expect(decode('onrpc":"2.0"}\n')).toEqual(['{"jsonrpc":"2.0"}']);
  });

  it('单块多行', () => {
    const decode = createLineDecoder();
    expect(decode('{"a":1}\n{"b":2}\n{"c":3}\n')).toEqual(['{"a":1}', '{"b":2}', '{"c":3}']);
  });

  it('空行跳过并保留尾部半行', () => {
    const decode = createLineDecoder();
    expect(decode('{"a":1}\n\n{"b":2}\n{"part')).toEqual(['{"a":1}', '{"b":2}']);
    expect(decode('ial":true}\n')).toEqual(['{"partial":true}']);
  });

  it('未完成行超上限即抛（回归钉：旧实现无上限，半帧洪水可无限撑大内存）', () => {
    const decode = createLineDecoder(16);
    expect(() => decode('x'.repeat(17))).toThrow(LineBufferOverflowError);
  });

  it('溢出后状态清零：后续小块不再吃历史记账', () => {
    const decode = createLineDecoder(16);
    expect(() => decode('x'.repeat(17))).toThrow(LineBufferOverflowError);
    expect(decode('{"a":1}\n')).toEqual(['{"a":1}']);
  });

  it('跨块累积记账：单块都不超，累计超仍抛', () => {
    const decode = createLineDecoder(16);
    expect(decode('a'.repeat(10))).toEqual([]);
    expect(() => decode('b'.repeat(7))).toThrow(LineBufferOverflowError);
  });

  it('字节判定而非字符判定：中文每字 3 字节', () => {
    const decode = createLineDecoder(16);
    expect(() => decode('中'.repeat(6))).toThrow(LineBufferOverflowError); // 6 字符 = 18 字节
  });

  it('整行恰好等于上限放行，多一字节抛', () => {
    const decode = createLineDecoder(16);
    expect(decode(`${'x'.repeat(15)}\n`)).toEqual(['x'.repeat(15)]);
    expect(() => decode(`${'y'.repeat(16)}\n`)).toThrow(LineBufferOverflowError);
  });
});
