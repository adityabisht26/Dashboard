import { useState } from 'react';
import { C } from '../colours';
import { fixed } from '../format';
import { applyMatrix, gridMatrix, placer, ringStep, roverInGrid, scaleBar, spans, stepsAround, toScreen, type KnownPoses, type Pose, type View } from '../geometry';
import type { Costmap, MissionObject, NoGo, ObstacleRow, Sighting } from '../link/types';
import type { GridPicture } from '../terrain';
import { Canvas } from './basics';

export interface Layers {
  map?: GridPicture | null; // RTAB-Map's occupancy grid
  walls?: GridPicture | null; // its occupied cells alone, drawn again over the costmaps
  globalCostmap?: GridPicture | null; // Nav2's global costmap
  costmap?: NonNullable<Costmap['grid']> | null; // Nav2's local costmap, run-length coded
  terrain?: GridPicture | null; // the depth camera's terrain grid
  noGo?: NoGo | null;
  path?: { frame: string; points_cm: number[] } | null; // the map's path: where the rover has been
  obstacles?: { frame: string; rows: ObstacleRow[] }[];
  objects?: { frame: string; objects: MissionObject[] } | null;
  markers?: { frame: string; rows: Sighting[] } | null;
}

interface Props extends Layers {
  range: number; // metres from the middle to the nearer edge
  viewFrame: string; // the frame the view is drawn in: the rover's, or a sensor's on the bench
  base: string;
  poses?: KnownPoses;
  ahead?: number; // share of the height that lies behind the rover (0.5 = rover in the middle)
  /** MAP UP: the view turned by the rover's yaw in `frame`, so that the x axis of that frame is up */
  turn?: { turn: number; frame: string } | null;
  /** the fixed frames (the map's, the odometry's): the metre grid lies in the first of them in which the
   *  rover's pose is known, so that it stays on the ground while the rover moves; in none: around the rover */
  fixed?: string[];
  /** given: the view is moved by dragging and zoomed with the wheel, which asks for a new range here */
  onRange?: (range: number) => void;
}

const NEAREST = 1; // m: the wheel zooms in to this range
const FARTHEST = 200;

/**
 * The view from above, as a map: a metre grid, a scale bar, the rover in the middle with ahead up (or, MAP
 * UP, the map's x axis). Every layer is placed with the transforms the rover reports; a layer whose frame
 * cannot be reached is left out and named in the corner.
 */
