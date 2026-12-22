// The one WebSocket to the base station program (base_server.py), which holds the link to the rover.
// Frames in, requests out. A request about the rover is passed on to it; its answer comes back here.
//
// Every 500 ms a ping goes out: the base station answers it itself, so `rtt` here is the way to the base
// station program (next to nothing on the same computer). The round trip to the rover is in the status:
// status.link.rover.rtt_ms.

import { described } from '../format';
import { decodeFrame, type Frame } from './protocol';
import { Cell } from './store';
import type { Hello, Reply } from './types';

export interface LinkState {
  phase: 'connecting' | 'open' | 'lost';
  rtt: number | null; // ms, smoothed
  bps: number; // bits per second arriving, over the last 2 s
  since: number; // ms: when the phase began
  attempts: number;
}

export interface Notice {
  at: number;
  ok: boolean;
  text: string;
}

const PING_MS = 500;
const SILENCE_MS = 4000; // an open socket that brings nothing for this long is taken for dead
const ANSWER_MS = 5000;
const OPENING_MS = 6000; // a socket that has not opened after this long is given up and tried again

export class Connection {
  readonly state = new Cell<LinkState>({ phase: 'connecting', rtt: null, bps: 0, since: Date.now(), attempts: 0 });
  readonly hello = new Cell<Hello | null>(null);
  readonly notices = new Cell<Notice[]>([]);
  /** the newest answer to the drive keys: they are told, not asked (see tell), and answered on change only */
  readonly driveReply = new Cell<Reply | null>(null);
  /** the same for what is held of the robot arm (ARM page) */
  readonly armReply = new Cell<Reply | null>(null);
  private frames = new Map<string, Cell<Frame | undefined>>();
  private names = new Map<number, string>();
  private socket: WebSocket | null = null;
  private received = 0;
  private arrivals: [number, number][] = [];
  private lastFrame = 0;
  private nextId = 1;
  private pings = new Map<number, number>();
  private waiting = new Map<number, (reply: Reply) => void>();
  private retry = 500;
  private opening = 0;
  private wanted: Record<string, boolean> = {}; // streams this browser switched: asked for again after a reconnect
  private timer: number | undefined;

  constructor(private url: string) {}

  frame<P = unknown, D = Record<string, unknown>>(stream: string): Cell<Frame<P, D> | undefined> {
    let cell = this.frames.get(stream);
    if (!cell) {
      cell = new Cell<Frame | undefined>(undefined);
      this.frames.set(stream, cell);
    }
    return cell as unknown as Cell<Frame<P, D> | undefined>;
  }

  start(): void {
    this.open();
    this.timer = window.setInterval(() => this.tick(), PING_MS);
  }

  stop(): void {
    window.clearInterval(this.timer);
    const socket = this.socket;
    this.socket = null;
    socket?.close();
  }

  /** Ask the rover for something. The answer says whether it was accepted, and why not. */
  request(body: Record<string, unknown>): Promise<Reply> {
    const id = this.nextId++;
    const kind = String(body.t);
    return new Promise<Reply>((resolve) => {
      const done = (reply: Reply) => {
        this.waiting.delete(id);
        this.note(reply.ok, reply.ok ? `${described(body)}: accepted` : `${described(body)}: rejected, ${reply.reason}`);
        if (reply.ok && kind === 'streams' && body.set && typeof body.set === 'object') Object.assign(this.wanted, body.set);
        resolve(reply);
      };
      if (!this.socket || this.socket.readyState !== WebSocket.OPEN) {
        done({ t: kind, id, ok: false, reason: 'no connection to the rover' });
        return;
      }
      this.waiting.set(id, done);
      this.socket.send(JSON.stringify({ ...body, id }));
      window.setTimeout(() => {
        if (this.waiting.has(id)) done({ t: kind, id, ok: false, reason: 'no answer from the rover' });
      }, ANSWER_MS);
    });
  }

  /** Send without waiting for an answer: the drive keys, 10 times a second while any is down. False when there
   *  is no connection to send them on. */
  tell(body: Record<string, unknown>): boolean {
    if (!this.socket || this.socket.readyState !== WebSocket.OPEN) return false;
    this.socket.send(JSON.stringify({ ...body, id: this.nextId++ }));
    return true;
  }

