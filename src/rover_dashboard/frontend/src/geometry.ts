// Plane geometry of the top-down views. Rover axes: x ahead, y to the left. On the screen ahead is up.

export type Pose = [number, number, number]; // x, y, yaw of a frame in another one
export type Matrix = [number, number, number, number, number, number]; // canvas transform a b c d e f

export interface View {
  cx: number; // screen position of the rover's origin
  cy: number;
  scale: number; // pixels per metre
  /** the view turned about the rover by this angle (rad): 0 = ahead is up (ROVER UP); the rover's yaw in a
   *  fixed frame = that frame's x axis is up (MAP UP) */
  turn?: number;
}

/** Screen position of a point given in the rover's frame. */
export function toScreen(view: View, x: number, y: number): [number, number] {
  const turn = view.turn ?? 0;
  if (turn) {
    const cos = Math.cos(turn);
    const sin = Math.sin(turn);
    [x, y] = [cos * x - sin * y, sin * x + cos * y];
  }
  return [view.cx - y * view.scale, view.cy - x * view.scale];
}

/** A point of another frame in the rover's frame; `rover` is the rover's pose in that frame. */
export function intoRover(rover: Pose, x: number, y: number): [number, number] {
  const cos = Math.cos(rover[2]);
  const sin = Math.sin(rover[2]);
  const dx = x - rover[0];
  const dy = y - rover[1];
  return [cos * dx + sin * dy, -sin * dx + cos * dy];
}

/** A point given in a frame that sits at `mount` in the rover's frame (a sensor), in the rover's frame. */
export function fromMount(mount: Pose, x: number, y: number): [number, number] {
  const cos = Math.cos(mount[2]);
  const sin = Math.sin(mount[2]);
  return [mount[0] + cos * x - sin * y, mount[1] + sin * x + cos * y];
}

/**
 * Canvas transform under which a grid can be drawn in its own cells: cell (column, row) of a grid with its
 * corner at (originX, originY) and cells of `cell` metres, in a frame in which the rover stands at `rover`.
 */
export function gridMatrix(view: View, rover: Pose, originX: number, originY: number, cell: number): Matrix {
  const yaw = rover[2] - (view.turn ?? 0); // a turned view turns the grid the other way
  const cos = Math.cos(yaw);
  const sin = Math.sin(yaw);
  const s = view.scale;
  const dx = originX - rover[0];
  const dy = originY - rover[1];
  return [
    s * sin * cell,
    -s * cos * cell,
    -s * cos * cell,
    -s * sin * cell,
    view.cx + s * sin * dx - s * cos * dy,
    view.cy - s * cos * dx - s * sin * dy,
  ];
}

export function applyMatrix(m: Matrix, x: number, y: number): [number, number] {
  return [m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]];
}

/** The cells of a run-length coded grid at or above `threshold`, as spans [column, row, length, ...]. */
export function spans(runs: number[], width: number, threshold: number): number[] {
  const found: number[] = [];
  let index = 0;
  for (let i = 0; i + 1 < runs.length; i += 2) {
    const value = runs[i];
    let left = runs[i + 1];
    if (value >= threshold) {
      let start = index;
      while (left > 0) {
        const column = start % width;
        const length = Math.min(left, width - column);
        found.push(column, Math.floor(start / width), length);
        start += length;
        left -= length;
      }
    }
    index += runs[i + 1];
  }
  return found;
}

/** A round spacing (m) of the metre grid of a view that shows `range` metres from the middle to the nearer
 *  edge: at most six lines on that way. */
export function ringStep(range: number): number {
  for (const step of [0.5, 1, 2, 5, 10, 20]) if (range / step <= 6) return step;
  return 50;
}

/** The length (m) of a scale bar for a view of `scale` pixels per metre: the longest round length that is
 *  at most `widest` pixels long (the shortest there is, when even that is longer). */
export function scaleBar(scale: number, widest = 140): number {
  const lengths = [0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500];
  let best = lengths[0];
  for (const length of lengths) if (length * scale <= widest) best = length;
  return best;
}

/** The whole steps that cover `centre` - `reach` .. `centre` + `reach`: [first, last] as counts of `step`,
 *  at most `most` of them (a view zoomed far out does not draw thousands of lines). */
export function stepsAround(centre: number, reach: number, step: number, most = 400): [number, number] {
  let first = Math.floor((centre - reach) / step);
  let last = Math.ceil((centre + reach) / step);
  if (last - first > most) {
    const middle = Math.round(centre / step);
    first = middle - most / 2;
    last = middle + most / 2;
  }
  return [first, last];
}

export interface KnownPoses {
  base_in: Record<string, [number, number, number] | null>; // the rover in the fixed frames
  in_base: Record<string, [number, number, number, number] | null>; // sensors on the rover: x, y, z, yaw
}

/**
 * How points given in `frame` are brought into the frame a view is drawn in, or null when no transform is
 * known. Nothing is assumed: without a transform the data is left out and the view says so.
 */
export function placer(
  frame: string,
  viewFrame: string,
  base: string,
  poses: KnownPoses | undefined,
): ((x: number, y: number) => [number, number]) | null {
  if (frame === viewFrame) return (x, y) => [x, y];
  if (viewFrame !== base || !poses) return null;
  const rover = poses.base_in[frame];
  if (rover) return (x, y) => intoRover(rover, x, y);
  const mount = poses.in_base[frame];
  if (mount) return (x, y) => fromMount([mount[0], mount[1], mount[3]], x, y);
  return null;
}

/** How far a MAP UP view is turned: the rover's yaw in the first of the fixed frames that has it (the map,
 *  else the odometry's frame), with that frame's name; null when the rover's pose is in none of them. */
export function mapTurn(poses: KnownPoses | undefined, frames: string[]): { turn: number; frame: string } | null {
  for (const frame of frames) {
    const pose = poses?.base_in[frame];
    if (pose) return { turn: pose[2], frame };
  }
  return null;
}

/** Where the view's origin is in the frame of a grid, or null when no transform is known. */
export function roverInGrid(frame: string, viewFrame: string, base: string, poses: KnownPoses | undefined): Pose | null {
  if (frame === viewFrame) return [0, 0, 0];
  if (viewFrame !== base || !poses) return null;
  return poses.base_in[frame] ?? null;
}
