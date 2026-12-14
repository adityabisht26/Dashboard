import { useState } from 'react';
import { C } from '../colours';
import { fixed } from '../format';
import { ringStep, stepsAround } from '../geometry';
import { int16, type Frame } from '../link/protocol';
import type { CloudDescription, MapCloudDescription } from '../link/types';
import { Canvas } from './basics';

/** Where a cloud is turned about and how large it is: the depth camera's cloud about the middle of what it
 *  sees ahead; the 3D map about the middle of its box. */
export function cloudFrame(points: Int16Array, scale: number, map: MapCloudDescription | null): { centre: [number, number, number]; size: number } {
  if (map?.low && map.high) {
    const { low, high } = map;
    return {
      centre: [(low[0] + high[0]) / 2, (low[1] + high[1]) / 2, (low[2] + high[2]) / 2],
      size: Math.max(1, high[0] - low[0], high[1] - low[1], high[2] - low[2]),
    };
  }
  let far = 1;
  for (let i = 0; i < points.length; i += 3) far = Math.max(far, points[i] * scale);
  return { centre: [far / 2, 0, 0], size: far };
}

/** The order in which points are drawn so that the near ones cover the far ones: their numbers, farthest
 *  first. `depth` grows away from the eye. A counting sort over 256 steps of depth: fast for 100 000 points. */
export function farFirst(depth: Float32Array): Uint32Array {
  const count = depth.length;
  const order = new Uint32Array(count);
  if (!count) return order;
  let low = Infinity;
  let high = -Infinity;
  for (let i = 0; i < count; i++) {
    if (depth[i] < low) low = depth[i];
    if (depth[i] > high) high = depth[i];
  }
  const span = high - low || 1;
  const steps = 256;
  const step = new Uint8Array(count);
  const starts = new Uint32Array(steps + 1);
  for (let i = 0; i < count; i++) {
    step[i] = steps - 1 - Math.min(steps - 1, Math.floor(((depth[i] - low) / span) * steps)); // 0 = farthest
    starts[step[i] + 1]++;
  }
  for (let s = 0; s < steps; s++) starts[s + 1] += starts[s];
  for (let i = 0; i < count; i++) order[starts[step[i]]++] = i;
  return order;
}

const HUES = 32;
const SHADES = 4;
/** Colours by a share 0 .. 1 (height, or distance) in HUES steps, each in SHADES of lightness: the far points
 *  of a cloud are drawn darker, which is what makes its shape readable. */
function palette(first: number, last: number): string[][] {
  return Array.from({ length: HUES }, (_, h) =>
    Array.from({ length: SHADES }, (_, s) => `hsl(${Math.round(first + ((last - first) * h) / (HUES - 1))}, 85%, ${Math.round(62 - (26 * s) / (SHADES - 1))}%)`),
  );
}
const BY_HEIGHT = palette(230, 30); // blue low, red high
const BY_DISTANCE = palette(20, 220);
const FIRST_TURN: [number, number] = [0.6, 0.55];

/**
 * One point cloud, turned with the mouse and zoomed with the wheel, seen from above and behind: the depth
 * camera's (camera axes: x ahead, y left, z up; colour = distance) or the 3D map (its frame's axes; colour =
 * height, a metre grid under it), with the rover where the map says it is. Near points cover far ones and far
 * ones are darker. `cell`: the size of a cell of the 3D map (m): a point is drawn that large.
 */
