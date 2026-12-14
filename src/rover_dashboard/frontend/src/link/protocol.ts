// The frames the backend sends: see rover_dashboard/protocol.py, which is the reference.
//
//   byte  0      version (1)
//   byte  1      stream number (the names come with the "hello" frame)
//   byte  2      kind of the payload
//   bytes 4-7    sequence number, uint32 little endian
//   bytes 8-15   time stamp of the data in seconds, float64
//   bytes 16-17  length of the description, uint16
//   ...          description (JSON), then the payload

export const VERSION = 1;
export const HEADER_BYTES = 18;
export const KIND = { JSON: 0, JPEG: 1, PNG: 2, POINTS: 4 } as const; // 3 carried the lidar's scan, retired
export const HELLO = 0; // the only stream number the frontend knows before it is told

export interface Frame<P = unknown, D = Record<string, unknown>> {
  stream: string;
  kind: number;
  sequence: number;
  stamp: number;
  description: D;
  payload: P;
  size: number; // bytes on the WebSocket
  received: number; // ms, clock of the browser
}

const text = new TextDecoder();

export function decodeFrame(buffer: ArrayBuffer, nameOf: (n: number) => string | undefined, now: number): Frame {
  if (buffer.byteLength < HEADER_BYTES) throw new Error('frame shorter than its header');
  const view = new DataView(buffer);
  const version = view.getUint8(0);
  if (version !== VERSION) throw new Error(`frame of version ${version}, this frontend reads version ${VERSION}`);
  const number = view.getUint8(1);
  const kind = view.getUint8(2);
  const length = view.getUint16(16, true);
  if (HEADER_BYTES + length > buffer.byteLength) throw new Error('description longer than the frame');
  const description = length ? JSON.parse(text.decode(new Uint8Array(buffer, HEADER_BYTES, length))) : {};
  const body = new Uint8Array(buffer, HEADER_BYTES + length);
  return {
    stream: number === HELLO ? 'hello' : nameOf(number) ?? `stream ${number}`,
    kind,
    sequence: view.getUint32(4, true),
    stamp: view.getFloat64(8, true),
    description,
    payload: kind === KIND.JSON ? JSON.parse(text.decode(body)) : body,
    size: buffer.byteLength,
    received: now,
  };
}

/** int16 little endian values of a payload, whatever its offset in the frame. */
export function int16(payload: Uint8Array): Int16Array {
  const view = new DataView(payload.buffer, payload.byteOffset, payload.byteLength);
  const values = new Int16Array(payload.byteLength >> 1);
  for (let i = 0; i < values.length; i++) values[i] = view.getInt16(2 * i, true);
  return values;
}

/** A payload as a file-like object the browser can decode as a picture. */
export function asBlob(payload: Uint8Array, type: string): Blob {
  return new Blob([payload.slice()], { type });
}
