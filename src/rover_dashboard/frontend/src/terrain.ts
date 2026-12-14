import { useEffect, useState } from 'react';
import { asBlob, type Frame } from './link/protocol';
import type { GridDescription } from './link/types';

// The grids the rover sends as PNG, one grey byte per cell (255 = unknown), and their colours.

export type Rgba = [number, number, number, number];
export type Palette = (value: number, unknown: number) => Rgba;
export interface GridPicture {
  picture: HTMLCanvasElement;
  d: GridDescription;
}

/** Colour of one terrain cost: 255 = unknown (clear), 100 = cannot be crossed, below that passable. */
export function costColour(cost: number, unknown: number): Rgba {
  if (cost === unknown) return [0, 0, 0, 0];
  if (cost >= 100) return [255, 98, 98, 215];
  const share = cost / 99;
  return [Math.round(20 + 235 * share), Math.round(110 + 76 * share), Math.round(104 - 24 * share), 150];
}

/** Colour of a cell of the map (RTAB-Map's occupancy grid: 0 free, 100 occupied, between: how likely):
 *  free ground a solid dark teal that stands off the page, occupied bright, unknown clear (the page shows). */
export function mapColour(value: number, unknown: number): Rgba {
  if (value === unknown) return [0, 0, 0, 0];
  if (value >= 65) return [214, 255, 250, 255];
  if (value <= 25) return [17, 58, 64, 255];
  const share = (value - 25) / 40;
  return [Math.round(17 + 197 * share), Math.round(58 + 197 * share), Math.round(64 + 186 * share), 255];
}

/** Only the occupied cells of the map, bright; everything else clear. Drawn once more over the costmaps, so
 *  that the walls and things of the map stay sharp under their tint. */
export function wallColour(value: number, unknown: number): Rgba {
  return value !== unknown && value >= 65 ? [214, 255, 250, 255] : [0, 0, 0, 0];
}

/** Colour of a cost of Nav2's costmaps (0 free, 1 .. 98 inflation, 99 the rover would touch it, 100 lethal):
 *  free and unknown clear, the inflation a faint orange that grows, 99 and 100 a red tint. A tint, not a
 *  cover: the map shows through it (in a room, a rover-sized margin around every wall covers most of it). */
export function costmapColour(cost: number, unknown: number): Rgba {
  if (cost === unknown || cost <= 0) return [0, 0, 0, 0];
  if (cost >= 99) return [255, 98, 98, cost >= 100 ? 105 : 72];
  return [255, 186, 80, Math.round(14 + 50 * (cost / 98))];
}

/** The colours of all 256 values of a palette, four bytes each, so that a large grid is coloured fast. */
export function paletteTable(palette: Palette, unknown: number): Uint8ClampedArray {
  const table = new Uint8ClampedArray(256 * 4);
  for (let value = 0; value < 256; value++) table.set(palette(value, unknown), 4 * value);
  return table;
}

/** A grid of a frame as a coloured picture, one pixel per cell. */
export function useGridPicture(frame: Frame<Uint8Array, GridDescription> | undefined, palette: Palette): GridPicture | null {
  const [made, setMade] = useState<GridPicture | null>(null);
  useEffect(() => {
    if (!frame) {
      setMade(null);
      return;
    }
    let current = true;
    createImageBitmap(asBlob(frame.payload, 'image/png')).then((bitmap) => {
      if (!current) return;
      const canvas = document.createElement('canvas');
      canvas.width = bitmap.width;
      canvas.height = bitmap.height;
      const context = canvas.getContext('2d');
      if (!context) return;
      context.drawImage(bitmap, 0, 0);
      const image = context.getImageData(0, 0, bitmap.width, bitmap.height);
      const pixels = image.data;
      const table = paletteTable(palette, frame.description.unknown);
      for (let i = 0; i < pixels.length; i += 4) {
        const at = 4 * pixels[i];
        pixels[i] = table[at];
        pixels[i + 1] = table[at + 1];
        pixels[i + 2] = table[at + 2];
        pixels[i + 3] = table[at + 3];
      }
      context.putImageData(image, 0, 0);
      setMade({ picture: canvas, d: frame.description });
    });
    return () => {
      current = false;
    };
  }, [frame, palette]);
  return made;
}

/** The terrain grid of the depth camera as a coloured picture. */
export function useTerrainPicture(frame: Frame<Uint8Array, GridDescription> | undefined): GridPicture | null {
  return useGridPicture(frame, costColour);
}
