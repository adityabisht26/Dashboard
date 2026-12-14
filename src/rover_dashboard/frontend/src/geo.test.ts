import { describe, expect, it } from 'vitest';
import { compassPoint, distanceBearing, distanceText, latLonText, localMetres, niceStep } from './geo';

// made-up places, for the arithmetic only
const LAT = 28.6139;
const LON = 77.209;

describe('places on the globe', () => {
  it('measures a step north and east as gps.py does', () => {
    const [east, north] = localMetres(LAT, LON, LAT + 0.001, LON);
    expect(east).toBeCloseTo(0, 6);
    expect(north).toBeCloseTo(111.195, 2);
    const [eastOnly, northNone] = localMetres(LAT, LON, LAT, LON + 0.001);
    expect(northNone).toBeCloseTo(0, 6);
    expect(eastOnly).toBeCloseTo(111.195 * Math.cos((LAT * Math.PI) / 180), 2);
  });

  it('keeps the longitude difference short across the date line', () => {
    const [east] = localMetres(0, 179.9999, 0, -179.9999);
    expect(east).toBeCloseTo(22.239, 2);
  });

  it('gives distance and bearing along the compass', () => {
    const [north, toNorth] = distanceBearing(LAT, LON, LAT + 0.001, LON);
    expect(north).toBeCloseTo(111.195, 2);
    expect(toNorth).toBeCloseTo(0, 6);
    const [, toEast] = distanceBearing(LAT, LON, LAT, LON + 0.001);
    expect(toEast).toBeCloseTo(90, 2);
    const [, toSouthWest] = distanceBearing(LAT, LON, LAT - 0.001, LON - 0.001 / Math.cos((LAT * Math.PI) / 180));
    expect(toSouthWest).toBeCloseTo(225, 1);
    const [nothing] = distanceBearing(LAT, LON, LAT, LON);
    expect(nothing).toBe(0);
  });

  it('chooses lengths for the scale bar', () => {
    expect(niceStep(7)).toBe(5);
    expect(niceStep(19)).toBe(10);
    expect(niceStep(240)).toBe(200);
    expect(niceStep(0.3)).toBeCloseTo(0.2, 9);
    expect(niceStep(0)).toBe(1);
  });

  it('writes places and distances as they are read', () => {
    expect(latLonText(28.6139012, -77.2090034)).toBe('28.6139012° N, 77.2090034° W');
    expect(latLonText(null, 1)).toBe('—');
    expect(compassPoint(0)).toBe('N');
    expect(compassPoint(359)).toBe('N');
    expect(compassPoint(134)).toBe('SE');
    expect(compassPoint(-90)).toBe('W');
    expect(distanceText(8.44)).toBe('8.4 m');
    expect(distanceText(126.4)).toBe('126 m');
    expect(distanceText(1240)).toBe('1.24 km');
    expect(distanceText(null)).toBe('—');
  });
});
