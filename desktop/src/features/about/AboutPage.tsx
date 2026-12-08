/** 关于（独立页面；业主裁决 2026-09-15 替代规格 §4.8 的覆盖层方案）。
 *
 * 「检查更新」未实装——缺席而非假控件，实装后在此补。
 */
import { InfoOutlined } from '@ant-design/icons';
import { App as AntdApp, Button } from 'antd';
import { useEffect, useState, type CSSProperties, type ReactElement } from 'react';
import { PageHeader, PageSection, PageShell } from '../../components/layout/PageKit';
import { appPaths, appVersion, revealInFolder, systemApi } from '../../services/client';
import { errorText } from '../engines/errorText';
import { mixins } from '../../styles/mixins';
import { tokens, layout } from '../../styles/theme';
import { OPEN_SOURCE } from './openSource';
import logo from '../../assets/logo.png';
import wechatQrcode from '../../assets/images/wechat-qrcode.jpg';
import wechatGroup from '../../assets/images/wechat-group.jpg';

/** 授权与合规声明（素材授权责任归使用者；视频文件永不离开本机，云端推理按引擎选择明示）。
 *  AI 标注段（业主裁决 2026-10-15）：用户开关、默认关闭——平台标注要求因平台而异，
 *  是否标注由使用者按发布平台自行决定。 */
const COMPLIANCE =
  '素材授权责任由使用者承担；本软件不代为取得或证明素材授权，亦不提供规避原创性检测的功能。原始视频文件与项目数据库默认留在本机，切分与渲染在本机完成；语音识别、配音、画面理解、文案与配乐可选用云端服务，引擎中心会标注服务商、计费、关闭方式与本地替代，启用时相应内容（文本 / 音频分片 / 画面帧 / 配乐风格描述）会发送至对应服务商。成片含 AI 合成语音与 AI 生成文案：是否在成片上标注「AI 生成」由使用者自行决定（「设置 → 出片 → AI 生成标注」，默认关闭）；发布到具体平台时，请按当地法规与平台规则自行标注 AI 生成内容。';

export function AboutPage(): ReactElement {
  return (
    <PageShell>
      <PageHeader title="关于" desc="项目信息 · 版本 · 本地数据 · 许可与声明" />
      <ProjectBlock />
      <div style={{ display: 'grid', gridTemplateColumns: 'minmax(0,1fr) minmax(0,1fr)', gap: tokens.space2xl, alignItems: 'start' }}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.space2xl, minWidth: 0, maxWidth: layout.readable.width }}>
          <LocalDataBlock />
          <WechatBlock />
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.space2xl, minWidth: 0 }}>
          <VersionBlock />
          <PageSection title="开源许可">
            <div style={{ ...COPY, marginBottom: tokens.spaceSm }}>
              本项目代码以 MIT License 开源；随包分发的第三方组件与运行时下载的模型权重依各自上游许可（模型许可登记见仓库 docs/model_licenses.md）。
            </div>
            <div style={COPY}>{OPEN_SOURCE.join(' · ')}</div>
          </PageSection>
          <PageSection title="授权与合规声明">
            <div style={COPY}>{COMPLIANCE}</div>
          </PageSection>
        </div>
      </div>
      <div
        style={{
          fontSize: tokens.text.meta.size,
          lineHeight: tokens.text.meta.leading,
          color: tokens.textTertiary,
          textAlign: 'center',
        }}
      >
        © 2026 DramaClip · 本地优先的短剧高光剪辑工具
      </div>
    </PageShell>
  );
}

/** 卡内说明文案：完整句子最低 body 14/22（§1.2 ①），行高随字阶成对走。 */
const COPY: CSSProperties = {
  fontSize: tokens.text.body.size,
  lineHeight: tokens.text.body.leading,
  color: tokens.textTertiary,
};

/** 品牌块：Logo + 名称 + 一句话定位。 */
function ProjectBlock(): ReactElement {
  return (
    <PageSection title="项目信息">
      <div style={{ display: 'flex', alignItems: 'center', gap: tokens.spaceMd }}>
        <img
          src={logo}
          alt="DramaClip"
          style={{
            width: tokens.glyph.brandBox,
            height: tokens.glyph.brandBox,
            borderRadius: tokens.radiusControl,
            display: 'block',
          }}
        />
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs, minWidth: 0 }}>
          <span
            style={{
              fontSize: tokens.text.body.size,
              lineHeight: tokens.text.body.leading,
              fontWeight: tokens.text.body.weightLatin,
              color: tokens.textPrimary,
            }}
          >
            DramaClip
          </span>
          <span
            style={{
              fontSize: tokens.text.body.size,
              lineHeight: tokens.text.body.leading,
              color: tokens.textTertiary,
            }}
          >
            本地优先的短剧高光剪辑工具——视频处理、编剧与成片渲染在本机完成；语音识别、配音、画面理解可在本地引擎与云端服务间选择。
          </span>
        </div>
      </div>
    </PageSection>
  );
}

function VersionBlock(): ReactElement {
  const [app, setApp] = useState('');
  const [appProblem, setAppProblem] = useState('');
  const [service, setService] = useState('');
  const [serviceProblem, setServiceProblem] = useState('');
  const [tick, setTick] = useState(0);
  const retry = (): void => {
    setTick((prev) => prev + 1);
  };
  useEffect(() => {
    let stopped = false;
    void appVersion()
      .then((value) => {
        if (stopped) return;
        setApp(value);
        setAppProblem('');
      })
      .catch((error: unknown) => {
        if (!stopped) setAppProblem(errorText(error, '宿主未给出版本'));
      });
    void systemApi
      .ping()
      .then((ping) => {
        if (stopped) return;
        setService(ping.service_version);
        setServiceProblem('');
      })
      .catch((error: unknown) => {
        if (stopped) return;
        setService('');
        setServiceProblem(errorText(error, '服务端未给出原因'));
      });
    return () => {
      stopped = true;
    };
  }, [tick]);
  return (
    <PageSection title="版本">
      <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs }}>
        <VersionRow label="应用" value={app} problem={appProblem} onRetry={retry} />
        <VersionRow label="Python 服务" value={service} problem={serviceProblem} onRetry={retry} />
      </div>
    </PageSection>
  );
}

