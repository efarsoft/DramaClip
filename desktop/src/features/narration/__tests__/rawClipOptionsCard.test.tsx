// @vitest-environment jsdom
/** 纯原片取材卡：自定义时长必须能真正进入并编辑，不能因草稿值撞预设而跳回快捷档。 */
import { useState, type ReactElement } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { RawClipOptionsCard } from '../RawClipOptionsCard';
import {
  CUSTOM_DURATION_DEFAULT_S,
  DEFAULT_RAW_CLIP_OPTIONS,
  type RawClipGeneration,
} from '../rawClipOptions';

class NoResizeObserver {
  observe(): void {
    // 尺寸观察交给真浏览器
  }

  unobserve(): void {
    // 同上
  }

  disconnect(): void {
    // 同上
  }
}

function Harness({
  initial = DEFAULT_RAW_CLIP_OPTIONS,
  onChange,
}: {
  initial?: RawClipGeneration;
  onChange?: (next: RawClipGeneration) => void;
}): ReactElement {
  const [value, setValue] = useState<RawClipGeneration>(initial);
  return (
    <RawClipOptionsCard
      value={value}
      onChange={(next) => {
        onChange?.(next);
        setValue(next);
      }}
    />
  );
}

async function pickDuration(label: string): Promise<void> {
  const combobox = screen.getByLabelText('目标时长');
  fireEvent.mouseDown(combobox.parentElement ?? combobox);
  const option = await screen.findByText(label, {
    selector: '.ant-select-item-option-content',
  });
  fireEvent.click(option);
}

beforeEach(() => {
  globalThis.ResizeObserver = NoResizeObserver;
});

afterEach(() => {
  cleanup();
});

describe('RawClipOptionsCard 自定义时长', () => {
  it('选「自定义」后出现秒数输入框，并写入预设之外的草稿值', async () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);

    await pickDuration('自定义');

    const input = await screen.findByLabelText('自定义目标秒数');
    expect(input).toBeTruthy();
    expect((input as HTMLInputElement).value).toBe(String(CUSTOM_DURATION_DEFAULT_S));
    expect(onChange).toHaveBeenLastCalledWith(
      expect.objectContaining({ targetDurationS: CUSTOM_DURATION_DEFAULT_S }),
    );
  });

  it('在自定义输入框改秒数会回传取整后的数值', async () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);

    await pickDuration('自定义');
    const input = await screen.findByLabelText('自定义目标秒数');
    fireEvent.change(input, { target: { value: '75' } });

    expect(onChange).toHaveBeenLastCalledWith(
      expect.objectContaining({ targetDurationS: 75 }),
    );
  });

  it('选预设档不显示自定义输入框，并回传该档秒数', async () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);

    await pickDuration('约 1 分钟');

    expect(screen.queryByLabelText('自定义目标秒数')).toBeNull();
    expect(onChange).toHaveBeenLastCalledWith(
      expect.objectContaining({ targetDurationS: 60 }),
    );
  });

  it('外部读回的非预设秒数直接呈现为自定义输入框', () => {
    render(
      <Harness
        initial={{ ...DEFAULT_RAW_CLIP_OPTIONS, targetDurationS: 45 }}
      />,
    );

    const input = screen.getByLabelText('自定义目标秒数');
    expect((input as HTMLInputElement).value).toBe('45');
  });
});
