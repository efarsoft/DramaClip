/** 出片模板导入/导出的纯前端传输辅助：下载 JSON 载荷、读取并解包导入文件。
 *
 *  导入文件可以是导出载荷 `{schema_version, template}`，也可以直接是模板对象；
 *  字段清洗与白名单校验都在服务端 `modes.template.import` 做，这里只负责解析。 */
import type { ModesTemplateExportResult } from '@dramaclip/protocol';

export function downloadTemplatePayload(payload: ModesTemplateExportResult, label: string): void {
  const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = `${label}.dramaclip-template.json`;
  link.click();
  URL.revokeObjectURL(url);
}

export async function readTemplateFile(file: File): Promise<Record<string, unknown>> {
  const parsed: unknown = JSON.parse(await file.text());
  if (parsed === null || typeof parsed !== 'object') {
    throw new Error('模板文件必须是 JSON 对象');
  }
  const record = parsed as Record<string, unknown>;
  if ('template' in record && record.template !== null && typeof record.template === 'object') {
    return record.template as Record<string, unknown>;
  }
  return record;
}
