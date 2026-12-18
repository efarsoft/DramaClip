/** 资源库：可复用的内容资产（声音 / BGM），与引擎中心分工。
 *
 *  引擎中心只回答“用哪个引擎、模型装没装”；资源库回答“有哪些嗓子、哪些曲子”。
 *  页内用顶部下划线 Tabs 在声音库 / BGM 曲库间切换，并与 `/assets/:tab` 路由同步。
 *  项目内选音色/选 BGM 仍读同一份服务端数据，这里不建第二份资产真相。
 */
import { AudioOutlined, PlayCircleOutlined } from '@ant-design/icons';
import { useEffect, useState, type ReactElement } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { PageHeader, PageShell } from '../../components/layout/PageKit';
import { settingsApi } from '../../services/client';
import { tokens } from '../../styles/theme';
import { useVoiceLibrary } from '../voices/useVoiceLibrary';
import { VoiceLibrarySection } from '../voices/VoiceLibrarySection';
import { BgmLibrary } from './BgmLibrary';

type AssetTabKey = 'voices' | 'bgm';

const TABS: readonly { key: AssetTabKey; label: string; icon: typeof AudioOutlined }[] = [
  { key: 'voices', label: '声音库', icon: AudioOutlined },
  { key: 'bgm', label: 'BGM 曲库', icon: PlayCircleOutlined },
];

export function AssetsPage(): ReactElement {
  const navigate = useNavigate();
  const location = useLocation();
  const tab = tabFromPath(location.pathname);
  return (
    <PageShell>
      <PageHeader
        title="资源库"
        desc="声音与配乐是可复用的内容资产；引擎、模型与运行环境请在「引擎」中管理。"
      />
      <AssetTabs
        tab={tab}
        onPick={(key) => {
          void navigate(`/assets/${key}`);
        }}
      />
      {tab === 'voices' ? <VoicesTab /> : <BgmLibrary />}
    </PageShell>
  );
}

function VoicesTab(): ReactElement {
  const library = useVoiceLibrary();
  const [engine, setEngine] = useState('audiocpp');
  useEffect(() => {
    void settingsApi
      .get()
      .then((values) => {
        setEngine(values['tts.engine'] ?? 'audiocpp');
      })
      .catch(() => undefined);
  }, []);
  return <VoiceLibrarySection library={library} engine={engine} />;
}

/** 顶部下划线 Tabs：对照资源库原型，替代旧的左侧二级卡片导航。 */
function AssetTabs({ tab, onPick }: { tab: AssetTabKey; onPick: (key: AssetTabKey) => void }): ReactElement {
  return (
    <div
      style={{
        display: 'flex',
        gap: 4,
        marginBottom: tokens.spaceMd,
        borderBottom: `1px solid ${tokens.borderSecondary}`,
      }}
    >
      {TABS.map((item) => {
        const active = item.key === tab;
        const Icon = item.icon;
        return (
          <button
            key={item.key}
            type="button"
            aria-pressed={active}
            onClick={() => {
              onPick(item.key);
            }}
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: 8,
              padding: '10px 16px',
              marginBottom: -1,
              border: 'none',
              borderBottom: `2px solid ${active ? tokens.colorPrimary : 'transparent'}`,
              background: 'transparent',
              color: active ? tokens.colorPrimary : tokens.textTertiary,
              fontSize: tokens.text.body.size,
              fontWeight: 600,
              cursor: 'pointer',
            }}
          >
            <Icon style={{ fontSize: tokens.text.cardTitle.size }} />
            {item.label}
          </button>
        );
      })}
    </div>
  );
}

function tabFromPath(pathname: string): AssetTabKey {
  return /\/assets\/bgm\/?$/.test(pathname) ? 'bgm' : 'voices';
}
