// The small photographs of the mission objects. The rover sends one frame per object, so they are gathered
// here as they come: one picture per object of a run, replaced when the rover sends a better one.

import { link } from './link/connection';
import { asBlob, type Frame } from './link/protocol';
import { Cell } from './link/store';
import type { PhotoDescription } from './link/types';

export const photos = new Cell<Map<string, string>>(new Map());

export function photoKey(run: string, id: number): string {
  return `${run}/${id}`;
}

export function watchPhotos(): () => void {
  const cell = link.frame<Uint8Array, PhotoDescription>('photo');
  let seen: Frame<Uint8Array, PhotoDescription> | undefined;
  return cell.subscribe(() => {
    const frame = cell.get();
    if (!frame || frame === seen) return;
    seen = frame;
    const key = photoKey(frame.description.run, frame.description.id);
    const next = new Map(photos.get());
    const before = next.get(key);
    next.set(key, URL.createObjectURL(asBlob(frame.payload, 'image/jpeg')));
    photos.set(next);
    if (before) window.setTimeout(() => URL.revokeObjectURL(before), 1000);
  });
}