export function CloudView({ frame, map = false, rover = null, cell = 0.05 }: { frame: Frame<Uint8Array, CloudDescription | MapCloudDescription>; map?: boolean; rover?: [number, number, number] | null; cell?: number }) {
  const [turn, setTurn] = useState<[number, number]>(FIRST_TURN); // around the vertical, and the tilt down
  const [zoomed, setZoomed] = useState(1);
  const points = int16(frame.payload);
  const scale = frame.description.scale_m;
  const described = map ? (frame.description as MapCloudDescription) : null;
  const draw = (g: CanvasRenderingContext2D, width: number, height: number) => {
    g.fillStyle = C.back;
    g.fillRect(0, 0, width, height);
    g.font = '11px ui-monospace, "DejaVu Sans Mono", monospace';
    const [yaw, tilt] = turn;
    const cy = Math.cos(yaw);
    const sy = Math.sin(yaw);
    const ct = Math.cos(tilt);
    const st = Math.sin(tilt);
    const { centre, size } = cloudFrame(points, scale, described);
    const zoom = (Math.min(width, height) / (1.3 * size)) * zoomed;
    const low = described?.low?.[2] ?? 0;
    const tall = Math.max(0.1, (described?.high?.[2] ?? 1) - low);
    // the eye is above and behind: what is farther ahead is higher on the screen, what is taller too
    const project = (px: number, py: number, pz: number): [number, number, number] => {
      const x = px - centre[0];
      const y = py - centre[1];
      const z = pz - centre[2];
      const ahead = cy * x - sy * y;
      const left = sy * x + cy * y;
      return [width / 2 - left * zoom, height / 2 - (st * ahead + ct * z) * zoom, ct * ahead - st * z];
    };

    if (described?.low && described.high) {
      // a metre grid on the floor of the map's box
      const step = ringStep(size / 2);
      const [x0, x1] = stepsAround((described.low[0] + described.high[0]) / 2, (described.high[0] - described.low[0]) / 2, step, 80);
      const [y0, y1] = stepsAround((described.low[1] + described.high[1]) / 2, (described.high[1] - described.low[1]) / 2, step, 80);
      g.strokeStyle = 'rgba(72, 212, 196, 0.16)';
      g.lineWidth = 1;
      g.beginPath();
      const line = (ax: number, ay: number, bx: number, by: number) => {
        const [sx, sy_] = project(ax * step, ay * step, low);
        const [ex, ey] = project(bx * step, by * step, low);
        g.moveTo(sx, sy_);
        g.lineTo(ex, ey);
      };
      for (let k = x0; k <= x1; k++) line(k, y0, k, y1);
      for (let k = y0; k <= y1; k++) line(x0, k, x1, k);
      g.stroke();
      g.fillStyle = C.dim;
      const [gx, gy] = project(x0 * step, y0 * step, low);
      g.fillText(`grid ${fixed(step, step < 1 ? 1 : 0)} m`, gx + 6, gy - 4);
    }

    const count = Math.floor(points.length / 3);
    const sx = new Float32Array(count);
    const sy_ = new Float32Array(count);
    const depth = new Float32Array(count);
    const hue = new Uint8Array(count);
    for (let i = 0; i < count; i++) {
      const px = points[3 * i] * scale;
      const pz = points[3 * i + 2] * scale;
      const [x, y, d] = project(px, points[3 * i + 1] * scale, pz);
      sx[i] = x;
      sy_[i] = y;
      depth[i] = d;
      const share = map ? (pz - low) / tall : px / size;
      hue[i] = Math.round(Math.min(1, Math.max(0, share)) * (HUES - 1));
    }
    const order = farFirst(depth);
    const farthest = count ? depth[order[0]] : 0;
    const span = count ? farthest - depth[order[count - 1]] || 1 : 1;
    const colours = map ? BY_HEIGHT : BY_DISTANCE;
    const dot = map ? Math.max(2, Math.min(16, Math.ceil(cell * zoom))) : zoom > 160 ? 3 : 2;
    let last = '';
    for (let n = 0; n < count; n++) {
      const i = order[n];
      const shade = Math.min(SHADES - 1, Math.floor(((depth[i] - (farthest - span)) / span) * SHADES));
      const colour = colours[hue[i]][shade];
      if (colour !== last) {
        g.fillStyle = colour;
        last = colour;
      }
      g.fillRect(sx[i] - dot / 2, sy_[i] - dot / 2, dot, dot);
    }

    if (rover) {
      const [x, y] = project(...rover);
      g.strokeStyle = C.bright;
      g.lineWidth = 2;
      g.beginPath();
      g.arc(x, y, 7, 0, 2 * Math.PI);
      g.stroke();
      g.fillStyle = C.bright;
      g.fillText('rover', x + 10, y + 4);
    }
    if (described?.low && described.high) {
      // the legend of the heights
      const top = 14;
      const tallBar = Math.min(150, height - 60);
      const colour = g.createLinearGradient(0, top + tallBar, 0, top);
      for (let h = 0; h < HUES; h++) colour.addColorStop(h / (HUES - 1), BY_HEIGHT[h][0]);
      g.fillStyle = colour;
      g.fillRect(width - 22, top, 10, tallBar);
      g.fillStyle = C.bright;
      g.textAlign = 'right';
      g.fillText(`${fixed(described.high[2], 2)} m`, width - 28, top + 9);
      g.fillText(`${fixed(described.low[2], 2)} m`, width - 28, top + tallBar);
      g.fillStyle = C.dim;
      g.fillText('height', width - 28, top + tallBar / 2 + 4);
      g.textAlign = 'left';
    }
    g.fillStyle = C.dim;
    const what = described
      ? `${described.n} of ${described.of} points of the 3D map · frame ${described.frame} · colour = height`
      : `${frame.description.n} points · camera axes (x ahead, y left, z up) · colour = distance`;
    g.fillText(`${what} · drag to turn · wheel to zoom · double click: first view`, 8, height - 8);
  };
  return (
    <Canvas
      draw={draw}
      onDrag={(dx, dy) => setTurn(([yaw, tilt]) => [yaw + dx * 0.01, Math.max(-0.2, Math.min(1.5, tilt + dy * 0.01))])}
      onWheel={(deltaY) => setZoomed((value) => Math.min(20, Math.max(0.3, value * (deltaY > 0 ? 1 / 1.15 : 1.15))))}
      onReset={() => {
        setTurn(FIRST_TURN);
        setZoomed(1);
      }}
    />
  );
}
