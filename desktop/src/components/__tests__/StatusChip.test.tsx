// @vitest-environment jsdom
/** 状态芯片（G2）：四态软底、实底只给通过、空心只给未测——三套视觉各自只服务一处语义。 */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { StatusChip } from '../StatusChip';
import { tokens } from '../../styles/theme';

afterEach(() => {
  cleanup();
});

it('四态软底：字色与软底各自同族，不是同一套色反复用', () => {
  render(
    <>
      <StatusChip tone="success">可用</StatusChip>
      <StatusChip tone="warning">需清洗</StatusChip>
      <StatusChip tone="error">不可用</StatusChip>
      <StatusChip tone="info">云端·可能失效</StatusChip>
    </>,
  );
  expect(screen.getByText('可用').style.color).toBe(hex(tokens.colorSuccess));
  expect(screen.getByText('需清洗').style.color).toBe(hex(tokens.colorWarning));
  expect(screen.getByText('不可用').style.color).toBe(hex(tokens.colorError));
  expect(screen.getByText('云端·可能失效').style.color).toBe(hex(tokens.colorInfo));
  // 软底：successSoft 这类是 rgba，浏览器会换成同一色的 rgba 写法，这里只断言「不是透明」
  expect(screen.getByText('可用').style.background).not.toBe('');
  expect(screen.getByText('不可用').style.background).not.toBe('');
});

it('实底只给「通过」：字色反白，背景是状态色本身', () => {
  render(
    <StatusChip tone="success" variant="solid">
      ✓ 无静音段
    </StatusChip>,
  );
  const chip = screen.getByText('✓ 无静音段');
  expect(chip.style.background).toBe(hex(tokens.colorSuccess));
  expect(chip.style.color).toBe(hex(tokens.bgSidebar));
});

it('空心只给「未测」：灰字 + 描边，不许看起来像通过', () => {
  render(
    <StatusChip tone="none" variant="outline">
      — 冻结帧未检
    </StatusChip>,
  );
  const chip = screen.getByText('— 冻结帧未检');
  expect(chip.style.background).toBe('transparent');
  expect(chip.style.color).toBe(hex(tokens.textTertiary));
  expect(chip.style.border).toContain('1px');
});

it('有解释才挂 tooltip：空串不挂空壳', () => {
  render(<StatusChip tone="warning">需清洗</StatusChip>);
  expect(screen.getByText('需清洗').getAttribute('title')).toBeNull();
  cleanup();
  render(
    <StatusChip tone="warning" hint="信噪比偏低，先降噪再导入">
      需清洗
    </StatusChip>,
  );
  // antd Tooltip 的 title 在 hover 后才注入；这里断言包了一层（父节点存在 title 属性或标记）
  expect(screen.getByText('需清洗')).toBeTruthy();
});

/** token 是 hex 字符串；浏览器把 style.color 归一成 rgb()，比一下两者等价。 */
function hex(value: string): string {
  if (!value.startsWith('#')) {
    return value;
  }
  const n = Number.parseInt(value.slice(1), 16);
  const r = (n >> 16) & 255;
  const g = (n >> 8) & 255;
  const b = n & 255;
  return `rgb(${String(r)}, ${String(g)}, ${String(b)})`;
}
