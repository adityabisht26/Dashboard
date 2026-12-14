import { describe, expect, it } from 'vitest';
import { partText } from './mapping';
import { costColour, costmapColour, mapColour, paletteTable, wallColour } from './terrain';

const PART = { topic: '/map', publishers: 1, subscribed: true, age: 2.5 };

describe('the MAPPING page', () => {
  it('says what it knows of a map, or why it has none', () => {
    const grid = { frame: 'map', w: 250, h: 120, res: 0.05, known: 2400, occupied: 1, known_m2: 6, occupied_m2: 0 };
    expect(partText({ ...PART, grid })).toBe('250 × 120 cells of 5 cm · 2.5 s old');
    expect(partText({ ...PART, topic: '/rtabmap/cloud_map', points: 50000 })).toBe('50000 points · 2.5 s old');
    expect(partText({ ...PART, publishers: 0, age: null })).toBe('not published (/map)');
    expect(partText({ ...PART, subscribed: false, age: null })).toBe('published · its stream is off');
    expect(partText({ ...PART, age: null, grid: null })).toBe('published · nothing has arrived yet');
    expect(partText(undefined)).toBe('—');
  });

  it('colours the map, the costmaps and the terrain each its own way, and unknown never', () => {
    expect(mapColour(255, 255)[3]).toBe(0);
    expect(mapColour(100, 255)).toEqual([214, 255, 250, 255]); // occupied: bright
    expect(mapColour(0, 255)).toEqual([17, 58, 64, 255]); // free: a solid dark teal, so that it stands off the page
    const between = mapColour(45, 255); // in doubt: between the two
    expect(between[0]).toBeGreaterThan(17);
    expect(between[0]).toBeLessThan(214);
    expect(costmapColour(0, 255)[3]).toBe(0); // free ground is not drawn over the map
    expect(costmapColour(255, 255)[3]).toBe(0);
    expect(costmapColour(100, 255)).toEqual([255, 98, 98, 105]); // lethal: a red tint the map shows through
    expect(costmapColour(99, 255)[0]).toBe(255); // the rover would touch it: red as well
    expect(costmapColour(99, 255)[3]).toBeLessThan(costmapColour(100, 255)[3]);
    expect(costmapColour(10, 255)[3]).toBeLessThan(costmapColour(90, 255)[3]); // the margin fades out
    expect(costmapColour(98, 255)[3]).toBeLessThan(costmapColour(99, 255)[3]);
    expect(wallColour(100, 255)).toEqual(mapColour(100, 255)); // the walls once more, over the costmaps
    expect(wallColour(0, 255)[3]).toBe(0);
    expect(wallColour(255, 255)[3]).toBe(0);
    expect(costColour(100, 255)).toEqual([255, 98, 98, 215]); // the terrain: as before
  });

  it('makes one table of colours for all 256 values', () => {
    const table = paletteTable(costmapColour, 255);
    expect(table.length).toBe(1024);
    expect(Array.from(table.slice(400, 404))).toEqual([255, 98, 98, 105]); // value 100
    expect(Array.from(table.slice(1020, 1024))).toEqual([0, 0, 0, 0]); // value 255: unknown
  });
});
