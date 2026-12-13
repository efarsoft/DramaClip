// @vitest-environment jsdom
/** 内容骨架（G2）：首载占位是灰块，不是整块转圈；不动效、不引第二套 keyframes。 */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { SkeletonLines } from '../SkeletonLines';
import { tokens } from '../../styles/theme';

afterEach(() => {
  cleanup();
});

it('默认三行，最后一行收窄——看起来像「还有下文」，不是一整块灰', () => {
  const { container } = render(<SkeletonLines />);
  const bars = container.querySelectorAll('span');
  expect(bars).toHaveLength(3);
  expect(bars[0]?.style.width).toBe('100%');
  expect(bars[2]?.style.width).toBe('60%');
  expect(bars[0]?.style.background).toBe(hex(tokens.bgElevated));
});

it('对读屏是「正在忙」的区域，不朗读占位块', () => {
  render(<SkeletonLines rows={2} />);
  const region = screen.getByRole('status');
  expect(region.getAttribute('aria-busy')).toBe('true');
  expect(region.querySelectorAll('[aria-hidden="true"]')).toHaveLength(2);
});

function hex(value: string): string {
  const n = Number.parseInt(value.slice(1), 16);
  return `rgb(${String((n >> 16) & 255)}, ${String((n >> 8) & 255)}, ${String(n & 255)})`;
}