/** 版本行：元信息字阶，版本号本身走等宽（§1.3 数字必配 mono）。
 * 三态各归各记号：还在问＝`…`，问到了＝v 号，问不到＝`—` + 原话 + 重试（规格 H3 §3.3）。 */
function VersionRow({
  label,
  value,
  problem,
  onRetry,
}: {
  label: string;
  value: string;
  problem: string;
  onRetry: () => void;
}): ReactElement {
  const shown = value !== '' ? `v${value}` : problem === '' ? '…' : '—';
  return (
    <span
      style={{
        fontSize: tokens.text.meta.size,
        lineHeight: tokens.text.meta.leading,
        color: tokens.textSecondary,
        display: 'flex',
        alignItems: 'center',
        gap: tokens.spaceXs,
      }}
    >
      {`${label} `}
      <span style={{ fontFamily: tokens.fontFamilyMono }}>{shown}</span>
      {problem !== '' && (
        <>
          <span style={{ color: tokens.errorText }}>{`取不到：${problem}`}</span>
          <Button size="small" onClick={onRetry}>
            重试
          </Button>
        </>
      )}
    </span>
  );
}

function LocalDataBlock(): ReactElement {
  const rows: readonly { label: string; key: 'root' | 'outputs' | 'models' | 'logs' | 'trash' }[] = [
    { label: '成品目录', key: 'outputs' },
    { label: '数据与数据库', key: 'root' },
    { label: '模型目录', key: 'models' },
    { label: '日志（含 LLM 留痕）', key: 'logs' },
    { label: '回收站（删除的成片按日期暂存，清空才真删）', key: 'trash' },
  ];
  return (
    <PageSection title="本地数据" dense>
      <div>
        {rows.map((row) => (
          <DataPathRow key={row.key} label={row.label} pathKey={row.key} />
        ))}
      </div>
    </PageSection>
  );
}

function DataPathRow({
  label,
  pathKey,
}: {
  label: string;
  pathKey: 'root' | 'outputs' | 'models' | 'logs' | 'trash';
}): ReactElement {
  const { message } = AntdApp.useApp();
  const open = (): void => {
    void appPaths()
      .then((paths) => revealInFolder(paths[pathKey]))
      .then((result) => {
        if (!result.ok) message.info(result.reason ?? '打不开该目录');
      })
      .catch(() => undefined);
  };
  return (
    <div style={{ ...mixins.listRow(), padding: `${tokens.spaceSm} ${tokens.spaceLg}` }}>
      <span
        style={{
          fontSize: tokens.text.body.size,
          lineHeight: tokens.text.body.leading,
          color: tokens.textSecondary,
        }}
      >
        {label}
      </span>
      <button
        type="button"
        onClick={open}
        style={{
          marginLeft: 'auto',
          background: 'none',
          border: 'none',
          padding: 0,
          color: tokens.colorPrimary,
          fontSize: tokens.text.body.size,
          lineHeight: tokens.text.body.leading,
          cursor: 'pointer',
          display: 'flex',
          alignItems: 'center',
          gap: tokens.spaceXs,
        }}
      >
        <InfoOutlined style={{ fontSize: tokens.glyph.icon }} />
        打开
      </button>
    </div>
  );
}

/** 联系与反馈卡：公众号（更新动态/技巧）与交流群（反馈/交流）两码并存。
 * 群码 7 天有效，随版本发布换码——换码只覆盖 assets/images/wechat-group.jpg。
 * 同一张群码一共三处：这里、README（docs/images/wechat-group.png）、
 * 飞书手册「六、反馈与建议」的图块。三处同源，用 tools/crop_wechat_group.py 出两份资产。 */
function WechatBlock(): ReactElement {
  const qrcodes: readonly { readonly src: string; readonly alt: string; readonly label: string }[] = [
    { src: wechatQrcode, alt: '微信公众号二维码', label: '公众号' },
    { src: wechatGroup, alt: '微信群二维码（DramaClip 短剧剪辑交流群）', label: '交流群' },
  ];
  return (
    <PageSection title="联系与反馈">
      <div style={{ display: 'flex', gap: tokens.spaceLg, alignItems: 'flex-start', flexWrap: 'wrap' }}>
        {qrcodes.map((item) => (
          <div
            key={item.label}
            style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs, alignItems: 'center', flexShrink: 0 }}
          >
            <img
              src={item.src}
              alt={item.alt}
              style={{ width: 112, height: 112, borderRadius: tokens.radiusControl }}
            />
            <span style={{ fontSize: tokens.text.badge.size, lineHeight: tokens.text.badge.leading, color: tokens.textSecondary }}>
              {item.label}
            </span>
          </div>
        ))}
        <div style={{ display: 'flex', flexDirection: 'column', gap: tokens.spaceXs, minWidth: 0, flex: 1 }}>
          <span style={{ fontSize: tokens.text.body.size, fontWeight: 600, color: tokens.textPrimary }}>
            关注公众号 · 加入交流群
          </span>
          <div style={COPY}>
            公众号：更新动态、使用技巧与短剧推广实操。交流群：问题反馈与使用交流——反馈时请带上
            版本号（上方「版本」区）与报错截图。群码 7 天有效，过期请到 GitHub Releases 最新版本页扫码。
          </div>
        </div>
      </div>
    </PageSection>
  );
}
