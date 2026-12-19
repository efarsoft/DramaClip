/** 全局顶栏：面包屑、剧搜索（Ctrl K）与窗口控制（frame:false 配套）。
 *  在跑作业的唯一全局入口是底部状态栏任务段（覆盖全部作业类型），这里不再放渲染胶囊。 */
import { useEffect, useRef, useState, type ReactElement, type ReactNode } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { BorderOutlined, CloseOutlined, MinusOutlined, SearchOutlined } from '@ant-design/icons';
import { isNavActive, NAV_ITEMS } from '../../app/navItems';
import { dramaEntryPath } from '../../app/routes';
import { projectApi, windowControl } from '../../services/client';
import { rememberDrama } from '../../stores/lastDrama';

interface ProjectOption {
  readonly id: string;
  readonly name: string;
}

export function TitleBar(): ReactElement {
  const location = useLocation();
  return (
    <header className="dc-topbar">
      <Breadcrumb pathname={location.pathname} />
      <ProjectSearch />
      <WindowButtons />
    </header>
  );
}

function Breadcrumb({ pathname }: { pathname: string }): ReactElement {
  const activeItem = NAV_ITEMS.find((item) => isNavActive(item, pathname));
  const dramaId = pathname.startsWith('/drama/') ? pathname.split('/')[2] ?? '' : '';

  // 剧内剧名由剧头唯一承载；顶栏只保留「剧库」列表回路，避免与剧头 h1 重复。
  if (dramaId !== '') {
    return (
      <div className="dc-crumb" aria-label="当前位置">
        <span className="dc-crumb-root">DramaClip</span>
        <span className="dc-crumb-sep">/</span>
        <Link to="/dramas">剧库</Link>
      </div>
    );
  }

  const current = activeItem?.label ?? '工作台';
  return (
    <div className="dc-crumb" aria-label="当前位置">
      <span className="dc-crumb-root">DramaClip</span>
      <span className="dc-crumb-sep">/</span>
      <strong title={current}>{current}</strong>
    </div>
  );
}

function ProjectSearch(): ReactElement {
  const navigate = useNavigate();
  const inputRef = useRef<HTMLInputElement>(null);
  const [keyword, setKeyword] = useState('');
  const [items, setItems] = useState<ProjectOption[]>([]);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    // 全局快捷键 Ctrl/Cmd+K 聚焦搜索框（设计稿顶栏 kbd 徽标指向的真实能力）。
    const onKeyDown = (event: KeyboardEvent): void => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        inputRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
    };
  }, []);

  useEffect(() => {
    if (!open) return;
    const lower = keyword.toLowerCase();
    void projectApi
      .list()
      .then((all) => {
        setItems(all.filter((p) => p.name.toLowerCase().includes(lower)).slice(0, 6));
      })
      .catch(() => {
        setItems([]);
      });
  }, [keyword, open]);

  const pick = (picked: ProjectOption): void => {
    rememberDrama(picked.id, picked.name);
    setKeyword('');
    setOpen(false);
    void navigate(dramaEntryPath(picked.id));
  };

  return (
    <label className="dc-top-search">
      <SearchOutlined />
      <input
        ref={inputRef}
        value={keyword}
        aria-label="搜索剧并跳转"
        placeholder="搜索剧并跳转…"
        onChange={(event) => {
          setKeyword(event.target.value);
        }}
        onFocus={() => {
          setOpen(true);
        }}
        onBlur={() => {
          window.setTimeout(() => {
            setOpen(false);
          }, 150);
        }}
      />
      <kbd className="dc-search-kbd">Ctrl K</kbd>
      {open && items.length > 0 && (
        <div className="dc-search-results" aria-label="剧搜索结果">
          {items.map((item) => (
            <button
              key={item.id}
              type="button"
              className="dc-search-result"
              onMouseDown={(event) => {
                event.preventDefault();
                pick(item);
              }}
            >
              {item.name}
            </button>
          ))}
        </div>
      )}
    </label>
  );
}

function WindowButtons(): ReactElement {
  const make = (
    label: ReactNode,
    action: 'minimize' | 'maximize-toggle' | 'close',
    close = false,
  ): React.ReactElement => (
    <button
      type="button"
      className={`dc-win-btn${close ? ' dc-close' : ''}`}
      aria-label={action === 'close' ? '关闭窗口' : action === 'minimize' ? '最小化' : '最大化或还原'}
      onClick={() => {
        void windowControl(action);
      }}
    >
      {label}
    </button>
  );

  return (
    <div className="dc-top-actions">
      <div className="dc-win-controls">
        {make(<MinusOutlined />, 'minimize')}
        {make(<BorderOutlined />, 'maximize-toggle')}
        {make(<CloseOutlined />, 'close', true)}
      </div>
    </div>
  );
}
