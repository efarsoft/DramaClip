/**
 * 本地套接字服务端（ADR-002 修订版）：127.0.0.1 环回 TCP，NDJSON 分帧。
 * 单连接；hello(token) 认证；request/response 按 id 关联；notification 上抛。
 * 不 import electron（appVersion 经参数注入）——可在 node 环境单测。
 * 为何非命名管道：Python CRT 管道句柄并发读写会死锁写方（详见 docs/00 ADR-002）。
 */
import net from 'node:net';
import { createLineDecoder, LineBufferOverflowError } from './ndjson';

export const MAX_LINE_BYTES = 16 * 1024 * 1024;
const HELLO_TIMEOUT_MS = 10_000;
const DEFAULT_CALL_TIMEOUT_MS = 30_000;

export interface HelloInfo {
  readonly service_version: string;
  readonly protocol_version: number;
}

export interface HelloError {
  readonly type: 'hello-error';
  readonly reason: string;
}

export interface PipeServerOptions {
  readonly token: string;
  readonly appVersion: string;
  /** 期望的协议版本（@dramaclip/protocol 的 PROTOCOL_VERSION）：握手比对，
   * 不匹配直接断连——旧版文档承诺「版本不匹配拒绝启动」，此前只查类型不比值。 */
  readonly expectedProtocolVersion: number;
  readonly onClientReady: (hello: HelloInfo) => void;
  readonly onClientDisconnect: () => void;
  readonly onNotification: (method: string, params: Record<string, unknown>) => void;
}

export interface PipeServer {
  /** 监听地址（host:port，listening 解决后有效）。 */
  readonly address: string;
  /** server 进入 listening 的 promise（失败即 reject）。 */
  readonly listening: Promise<void>;
  call(method: string, params: Record<string, unknown>, timeoutMs?: number): Promise<unknown>;
  sendNotification(method: string, params: Record<string, unknown>): void;
  close(): Promise<void>;
}

interface PendingCall {
  resolve(value: unknown): void;
  reject(error: Error): void;
  timer: NodeJS.Timeout;
}

class PipeServerImpl implements PipeServer {
  readonly listening: Promise<void>;
  private addressValue = '';
  private readonly options: PipeServerOptions;
  private readonly pending = new Map<string, PendingCall>();
  private readonly server: net.Server;
  private readonly clients = new Set<net.Socket>();
  private socket: net.Socket | null = null;
  private authed = false;
  private nextId = 0;
  private helloTimer: NodeJS.Timeout | null = null;

  constructor(options: PipeServerOptions) {
    this.options = options;
    this.server = net.createServer((client: net.Socket) => {
      this.acceptClient(client);
    });
    this.listening = new Promise<void>((resolveListen, rejectListen) => {
      this.server.once('listening', () => {
        const bound = this.server.address();
        if (bound !== null) this.addressValue = formatAddress(bound);
        resolveListen();
      });
      this.server.once('error', (error: Error) => {
        rejectListen(error);
      });
    });
    // 端口 0 = 系统随机分配；仅环回绑定，不触发防火墙弹窗
    this.server.listen(0, '127.0.0.1');
  }

  get address(): string {
    return this.addressValue;
  }

