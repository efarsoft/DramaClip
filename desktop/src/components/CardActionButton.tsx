/** 卡面主操作按钮：整卡点击仍是鼠标便利，键盘用户从标题/主标签进入。
 *
 * 不把整卡改成 role="button"：卡内还有勾选、菜单、重掷等按钮，嵌套可交互元素
 * 在屏幕阅读器里会变成一坨。这里只把“打开/选中这张卡”的主语义落到一个真按钮上，
 * 点击拦 bubbling，避免和卡面 onClick 重复触发。
 */
import type { CSSProperties, ReactElement, ReactNode } from 'react';

export function CardActionButton({
  ariaLabel,
  onClick,
  children,
  style,
  disabled = false,
  title,
}: {
  ariaLabel: string;
  onClick: () => void;
  children: ReactNode;
  style?: CSSProperties;
  disabled?: boolean;
  title?: string;
}): ReactElement {
  return (
    <button
      type="button"
      aria-label={ariaLabel}
      title={title}
      disabled={disabled}
      onClick={(event) => {
        event.stopPropagation();
        onClick();
      }}
      style={{
        appearance: 'none',
        background: 'none',
        border: 0,
        padding: 0,
        margin: 0,
        font: 'inherit',
        color: 'inherit',
        textAlign: 'left',
        cursor: disabled ? 'not-allowed' : 'pointer',
        minWidth: 0,
        maxWidth: '100%',
        ...style,
      }}
    >
      {children}
    </button>
  );
}