  private note(ok: boolean, text: string): void {
    this.notices.set([{ at: Date.now(), ok, text }, ...this.notices.get()].slice(0, 30));
  }

  private phase(phase: LinkState['phase'], more: Partial<LinkState> = {}): void {
    this.state.set({ ...this.state.get(), phase, since: Date.now(), ...more });
  }

  private open(): void {
    const socket = new WebSocket(this.url);
    socket.binaryType = 'arraybuffer';
    this.socket = socket;
    this.opening = Date.now();
    socket.onopen = () => {
      this.retry = 500;
      this.received = 0;
      this.lastFrame = Date.now();
      this.phase('open', { attempts: 0 });
    };
    socket.onmessage = (event) => this.take(event.data as ArrayBuffer);
    socket.onclose = () => this.lose(socket);
  }

  /** The socket is of no use any more: let go of it at once and try again, however long its closing takes. */
  private lose(socket: WebSocket): void {
    if (this.socket !== socket) return;
    this.socket = null;
    socket.onopen = socket.onmessage = socket.onclose = null;
    try {
      socket.close();
    } catch {
      // it is closed already
    }
    this.pings.clear();
    this.phase('lost', { rtt: null, bps: 0, attempts: this.state.get().attempts + 1 });
    window.setTimeout(() => this.open(), this.retry);
    this.retry = Math.min(this.retry * 2, 5000);
  }

  private take(buffer: ArrayBuffer): void {
    const now = Date.now();
    this.received += buffer.byteLength;
    this.arrivals.push([now, buffer.byteLength]);
    this.lastFrame = now;
    let frame: Frame;
    try {
      frame = decodeFrame(buffer, (number) => this.names.get(number), now);
    } catch (error) {
      this.note(false, `a frame could not be read: ${(error as Error).message}`);
      return;
    }
    if (frame.stream === 'hello') {
      const hello = frame.payload as Hello;
      this.names = new Map(Object.entries(hello.streams).map(([name, entry]) => [entry[0], name]));
      this.hello.set(hello);
      // a new connection starts with the rover's default set: ask again for what was switched here
      if (Object.keys(this.wanted).length) void this.request({ t: 'streams', set: { ...this.wanted } });
    } else if (frame.stream === 'pong') {
      const reply = frame.payload as Reply;
      const sent = reply.id === null ? undefined : this.pings.get(reply.id);
      if (sent !== undefined && reply.id !== null) {
        this.pings.delete(reply.id);
        const rtt = performance.now() - sent;
        const before = this.state.get().rtt;
        this.state.set({ ...this.state.get(), rtt: before === null ? rtt : 0.7 * before + 0.3 * rtt });
      }
    } else if (frame.stream === 'reply') {
      const reply = frame.payload as Reply;
      const waiting = reply.id === null ? undefined : this.waiting.get(reply.id);
      if (waiting) waiting(reply);
      else if (reply.t === 'drive') this.driveReply.set(reply);
      else if (reply.t === 'manipulator') this.armReply.set(reply);
      else this.note(reply.ok, `${reply.t}: ${reply.ok ? 'accepted' : 'rejected, ' + reply.reason}`);
    } else {
      this.frame(frame.stream).set(frame);
    }
  }

  private tick(): void {
    const now = Date.now();
    while (this.arrivals.length && now - this.arrivals[0][0] > 2000) this.arrivals.shift();
    const bytes = this.arrivals.reduce((sum, entry) => sum + entry[1], 0);
    const state = this.state.get();
    if (state.phase === 'open') this.state.set({ ...state, bps: (bytes * 8) / 2 });
    const socket = this.socket;
    if (!socket) return;
    if (socket.readyState !== WebSocket.OPEN) {
      if (now - this.opening > OPENING_MS) this.lose(socket);
      return;
    }
    if (now - this.lastFrame > SILENCE_MS) {
      this.lose(socket);
      return;
    }
    const id = this.nextId++;
    this.pings.set(id, performance.now());
    if (this.pings.size > 20) this.pings.delete(this.pings.keys().next().value as number);
    socket.send(JSON.stringify({ t: 'ping', id, rx: this.received }));
  }
}

function address(): string {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws';
  return `${scheme}://${window.location.host}/ws`;
}

export const link = new Connection(typeof window === 'undefined' ? '' : address());
