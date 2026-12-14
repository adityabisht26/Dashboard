import { describe, expect, it } from 'vitest';
import fixture from './frames.fixture.json';
import { decodeFrame, int16, KIND } from './protocol';

// The frames in the fixture are packed by the backend (test/test_frontend_agrees.py keeps them current).
function bytes(name: keyof typeof fixture): ArrayBuffer {
  const hex = fixture[name];
  const data = new Uint8Array(hex.length / 2);
  for (let i = 0; i < data.length; i++) data[i] = parseInt(hex.slice(2 * i, 2 * i + 2), 16);
  return data.buffer;
}

const hello = decodeFrame(bytes('hello'), () => undefined, 0).payload as { streams: Record<string, [number, number]> };
const names = new Map(Object.entries(hello.streams).map(([name, entry]) => [entry[0], name]));
const nameOf = (number: number) => names.get(number);

describe('frames packed by the backend', () => {
  it('reads the hello frame before any stream name is known', () => {
    const frame = decodeFrame(bytes('hello'), () => undefined, 5);
    expect(frame.stream).toBe('hello');
    expect((frame.payload as { title: string }).title).toBe('VYOMI');
    expect(hello.streams.map_cloud[1]).toBe(KIND.POINTS);
    expect(hello.streams.map_grid[1]).toBe(KIND.PNG);
    expect(hello.streams.scan).toBeUndefined(); // the lidar's scan is retired
    expect(frame.received).toBe(5);
  });

  it('reads a JSON frame with its stamp, null and non-ASCII text', () => {
    const frame = decodeFrame(bytes('status'), nameOf, 0);
    expect(frame.stream).toBe('status');
    expect(frame.sequence).toBe(2);
    expect(frame.stamp).toBe(1733400000.25);
    expect(frame.payload).toEqual({ mode: 'RECON', value: null, text: 'µ ok' });
  });

  it('reads the points of a cloud and of the 3D map at an even and at an odd offset', () => {
    const cloud = decodeFrame(bytes('cloud'), nameOf, 0);
    expect(Array.from(int16(cloud.payload as Uint8Array))).toEqual([200, -150, 32767]);
    const map = decodeFrame(bytes('map_cloud'), nameOf, 0);
    expect(map.stream).toBe('map_cloud');
    expect(map.description).toEqual({ n: 2, of: 9, scale_m: 0.02 });
    expect(Array.from(int16(map.payload as Uint8Array))).toEqual([-1, 258, -32767, 772, 0, 5]);
    expect((cloud.payload as Uint8Array).byteOffset % 2).not.toBe((map.payload as Uint8Array).byteOffset % 2);
  });

  it('reads a picture frame and the largest sequence number', () => {
    const picture = decodeFrame(bytes('picture'), nameOf, 0);
    expect(picture.stream).toBe('rgb');
    expect(picture.kind).toBe(KIND.JPEG);
    expect(picture.sequence).toBe(4294967295);
    expect(Array.from(picture.payload as Uint8Array)).toEqual([0xff, 0xd8, 0xff, 0xd9]);
    expect(picture.size).toBe(bytes('picture').byteLength);
  });

  it('refuses what is not a frame of this version', () => {
    expect(() => decodeFrame(new ArrayBuffer(4), nameOf, 0)).toThrow('shorter');
    const wrong = new Uint8Array(bytes('status'));
    wrong[0] = 9;
    expect(() => decodeFrame(wrong.buffer, nameOf, 0)).toThrow('version 9');
    const cut = bytes('map_cloud').slice(0, 20);
    expect(() => decodeFrame(cut, nameOf, 0)).toThrow('longer than the frame');
  });

  it('names a stream it was not told about by its number', () => {
    expect(decodeFrame(bytes('map_cloud'), () => undefined, 0).stream).toBe('stream 30');
  });
});
