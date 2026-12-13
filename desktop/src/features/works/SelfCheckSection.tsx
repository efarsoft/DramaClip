/** 成片详情·成片自检分区：徽章三态 + 度量原文整段上屏（不截断），未检可补测、跑完可刷新。
 *
 *  V 线（0.2.8）两处收口：①成绩单带 `contact_sheet` 时给「一眼看」——16 格拼图直接弹开，
 *  人不用拖时间轴也能确认「这片的画面是不是对的」；②读数里多一行响度判定（pass 随
 *  回执来，前端不重算阈值）。
 */
import type { ReactElement } from 'react';
import { useState } from 'react';
import { Button, Modal } from 'antd';
import { PictureOutlined, ReloadOutlined } from '@ant-design/icons';
import type { SelfCheck } from '@dramaclip/protocol';
import { mediaUrl } from '../../services/client';
import { PageSection } from '../../components/layout/PageKit';
import { tokens } from '../../styles/theme';
import { SelfCheckChip } from './WorkCard';
import type { SelfCheckBadge } from './worksView';
import { selfCheckBadges, selfCheckReadings } from './worksView';

/** 成片 16 格拼图：按成片时长均匀抽帧（后端 contact_sheet），人一眼确认「画面整体有没有错」。
 *  独立成组件只为守住单函数 120 行的门禁——它没有状态，开关由调用方的按钮管。
 */
function ContactSheetModal({
  open,
  path,
  onClose,
}: {
  open: boolean;
  path: string;
  onClose: () => void;
}): ReactElement {
  return (
    <Modal open={open} title="成片 16 格拼图" footer={null} width={960} onCancel={onClose}>
      <img
        src={mediaUrl(path)}
        alt="成片 16 格拼图"
        style={{
          width: '100%',
          borderRadius: tokens.radiusCard,
          border: `1px solid ${tokens.border}`,
        }}
      />
      <span style={{ fontSize: tokens.text.badge.size, color: tokens.textTertiary }}>
        按成片时长均匀抽 16 帧（4×4，先行后列）——不是逐段对齐，只看画面整体有没有错
      </span>
    </Modal>
  );
}

/** 一行读数的统一版式：徽章 + 说明文字（徽章/读数/安全区三处同款，别各写一份 inline 样式）。 */
function SelfCheckRow({ badge, detail }: { badge: SelfCheckBadge; detail: string }): ReactElement {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd }}>
      <SelfCheckChip badge={badge} />
      <span
        style={{
          fontSize: tokens.text.meta.size,
          lineHeight: tokens.text.meta.leading,
          color: tokens.textTertiary,
        }}
      >
        {detail}
      </span>
    </div>
  );
}

export function SelfCheckSection({
  selfcheck,
  onSelfcheck,
  onReload,
}: {
  selfcheck: SelfCheck | null | undefined;
  onSelfcheck: () => void;
  onReload: () => void;
}): ReactElement {
  const [sheetOpen, setSheetOpen] = useState(false);
  const badges = selfCheckBadges(selfcheck);
  // 四项之外的读数（开场质检/收尾出点/音画同步/响度/画面落位/残字影子）：有数才出行
  const readings = selfCheckReadings(selfcheck);
  const sheet = selfcheck?.contact_sheet ?? '';
  return (
    <PageSection
      title="成片自检"
      extra={
        <span style={{ display: 'flex', gap: tokens.spaceSm }}>
          {sheet !== '' && (
            <Button
              size="small"
              icon={<PictureOutlined />}
              onClick={() => {
                setSheetOpen(true);
              }}
            >
              一眼看
            </Button>
          )}
          <Button size="small" icon={<ReloadOutlined />} onClick={onReload}>
            刷新
          </Button>
          <Button size="small" onClick={onSelfcheck}>
            {selfcheck === null || selfcheck === undefined ? '补测此片' : '重测此片'}
          </Button>
        </span>
      }
    >
      {sheet !== '' && (
        <ContactSheetModal
          open={sheetOpen}
          path={sheet}
          onClose={() => {
            setSheetOpen(false);
          }}
        />
      )}
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceSm }}>
        {badges.map((badge) => (
          <SelfCheckRow key={badge.key} badge={badge} detail={badge.detail} />
        ))}
        {readings.map((row) => (
          <SelfCheckRow key={row.key} badge={row} detail={row.detail} />
        ))}
        {selfcheck?.safe_zone !== undefined && (
          <SelfCheckRow
            badge={{
              key: 'safe_zone',
              tone: selfcheck.safe_zone.pass === true ? 'ok' : 'none',
              text: selfcheck.safe_zone.pass === true ? '✓ 安全区无风险' : '— 安全区劝告',
              detail: '',
            }}
            detail={selfcheck.safe_zone.reason ?? ''}
          />
        )}
        {selfcheck?.dedup_jitter !== undefined && (
          <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd }}>
            <span
              style={{
                fontSize: tokens.text.meta.size,
                lineHeight: tokens.text.meta.leading,
                color: tokens.textSecondary,
              }}
            >
              逐片段微扰动
            </span>
            <span
              style={{
                fontSize: tokens.text.meta.size,
                lineHeight: tokens.text.meta.leading,
                color: tokens.textTertiary,
              }}
            >
              {selfcheck.dedup_jitter
                ? '已施加（微量变速/缩放/亮度对比扰动，处理参数见编码记录）——注意可能被平台识别为刻意规避'
                : '未施加（本片未做规避性扰动）'}
            </span>
          </div>
        )}
        <span
          style={{
            fontSize: tokens.text.badge.size,
            lineHeight: tokens.text.badge.leading,
            color: tokens.textTertiary,
          }}
        >
          {selfcheck === null || selfcheck === undefined
            ? '从未自检——「补测此片」排入自检作业，跑完点「刷新」看成绩单'
            : `测于 ${new Date(selfcheck.checked_at).toLocaleString()} · 判据与回归门禁同源（时长/配音/静音/冻结）`}
        </span>
      </div>
    </PageSection>
  );
}