export function TopDown(props: Props) {
  const { range, viewFrame, base, poses } = props;
  const turn = props.turn?.turn ?? 0;
  const [moved, setMoved] = useState<[number, number]>([0, 0]); // the view dragged: metres to the right and down
  const scaleNow = { current: 1 }; // pixels per metre of the last drawing, for the drag
  const draw = (g: CanvasRenderingContext2D, width: number, height: number) => {
    const behind = props.ahead ?? 0.5;
    const scale = Math.min(width / 2, height * (1 - behind)) / range;
    scaleNow.current = scale;
    const view: View = { cx: width / 2 + moved[0] * scale, cy: height * (1 - behind) + moved[1] * scale, scale, turn };
    const missing: string[] = [];
    const place = (frame: string, what: string) => {
      const found = placer(frame, viewFrame, base, poses);
      if (!found) missing.push(`${what} (frame ${frame})`);
      return found;
    };

    g.fillStyle = C.back;
    g.fillRect(0, 0, width, height);

    const grid = (frame: string, x: number, y: number, cell: number, what: string) => {
      const rover = roverInGrid(frame, viewFrame, base, poses);
      if (!rover) {
        missing.push(`${what} (frame ${frame})`);
        return null;
      }
      return gridMatrix(view, rover, x, y, cell);
    };
    const picture = (shown: GridPicture | null | undefined, what: string) => {
      if (!shown) return;
      const { picture: made, d } = shown;
      const m = grid(d.frame, d.x, d.y, d.res, what);
      if (!m) return;
      g.save();
      g.transform(...m);
      g.transform(1, 0, 0, -1, 0, d.h); // the picture has the grid's last row at the top
      g.imageSmoothingEnabled = view.scale * d.res < 1; // sharp cells; smoothed only when a cell is under a pixel
      g.drawImage(made, 0, 0, d.w, d.h);
      g.restore();
    };

    picture(props.map, 'map');
    picture(props.globalCostmap, 'global costmap');
    picture(props.terrain, 'terrain grid');
    if (props.costmap) {
      const map = props.costmap;
      const m = grid(map.frame, map.x, map.y, map.res, 'local costmap');
      if (m) {
        g.save();
        g.transform(...m);
        const draw_ = (threshold: number, colour: string) => {
          g.fillStyle = colour;
          const found = spans(map.runs, map.w, threshold);
          for (let i = 0; i < found.length; i += 3) g.fillRect(found[i], found[i + 1], found[i + 2], 1);
        };
        draw_(1, 'rgba(255, 186, 80, 0.10)'); // inflated cost
        draw_(99, 'rgba(255, 98, 98, 0.30)'); // the rover would touch it, or lethal
        g.strokeStyle = C.line;
        g.lineWidth = 1 / (view.scale * map.res);
        g.strokeRect(0, 0, map.w, map.h);
        g.restore();
      }
    }
    picture(props.walls, 'map');

    // the metre grid: in a fixed frame when the rover's pose in one is known, else around the rover
    const step = ringStep(range);
    const fixedFrame = (props.fixed ?? []).find((frame) => roverInGrid(frame, viewFrame, base, poses));
    const origin: Pose = (fixedFrame && roverInGrid(fixedFrame, viewFrame, base, poses)) || [0, 0, 0];
    const lines = gridMatrix(view, origin, 0, 0, step); // under it, one unit is one step of the grid
    const reach = Math.max(...[[0, 0], [width, 0], [0, height], [width, height]].map(([x, y]) => Math.hypot(x - view.cx, y - view.cy))) / view.scale;
    const [x0, x1] = stepsAround(origin[0], reach, step);
    const [y0, y1] = stepsAround(origin[1], reach, step);
    g.font = '11px ui-monospace, "DejaVu Sans Mono", monospace';
    g.lineWidth = 1;
    const line = (ax: number, ay: number, bx: number, by: number) => {
      g.moveTo(...applyMatrix(lines, ax, ay));
      g.lineTo(...applyMatrix(lines, bx, by));
    };
    g.strokeStyle = 'rgba(72, 212, 196, 0.11)';
    g.beginPath();
    for (let k = x0; k <= x1; k++) line(k, y0, k, y1);
    for (let k = y0; k <= y1; k++) line(x0, k, x1, k);
    g.stroke();
    if (fixedFrame) {
      // where that frame began (the map: where mapping started)
      const [sx, sy] = applyMatrix(lines, 0, 0);
      g.strokeStyle = C.dim;
      g.beginPath();
      g.moveTo(sx - 7, sy);
      g.lineTo(sx + 7, sy);
      g.moveTo(sx, sy - 7);
      g.lineTo(sx, sy + 7);
      g.stroke();
      g.fillStyle = C.dim;
      g.fillText(`${fixedFrame} origin`, sx + 9, sy + 14);
    }

    if (props.path && props.path.points_cm.length >= 4) {
      const to = place(props.path.frame, 'path');
      if (to) {
        const points = props.path.points_cm;
        g.strokeStyle = C.path;
        g.lineWidth = 2;
        g.beginPath();
        for (let i = 0; i < points.length; i += 2) {
          const [sx, sy] = toScreen(view, ...to(points[i] / 100, points[i + 1] / 100));
          if (i) g.lineTo(sx, sy);
          else g.moveTo(sx, sy);
        }
        g.stroke();
      }
    }
    if (props.noGo && props.noGo.cells_cm.length) {
      const to = place(props.noGo.frame, 'no-go cells');
      if (to) {
        const size = Math.max(2, props.noGo.cell_m * view.scale);
        g.fillStyle = 'rgba(255, 59, 59, 0.85)';
        const cells = props.noGo.cells_cm;
        for (let i = 0; i < cells.length; i += 2) {
          const [sx, sy] = toScreen(view, ...to(cells[i] / 100, cells[i + 1] / 100));
          g.fillRect(sx - size / 2, sy - size / 2, size, size);
        }
      }
    }
    for (const list of props.obstacles ?? []) {
      const to = place(list.frame, 'obstacles');
      if (!to) continue;
      for (const row of list.rows) {
        const [x, y, , ex, ey, , , , , , kind] = row;
        const corners = [
          [x - ex / 2, y - ey / 2],
          [x + ex / 2, y - ey / 2],
          [x + ex / 2, y + ey / 2],
          [x - ex / 2, y + ey / 2],
        ].map(([px, py]) => toScreen(view, ...to(px, py)));
        g.beginPath();
        corners.forEach(([sx, sy], i) => (i ? g.lineTo(sx, sy) : g.moveTo(sx, sy)));
        g.closePath();
        g.strokeStyle = C.depth;
        g.lineWidth = 2;
        g.setLineDash(kind === 1 ? [4, 3] : []); // a drop is drawn dashed
        g.stroke();
        g.setLineDash([]);
        const [sx, sy] = toScreen(view, ...to(x, y));
        g.fillStyle = C.depth;
        g.fillRect(sx - 2, sy - 2, 4, 4);
      }
    }
    if (props.markers) {
      const to = place(props.markers.frame, 'delivery markers');
      if (to) {
        for (const marker of props.markers.rows) {
          if (marker.range === null) continue; // a bearing without a range has no place on the ground
          const [sx, sy] = toScreen(view, ...to(marker.x, marker.y));
          g.strokeStyle = C.object;
          g.lineWidth = 2;
          g.beginPath();
          g.moveTo(sx, sy - 7);
          g.lineTo(sx + 7, sy);
          g.lineTo(sx, sy + 7);
          g.lineTo(sx - 7, sy);
          g.closePath();
          g.stroke();
          g.fillStyle = C.object;
          g.textAlign = 'right'; // to the left of the sign: the label of the mission object it became is on the right
          g.fillText(marker.cls, sx - 11, sy + 4);
          g.textAlign = 'left';
        }
      }
    }
    if (props.objects && props.objects.objects.length) {
      const to = place(props.objects.frame, 'mission objects');
      if (to) {
        for (const object of props.objects.objects) {
          const [sx, sy] = toScreen(view, ...to(object.x, object.y));
          g.fillStyle = C.object;
          g.beginPath();
          g.arc(sx, sy, 5, 0, 2 * Math.PI);
          g.fill();
          g.fillText(`${object.id} ${object.cls}`, sx + 8, sy + 4);
        }
      }
    }

    // the rover: a mark, not to scale, pointing where it heads, with a dark rim so that it shows on the map
    g.save();
    g.translate(view.cx, view.cy);
    g.rotate(-turn);
    g.beginPath();
    g.moveTo(0, -12);
    g.lineTo(8, 9);
    g.lineTo(0, 4);
    g.lineTo(-8, 9);
    g.closePath();
    g.fillStyle = C.accent;
    g.fill();
    g.strokeStyle = C.back;
    g.lineWidth = 1.5;
    g.stroke();
    g.restore();

    // the scale bar
    const length = scaleBar(view.scale, Math.min(140, width / 3));
    const right = width - 12;
    const left = right - length * view.scale;
    g.strokeStyle = C.bright;
    g.lineWidth = 1.5;
    g.beginPath();
    g.moveTo(left, height - 16);
    g.lineTo(left, height - 10);
    g.lineTo(right, height - 10);
    g.lineTo(right, height - 16);
    g.stroke();
    g.fillStyle = C.bright;
    g.textAlign = 'right';
    g.fillText(`${fixed(length, length < 1 ? 1 : 0)} m`, right, height - 21);
    g.textAlign = 'left';

    g.fillStyle = C.dim;
    const up = props.turn ? `MAP UP: the x axis of ${props.turn.frame} is up` : `frame ${viewFrame} · ahead is up`;
    const how = props.onRange ? (moved[0] || moved[1] ? ' · double click: back to the rover' : ' · drag to move · wheel to zoom') : '';
    g.fillText(`${up} · grid ${fixed(step, step < 1 ? 1 : 0)} m${how}`, 8, height - 8);
    g.fillStyle = C.warn;
    [...new Set(missing)].forEach((entry, i) => g.fillText(`not shown, no transform: ${entry}`, 8, 16 + 14 * i));
  };
  if (!props.onRange) return <Canvas draw={draw} />;
  return (
    <Canvas
      draw={draw}
      onDrag={(dx, dy) => setMoved(([x, y]) => [x + dx / scaleNow.current, y + dy / scaleNow.current])}
      onWheel={(deltaY) => props.onRange?.(Math.min(FARTHEST, Math.max(NEAREST, range * (deltaY > 0 ? 1.15 : 1 / 1.15))))}
      onReset={() => setMoved([0, 0])}
    />
  );
}
