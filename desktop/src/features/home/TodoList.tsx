/** 今日待办：每条 = 状态点 + 一行结论（有原因则再接一行原因）+ 右侧 ghost 动作（规格 §4.1、DSS §3.1/§4.3）。
 *
 * 与被它取代的 TodoCard 的区别不是样式：旧版用 AntD Alert，只能"通知"、点不动。
 * 本版每条必须带一个可执行动作——没有落点的状态不进待办（取舍见 todos.ts 顶部注释）。
 *
 * 2026-12 设计稿：面板常驻（不再空数组整块消失），底部 env-strip 一行给出
 * LLM/ASR/TTS 就绪度并链接引擎中心——取代原右栏的整块「环境就绪度」面板。
 *
 * 导航由 onNavigate 注入而不是在组件内 useNavigate：这样它能在 MemoryRouter 之外
 * 也被渲染测试，也让"点了跳哪"这条规则在 todos.ts 里可单测。
 */
import type { ReactElement } from 'react';
import { mixins } from '../../styles/mixins';
import { tokens } from '../../styles/theme';
import { HomePanel } from './HomePanel';
import type { TodoAction, TodoItem } from './todos';

const DOT_COLOR: Readonly<Record<TodoItem['severity'], string>> = {
  error: tokens.colorError,
  warning: tokens.colorWarning,
  info: tokens.colorInfo,
};

export function TodoList({
  items,
  envReady,
  onNavigate,
  onRestartService,
}: {
  items: readonly TodoItem[];
  /** null = 引擎账还没取到；false = 有待配置项。env-strip 只给一行，细节进引擎中心。 */
  envReady: boolean | null;
  onNavigate: (path: string) => void;
  onRestartService: () => void;
}): ReactElement {
  const envText = envReady === null
    ? '引擎就绪度待服务端汇总'
    : envReady
      ? 'LLM、ASR、TTS 均可用'
      : 'LLM、ASR 或 TTS 有待配置项';
  return (
    <HomePanel
      title="今日待办"
      subtitle="只放能立即执行的阻塞与进度"
      extra={<span className="dc-home-count-pill">{`${String(items.length)} 条`}</span>}
    >
      {items.length > 0 && (
        <div className="dc-todo-list">
          {items.map((item) => (
            <TodoRow key={item.key} item={item} onNavigate={onNavigate} onRestartService={onRestartService} />
          ))}
        </div>
      )}
      <div className="dc-env-strip">
        <span className="dc-env-dot" data-ok={envReady === null ? 'unknown' : envReady ? 'ok' : 'bad'} />
        <span>{envText}</span>
        <button
          type="button"
          className="dc-home-side-link"
          onClick={() => {
            onNavigate('/engines');
          }}
        >
          引擎中心
        </button>
      </div>
    </HomePanel>
  );
}

function TodoRow({
  item,
  onNavigate,
  onRestartService,
}: {
  item: TodoItem;
  onNavigate: (path: string) => void;
  onRestartService: () => void;
}): ReactElement {
  const detail = item.detail ?? '';
  return (
    <div
      className="dc-todo-row"
      style={{ ...mixins.listRow({ rows: detail === '' ? 1 : 2 }), padding: `0 ${tokens.spaceLg}` }}
    >
      <span data-testid="severity-dot" style={mixins.statusDot(DOT_COLOR[item.severity])} />
      <span style={{ display: 'flex', flexDirection: 'column', minWidth: 0, flex: 1 }}>
        <span
          title={item.text}
          style={{
            minWidth: 0,
            overflow: 'hidden',
            textOverflow: 'ellipsis',
            whiteSpace: 'nowrap',
            fontSize: tokens.text.body.size,
            lineHeight: tokens.text.body.leading,
            color: tokens.textPrimary,
          }}
        >
          {item.text}
        </span>
        {detail !== '' && <DetailLine detail={detail} color={DOT_COLOR[item.severity]} />}
      </span>
      {item.action && (
        <GhostAction action={item.action} onNavigate={onNavigate} onRestartService={onRestartService} />
      )}
    </div>
  );
}

/** 原因行（H3 §3.1）：详情原文常驻第二行、折行不截断——挂 title 等于没挂，账不在鼠标下面。
 *  颜色沿用本行的状态点，让「严重度」只有一条色通道。 */
function DetailLine({ detail, color }: { detail: string; color: string }): ReactElement {
  return (
    <span
      style={{
        fontSize: tokens.text.badge.size,
        lineHeight: tokens.text.badge.leading,
        color,
        overflowWrap: 'anywhere',
      }}
    >
      {detail}
    </span>
  );
}

/** ghost = 纯文字主色（DSS §3.1）。它不是按钮层级里的 secondary，所以不用 AntD
 *  Button——"每屏 primary 至多 1 个"这条规矩靠视觉权重就能守住，不必靠组件类型。 */
function GhostAction({
  action,
  onNavigate,
  onRestartService,
}: {
  action: TodoAction;
  onNavigate: (path: string) => void;
  onRestartService: () => void;
}): ReactElement {
  const click = (): void => {
    if (action.kind === 'navigate') onNavigate(action.path ?? '');
    else onRestartService();
  };
  return (
    <button
      type="button"
      onClick={click}
      style={{
        marginLeft: 'auto',
        flexShrink: 0,
        background: 'none',
        border: 'none',
        padding: 0,
        color: tokens.colorPrimary,
        fontSize: tokens.text.meta.size,
        lineHeight: tokens.text.meta.leading,
        cursor: 'pointer',
      }}
    >
      {action.label}
    </button>
  );
}
