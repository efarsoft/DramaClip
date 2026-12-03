// @vitest-environment jsdom
/** 卡面主操作按钮：真按钮、拦 bubbling、禁用不触发——三类卡共用一套语义。 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { CardActionButton } from '../CardActionButton';

afterEach(() => {
  cleanup();
});

it('是原生 button：Tab 可达，点击只走卡面主动作，不冒泡到整卡', () => {
  const inside = vi.fn();
  const outside = vi.fn();
  render(
    <div onClick={outside}>
      <CardActionButton ariaLabel="打开剧《测试》" onClick={inside}>
        测试
      </CardActionButton>
    </div>,
  );
  const button = screen.getByRole('button', { name: '打开剧《测试》' });
  expect(button.tagName).toBe('BUTTON');
  fireEvent.click(button);
  expect(inside).toHaveBeenCalledTimes(1);
  expect(outside).not.toHaveBeenCalled();
});

it('禁用时不可点，也不冒充可用按钮', () => {
  const onClick = vi.fn();
  render(
    <CardActionButton ariaLabel="不可选方案" onClick={onClick} disabled>
      方案
    </CardActionButton>,
  );
  const button = screen.getByRole('button', { name: '不可选方案' });
  expect(button.hasAttribute('disabled')).toBe(true);
  fireEvent.click(button);
  expect(onClick).not.toHaveBeenCalled();
});
