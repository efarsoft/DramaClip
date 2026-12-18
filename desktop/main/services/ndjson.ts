/** NDJSON 行分帧：字符串块 → 完整行（与 service 侧 LineAssembler 语义一致）。 */
import { Buffer } from 'node:buffer';

/** 未完成行的默认字节上限：与 pipe-server 的单行上限同源（16MB）。 */
export const DEFAULT_MAX_BUFFER_BYTES = 16 * 1024 * 1024;

/** 分帧缓冲超限：残帧不再可信，调用方必须断连，不得继续喂块。 */
export class LineBufferOverflowError extends Error {
  constructor(maxBytes: number) {
    super(`NDJSON 分帧缓冲超过 ${String(maxBytes)} 字节上限`);
    this.name = 'LineBufferOverflowError';
  }
}

export type LineDecoder = (chunk: string) => string[];

/**
 * 行分帧器。未完成行的累计字节数超上限立即抛 LineBufferOverflowError——
 * 只在上限处放行整行的话，对端持续发送不含换行的字节流会把缓冲无限撑大。
 * 字节按 UTF-16 码元增量记账（字符数在 utf8 下恒 ≤ 字节数，判字符必漏）。
 */
export function createLineDecoder(maxBufferBytes: number = DEFAULT_MAX_BUFFER_BYTES): LineDecoder {
  let buffer = '';
  let bufferBytes = 0;
  const reset = (): void => {
    buffer = '';
    bufferBytes = 0;
  };
  return (chunk: string): string[] => {
    buffer += chunk;
    bufferBytes += Buffer.byteLength(chunk, 'utf8');
    if (bufferBytes > maxBufferBytes) {
      reset();
      throw new LineBufferOverflowError(maxBufferBytes);
    }
    const lines: string[] = [];
    let newlineIndex = buffer.indexOf('\n');
    while (newlineIndex >= 0) {
      const line = buffer.slice(0, newlineIndex);
      buffer = buffer.slice(newlineIndex + 1);
      // 空行按 1 字节（'\n'）出账，与非空行口径一致
      bufferBytes -= Buffer.byteLength(line, 'utf8') + 1;
      if (line.length > 0) lines.push(line);
      newlineIndex = buffer.indexOf('\n');
    }
    return lines;
  };
}
