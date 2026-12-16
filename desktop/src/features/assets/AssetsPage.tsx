/** 资源库：可复用的内容资产（音色 / BGM），与引擎中心分工。
 *
 * 引擎中心只回答“用哪个引擎、模型装没装”；资源库回答“有哪些嗓子、哪些曲子”。
 * 项目内选音色/选 BGM 仍读同一份服务端数据，这里不建第二份资产真相。
 */
import { AudioOutlined, PlayCircleOutlined } from '@ant-design/icons';
import { useEffect, useState, type ReactElement } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { PageHeader, PageShell } from '../../components/layout/PageKit';
import { settingsApi } from '../../services/client';
import { mixins } from '../../styles/mixins';
import { tokens } from '../../styles/theme';
import { useVoiceLibrary } from '../voices/useVoiceLibrary';
import { VoiceLibrarySection } from '../voices/VoiceLibrarySection';
import { BgmLibrary } from './BgmLibrary';

type AssetTabKey = 'voices' | 'bgm';

const TABS: readonly { key: AssetTabKey; label: string; icon: typeof AudioOutlined }[] = [
  { key: 'voices', label: '音色库', icon: AudioOutlined },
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
        desc="音色与配乐是可复用内容资产；引擎、模型和运行环境请去引擎中心管理"
      />
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: '216px minmax(0,1fr)',
          gap: tokens.spaceLg,
          alignItems: 'start',
        }}
      >
        <AssetTabNav tab={tab} onPick={(key) => { void navigate(`/assets/${key}`); }} />
        {tab === 'voices' ? <VoicesTab /> : <BgmLibrary />}
      </div>
    </PageShell>
  );
}

function VoicesTab(): ReactElement {
  const library = useVoiceLibrary();
  const [engine, setEngine] = useState('indextts2');
  useEffect(() => {
    void settingsApi.get().then((values) => {
      setEngine(values['tts.engine'] ?? 'indextts2');
    }).catch(() => undefined);
  }, []);
  return <VoiceLibrarySection library={library} engine={engine} />;
}

function AssetTabNav({
  tab,
  onPick,
}: {
  tab: AssetTabKey;
  onPick: (key: AssetTabKey) => void;
}): ReactElement {
  return (
    <nav
      style={{
        background: tokens.bgContainer,
        border: `1px solid ${tokens.borderSecondary}`,
        borderRadius: tokens.radiusCard,
        padding: tokens.spaceSm,
      }}
    >
      {TABS.map((item) => {
        const active = item.key === tab;
        const Icon = item.icon;
        return (
          <button
            key={item.key}
            type="button"
            onClick={() => { onPick(item.key); }}
            style={{
              ...mixins.listRow({ active }),
              width: '100%',
              border: 'none',
              borderRadius: tokens.radiusControl,
              color: active ? tokens.colorPrimary : tokens.textSecondary,
              fontSize: tokens.text.body.size,
              lineHeight: tokens.text.body.leading,
              fontWeight: active ? tokens.text.body.weightActive : tokens.text.body.weight,
              cursor: 'pointer',
            }}
          >
            <Icon style={{ fontSize: tokens.glyph.iconMd }} />
            {item.label}
          </button>
        );
      })}
      <div
        style={{
          padding: `${tokens.spaceSm} ${tokens.spaceMd}`,
          fontSize: tokens.text.badge.size,
          lineHeight: tokens.text.badge.leading,
          color: tokens.textTertiary,
        }}
      >
        项目内直接选用，不重复导入
      </div>
    </nav>
  );
}

function tabFromPath(pathname: string): AssetTabKey {
  return /\/assets\/bgm\/?$/.test(pathname) ? 'bgm' : 'voices';
}