  private acceptClient(client: net.Socket): void {
    this.clients.add(client);
    client.on('error', () => client.destroy());
    client.once('close', () => { this.clients.delete(client); });
    // remoteAddress/remotePort 在 socket 已断开后可能为空（net 的类型是可选的）：
    // 日志只是诊断用，为空时打占位符，别让整条 accept 分支因为一条日志抛错。
    const remoteAddress = client.remoteAddress ?? '未知地址';
    const remotePort = String(client.remotePort ?? 0);
    console.log(`[pipe-server] 客户端连接: ${remoteAddress}:${remotePort}`);
    if (this.socket !== null && !this.socket.destroyed) {
      // 单连接：后来者拒接，且绝不顶掉在用的那条——否则真服务的响应会被写进
      // 这条已销毁的假连接，pending 全数错判成超时（劫持只需一次重连尝试）。
      this.rejectClient(client, '已有活动连接，拒绝第二个客户端');
      return;
    }
    this.socket = client;
    this.authed = false;
    // 分帧器跟着连接走：上一条连接的残帧不许混进新连接的第一个请求。
    // 上限取 MAX_LINE_BYTES，与 service 出站整行判据同口径：connection.py::send 规定
    // 「正文+换行 ≤ 16MB」才可发出（超出即 service 侧先拒），故不存在「正文恰好 16MB」
    // 的合法行——解码器含换行记账取 MAX，能收下的最大正文即 MAX-1 字节，不放宽到 +1。
    const decode = createLineDecoder(MAX_LINE_BYTES);
    client.setEncoding('utf8');
    this.helloTimer = setTimeout(() => {
      this.rejectClient(client, '握手超时（10s 内未收到 hello）');
    }, HELLO_TIMEOUT_MS);
    client.on('data', (chunk: string) => {
      let lines: string[];
      try {
        lines = decode(chunk);
      } catch (error: unknown) {
        // 残帧超上限即断连：缓冲已被分帧器清空，这条连接后续字节不可信
        if (error instanceof LineBufferOverflowError) {
          this.rejectClient(client, '消息超长（未完成行超过缓冲上限）');
          return;
        }
        throw error;
      }
      for (const line of lines) this.handleLine(line, client);
    });
    client.on('close', () => {
      this.handleDisconnect(client);
    });
  }

