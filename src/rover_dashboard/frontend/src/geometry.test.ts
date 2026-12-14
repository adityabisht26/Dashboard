import { describe, expect, it } from 'vitest';
import { applyMatrix, fromMount, gridMatrix, intoRover, mapTurn, placer, ringStep, roverInGrid, scaleBar, spans, stepsAround, toScreen, type Pose, type View } from './geometry';

const view: View = { cx: 400, cy: 300, scale: 50 };
const close = (a: number[], b: number[]) => a.forEach((value, i) => expect(value).toBeCloseTo(b[i], 6));

describe('the view from above', () => {
  it('puts ahead at the top and left on the left', () => {
    expect(toScreen(view, 0, 0)).toEqual([400, 300]);
    expect(toScreen(view, 2, 0)).toEqual([400, 200]); // 2 m ahead: up
    expect(toScreen(view, 0, 1)).toEqual([350, 300]); // 1 m to the left: left
  });

  it('brings a point of a fixed frame into the rover frame', () => {
    const rover: Pose = [10, 5, Math.PI / 2]; // at (10, 5), facing +y
    close(intoRover(rover, 10, 8), [3, 0]); // 3 m further along +y: straight ahead
    close(intoRover(rover, 8, 5), [0, 2]); // towards -x: on the rover's left
  });

  it('brings a point of a sensor into the rover frame', () => {
    const mount: Pose = [0.3, 0.1, Math.PI]; // looks backwards
    close(fromMount(mount, 2, 0), [-1.7, 0.1]);
    close(fromMount([0.3, 0, 0], 2, 1), [2.3, 1]);
  });

  it('draws a grid cell where its centre would be put point by point', () => {
    const rover: Pose = [3.2, -1.4, 0.7];
    const matrix = gridMatrix(view, rover, -6, -6, 0.05);
    for (const [column, row] of [[0, 0], [120, 120], [239, 17], [60.5, 200.5]]) {
      const expected = toScreen(view, ...intoRover(rover, -6 + column * 0.05, -6 + row * 0.05));
      close(applyMatrix(matrix, column, row), expected);
    }
  });

  it('turns the view MAP UP so that the x axis of the map is up, grids and points alike', () => {
    const rover: Pose = [3, 2, Math.PI / 2]; // in the map at (3, 2), facing the map's +y
    const turned: View = { ...view, turn: rover[2] };
    // a point 2 m ahead of the rover is 2 m along the map's +y: left on the screen when the map's x is up
    close(toScreen(turned, 2, 0), [300, 300]);
    close(toScreen(turned, 0, 1), [400, 350]); // 1 m to the rover's left is the map's -x: down
    const matrix = gridMatrix(turned, rover, -6, -6, 0.05);
    for (const [column, row] of [[0, 0], [120, 60], [239, 17]]) {
      const expected = toScreen(turned, ...intoRover(rover, -6 + column * 0.05, -6 + row * 0.05));
      close(applyMatrix(matrix, column, row), expected);
    }
    // the map's own axes: +x straight up, +y to the left, whatever the rover's heading
    const origin = applyMatrix(matrix, 120, 120); // the map's (0, 0)
    close(applyMatrix(matrix, 140, 120), [origin[0], origin[1] - 50]); // 1 m along +x: up
    close(applyMatrix(matrix, 120, 140), [origin[0] - 50, origin[1]]); // 1 m along +y: left
  });

  it('takes the turn of MAP UP from the map, else from the odometry, else none', () => {
    const poses = { base_in: { map: null, odom: [1, 0, 0.3] as [number, number, number] }, in_base: {} };
    expect(mapTurn(poses, ['map', 'odom'])).toEqual({ turn: 0.3, frame: 'odom' });
    expect(mapTurn({ ...poses, base_in: { ...poses.base_in, map: [0, 0, -1] } }, ['map', 'odom'])).toEqual({ turn: -1, frame: 'map' });
    expect(mapTurn({ base_in: {}, in_base: {} }, ['map', 'odom'])).toBeNull();
    expect(mapTurn(undefined, ['map'])).toBeNull();
  });

  it('lists the cells of a run-length coded grid as spans, row by row', () => {
    // 4 columns: row 0 = 0 0 100 100, row 1 = 100 0 0 50, row 2 = 100 100 100 100
    const runs = [0, 2, 100, 3, 0, 2, 50, 1, 100, 4];
    expect(spans(runs, 4, 100)).toEqual([2, 0, 2, 0, 1, 1, 0, 2, 4]);
    expect(spans(runs, 4, 1)).toEqual([2, 0, 2, 0, 1, 1, 3, 1, 1, 0, 2, 4]);
    expect(spans([0, 16], 4, 1)).toEqual([]);
  });

  it('places data only where a transform is known', () => {
    const poses = { base_in: { odom: [1, 0, 0] as [number, number, number], map: null }, in_base: { camera_link: [0.2, 0, 0.5, 0] as [number, number, number, number], other: null } };
    expect(placer('base_link', 'base_link', 'base_link', poses)!(1, 2)).toEqual([1, 2]);
    close(placer('odom', 'base_link', 'base_link', poses)!(3, 0), [2, 0]);
    close(placer('camera_link', 'base_link', 'base_link', poses)!(1, 0), [1.2, 0]);
    expect(placer('map', 'base_link', 'base_link', poses)).toBeNull(); // no transform: not shown
    expect(placer('other', 'base_link', 'base_link', poses)).toBeNull();
    expect(placer('odom', 'base_link', 'base_link', undefined)).toBeNull();
    expect(placer('camera_link', 'camera_link', 'base_link', undefined)!(1, 2)).toEqual([1, 2]); // the bench: its own frame
    expect(placer('base_link', 'camera_link', 'base_link', poses)).toBeNull();
    expect(roverInGrid('odom', 'base_link', 'base_link', poses)).toEqual([1, 0, 0]);
    expect(roverInGrid('base_link', 'base_link', 'base_link', poses)).toEqual([0, 0, 0]);
    expect(roverInGrid('map', 'base_link', 'base_link', poses)).toBeNull();
  });

  it('chooses round rings', () => {
    expect(ringStep(3)).toBe(0.5);
    expect(ringStep(6)).toBe(1);
    expect(ringStep(10)).toBe(2);
    expect(ringStep(30)).toBe(5);
    expect(ringStep(100)).toBe(20);
  });
});

describe('the metre grid and the scale bar of the map', () => {
  it('takes the longest round length that fits for the scale bar', () => {
    expect(scaleBar(40)).toBe(2); // 40 px per metre: 2 m = 80 px, 5 m would be 200 px
    expect(scaleBar(140)).toBe(1);
    expect(scaleBar(3)).toBe(20);
    expect(scaleBar(5000)).toBe(0.1); // zoomed in further than the shortest bar: the shortest
  });

  it('covers what is in view with whole steps, and not with thousands of them', () => {
    expect(stepsAround(0, 5, 2)).toEqual([-3, 3]);
    expect(stepsAround(10.5, 1, 0.5)).toEqual([19, 23]);
    const [first, last] = stepsAround(100, 1e6, 0.5);
    expect(last - first).toBe(400);
    expect((first + last) / 2).toBe(200); // still around the middle
  });
});
