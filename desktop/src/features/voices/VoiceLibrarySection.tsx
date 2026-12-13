/** 引擎页「音色库」分区（规格 05 §1）：一张卡一把嗓子，能听、能改名、能设旁白。
 *
 *  挂在配音页生效卡下方：换引擎与挑音色是同一件事的两半，分到两个页面等于让人自己
 *  记住「先去哪儿换引擎」。空态与错误态各自说话，不拿空列表冒充「没有音色」。
 */
import { AudioOutlined, ImportOutlined, PlusOutlined, ReloadOutlined } from '@ant-design/icons';
import { Button, Tooltip } from 'antd';
import { useState, type ReactElement } from 'react';
import { PageSection } from '../../components/layout/PageKit';
import { useUiStore } from '../../stores/ui';
import { SkeletonLines } from '../../components/SkeletonLines';
import { tokens } from '../../styles/theme';
import { VoiceCard } from './VoiceCard';
import type { VoiceLibrary } from './useVoiceLibrary';

export function VoiceLibrarySection({
  library,
  engine,
}: {
  library: VoiceLibrary;
  engine: string;
}): ReactElement {
  const projectId = useUiStore((state) => state.currentProjectId);
  const extracting = library.busy === 'extract';

  const extract = (): void => {
    if (projectId === null) return;
    void library.extract(projectId);
  };

  return (
    <PageSection
      title="音色库"
      extra={
        <span style={{ display: 'inline-flex', gap: tokens.spaceSm }}>
          <Button
            size="small"
            icon={<ReloadOutlined />}
            onClick={() => {
              void library.reload();
            }}
          >
            刷新
          </Button>
          <Tooltip title={projectId === null ? '先在剧库打开一部剧，才知道从哪部剧提取' : ''}>
            <Button
              size="small"
              icon={<PlusOutlined />}
              loading={extracting}
              disabled={projectId === null || library.busy !== ''}
              onClick={extract}
            >
              从本剧提取
            </Button>
          </Tooltip>
          <Button
            size="small"
            icon={<ImportOutlined />}
            loading={library.busy === 'import'}
            disabled={library.busy !== ''}
            onClick={() => {
              void library.importReference(engine);
            }}
          >
            导入参考音
          </Button>
        </span>
      }
    >
      <Body library={library} engine={engine} projectId={projectId} onExtract={extract} />
    </PageSection>
  );
}

function Body({
  library,
  engine,
  projectId,
  onExtract,
}: {
  library: VoiceLibrary;
  engine: string;
  projectId: string | null;
  onExtract: () => void;
}): ReactElement {
  const note = { fontSize: tokens.text.badge.size, color: tokens.textTertiary };
  const [renaming, setRenaming] = useState<string | null>(null);
  if (library.error !== '') {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
        <span style={{ ...note, color: tokens.colorWarning }}>音色库读不出来：{library.error}</span>
        <span>
          <Button
            size="small"
            onClick={() => {
              void library.reload();
            }}
          >
            重试
          </Button>
        </span>
      </div>
    );
  }
  if (library.items === null) {
    // 首载走骨架：整块 Spin 会在有卡/无卡之间闪一下，看起来像「刚才有、现在没了」
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
        <SkeletonLines rows={2} />
        <span style={note}>读取中…</span>
      </div>
    );
  }
  if (library.items.length === 0) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: tokens.spaceSm, padding: tokens.spaceLg }}>
        <AudioOutlined style={{ fontSize: tokens.glyph.empty, color: tokens.textTertiary }} />
        <span style={{ fontSize: tokens.text.body.size, color: tokens.textSecondary }}>还没有音色</span>
        <span style={note}>把本剧主角的台词洗成一段干净人声，以后每集都用同一把嗓子</span>
        <Tooltip title={projectId === null ? '先在剧库打开一部剧' : ''}>
          <Button
            type="primary"
            loading={library.busy === 'extract'}
            disabled={projectId === null}
            onClick={onExtract}
          >
            从本剧提取一个
          </Button>
        </Tooltip>
      </div>
    );
  }
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: tokens.spaceMd }}>
      {library.items.map((profile) => (
        <VoiceCard
          key={profile.id}
          profile={profile}
          engine={engine}
          projectId={projectId}
          busy={library.busy}
          failed={library.busy === '' ? library.failed : ''}
          renaming={renaming === profile.id}
          onOpenRename={setRenaming}
          onPreview={(item) => {
            void library.preview(item);
          }}
          onSetVoice={(item) => {
            if (projectId === null) return;
            void library.bind(projectId, item.id);
          }}
          onRename={(item, name) => {
            void library.rename(item.id, name);
          }}
          onArchive={(id) => {
            void library.archive(id);
          }}
        />
      ))}
    </div>
  );
}