  private handleLine(line: string, client: net.Socket): void {
    // utf8 多字节下字符数恒 ≤ 字节数，判长度必须按字节，否则上限形同虚设
    if (Buffer.byteLength(line, 'utf8') > MAX_LINE_BYTES) {
      this.rejectClient(client, '消息超长');
      return;
    }
    let parsed: unknown;
    try {
      parsed = JSON.parse(line);
    } catch {
      this.rejectClient(client, '握手消息不是合法 JSON');
      return;
    }
    if (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed)) {
      this.rejectClient(client, '握手消息必须是 JSON 对象');
      return;
    }
    const message = parsed as Record<string, unknown>;
    if (message.type === 'hello') {
      this.handleHello(message, client);
      return;
    }
    if (!this.authed) {
      this.rejectClient(client, '认证前只能发送 hello'); // 未认证 RPC/通知一律拒绝
      return;
    }
    if (typeof message.method === 'string') {
      if (message.id === undefined) {
        this.options.onNotification(message.method, asParams(message.params));
      } else {
        this.replyMethodNotFound(message.id); // W1：主进程不接收 Python 侧请求
      }
      return;
    }
    this.settlePending(message);
  }

  private handleHello(message: Record<string, unknown>, client: net.Socket): void {
    if (this.authed) {
      this.rejectClient(client, '重复 hello，连接已认证');
      return;
    }
    if (message.token !== this.options.token) {
      this.rejectClient(client, 'token 不匹配');
      return;
    }
    const serviceVersion = message.service_version;
    if (typeof serviceVersion !== 'string' || serviceVersion.trim().length === 0) {
      this.rejectClient(client, 'service_version 必须是非空字符串');
      return;
    }
    const protocolVersion = message.protocol_version;
    if (typeof protocolVersion !== 'number' || !Number.isInteger(protocolVersion)) {
      this.rejectClient(client, 'protocol_version 必须是整数');
      return;
    }
    if (protocolVersion !== this.options.expectedProtocolVersion) {
      const reason = `协议版本不匹配：sidecar=${String(protocolVersion)}，桌面期望=${String(this.options.expectedProtocolVersion)}——请重启或重装对齐版本`;
      console.error(`[dramaclip] ${reason}`);
      this.rejectClient(client, reason);
      return;
    }
    this.authed = true;
    if (this.helloTimer !== null) clearTimeout(this.helloTimer);
    this.writeJson({
      type: 'hello-ack',
      app_version: this.options.appVersion,
      protocol_version: protocolVersion,
    });
    this.options.onClientReady({
      service_version: serviceVersion,
      protocol_version: protocolVersion,
    });
  }

  private rejectClient(client: net.Socket, reason: string): void {
    if (client.destroyed) return;
    if (this.socket === client && this.helloTimer !== null) {
      clearTimeout(this.helloTimer);
      this.helloTimer = null;
    }
    const payload: HelloError = { type: 'hello-error', reason };
    client.end(`${JSON.stringify(payload)}\n`);
  }

  private settlePending(message: Record<string, unknown>): void {
    const id = message.id;
    if (typeof id !== 'string') return;
    const entry = this.pending.get(id);
    if (entry === undefined) return;
    this.pending.delete(id);
    clearTimeout(entry.timer);
    const error = message.error as { code?: number; message?: string } | undefined;
    if (error !== undefined) {
      entry.reject(new Error(`[${String(error.code ?? -1)}] ${error.message ?? '未知错误'}`));
      return;
    }
    entry.resolve(message.result);
  }

  private replyMethodNotFound(id: unknown): void {
    this.writeJson({ jsonrpc: '2.0', id, error: { code: -32601, message: '方法不存在' } });
  }

  private writeJson(payload: unknown): boolean {
    if (this.socket === null || this.socket.destroyed) {
      console.log('[pipe-server] writeJson 跳过：socket 为空或已销毁');
      return false;
    }
    const method = (payload as { method?: string }).method ?? 'notification';
    console.log(`[pipe-server] → ${method}`);
    this.socket.write(`${JSON.stringify(payload)}\n`);
    return true;
  }

  private handleDisconnect(client: net.Socket): void {
    console.log("[pipe-server] 客户端断开");
    // 迟到的 close 事件来自已被替换/拒接的连接：当前连接还活着，不许清状态
    //（否则 pending 全被拒、onClientDisconnect 误报，正在跑的任务当场判死）
    if (this.socket !== client) return;
    if (this.helloTimer !== null) {
      clearTimeout(this.helloTimer);
      this.helloTimer = null;
    }
    this.socket = null;
    const wasAuthed = this.authed;
    this.authed = false;
    for (const entry of this.pending.values()) {
      clearTimeout(entry.timer);
      entry.reject(new Error('连接断开'));
    }
    this.pending.clear();
    if (wasAuthed) this.options.onClientDisconnect();
  }

  call(
    method: string,
    params: Record<string, unknown>,
    timeoutMs: number = DEFAULT_CALL_TIMEOUT_MS,
  ): Promise<unknown> {
    return new Promise((resolve, reject) => {
      if (this.socket === null || this.socket.destroyed || !this.authed) {
        reject(new Error('Python 服务未连接'));
        return;
      }
      this.nextId += 1;
      const id = `c${String(this.nextId)}`;
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`RPC 超时: ${method}`));
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer });
      this.writeJson({ jsonrpc: '2.0', id, method, params });
    });
  }

  sendNotification(method: string, params: Record<string, unknown>): void {
    this.writeJson({ jsonrpc: '2.0', method, params });
  }

  close(): Promise<void> {
    return new Promise((resolveClose) => {
      for (const entry of this.pending.values()) {
        clearTimeout(entry.timer);
        entry.reject(new Error('服务端关闭'));
      }
      this.pending.clear();
      for (const client of this.clients) client.destroy();
      this.clients.clear();
      this.server.close(() => {
        resolveClose();
      });
    });
  }
}

function asParams(raw: unknown): Record<string, unknown> {
  return typeof raw === 'object' && raw !== null ? (raw as Record<string, unknown>) : {};
}

function formatAddress(address: net.AddressInfo | string): string {
  if (typeof address === 'string') return address;
  return `${address.address}:${String(address.port)}`;
}

export function createPipeServer(options: PipeServerOptions): PipeServer {
  return new PipeServerImpl(options);
}
