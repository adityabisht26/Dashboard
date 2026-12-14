import { age, fixed } from './format';
import type { MapPart } from './link/types';

/** One map, costmap or the 3D map in words: its size and age, or why there is none. */
export function partText(part: MapPart | undefined): string {
  if (!part) return '—';
  if (part.grid) return `${part.grid.w} × ${part.grid.h} cells of ${fixed(part.grid.res * 100, 0)} cm · ${age(part.age)} old`;
  if (part.points !== undefined && part.points !== null) return `${part.points} points · ${age(part.age)} old`;
  if (!part.publishers) return `not published (${part.topic})`;
  if (!part.subscribed) return 'published · its stream is off';
  return 'published · nothing has arrived yet';
}
