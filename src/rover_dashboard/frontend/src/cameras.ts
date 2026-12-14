// The CAMERA page's six tiles without React: their names, what a tile says without a picture, and how a photo
// or recording reaches this computer. See rover_dashboard/cameras.py for the rover's half.

import type { CameraSource, CameraTile } from './link/types';

/** As the rover lists them in its greeting; used until the greeting has come. */
export const CAMERA_TILES: CameraTile[] = [
  { stream: 'drive_video', label: 'DRIVE CAMERA', topic: '' },
  { stream: 'd455_video', label: 'D455 COLOUR', topic: '' },
  { stream: 'cam3', label: 'CAMERA 3', topic: '' },
  { stream: 'cam4', label: 'CAMERA 4', topic: '' },
  { stream: 'cam5', label: 'CAMERA 5', topic: '' },
  { stream: 'cam6', label: 'CAMERA 6', topic: '' },
];

/** The camera's word in file names, as the rover writes them. */
export function cameraWord(stream: string): string {
  return stream === 'drive_video' ? 'drive' : stream === 'd455_video' ? 'd455' : stream;
}

/** 20261209_101530_123Z: a moment in UTC, as the rover names its files. */
export function utcStamp(date: Date): string {
  const two = (value: number) => String(value).padStart(2, '0');
  return (
    `${date.getUTCFullYear()}${two(date.getUTCMonth() + 1)}${two(date.getUTCDate())}_` +
    `${two(date.getUTCHours())}${two(date.getUTCMinutes())}${two(date.getUTCSeconds())}_` +
    `${String(date.getUTCMilliseconds()).padStart(3, '0')}Z`
  );
}

/** The name of a photo this browser keeps of the picture it shows (in AUTONOMOUS, which takes no requests). */
export function browserPhotoName(stream: string, date: Date): string {
  return `photo_${cameraWord(stream)}_${utcStamp(date)}_browser.jpg`;
}

/** Where a recording or photo of the rover is fetched. */
export function fileUrl(name: string): string {
  return `api/cameras/file?name=${encodeURIComponent(name)}`;
}

/** What a tile says while no picture comes. */
export function missingText(stream: string, label: string, topic: string, source?: CameraSource | null): string {
  const where = topic ? ` (topic ${topic})` : '';
  const said = source?.text ? ` · ${source.text}` : '';
  if (stream === 'd455_video') return `No colour picture from the D455${where}${said}`;
  if (stream === 'drive_video') return `No picture from the drive camera${where}: is the cameras node running?${said}`;
  return `Waiting for a camera: the cameras node gives ${label} to the next USB camera it finds${where}${said}`;
}

/** Hands a file to the browser's downloads. */
export function download(url: string, name: string): void {
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.style.display = 'none';
  document.body.appendChild(link);
  link.click();
  link.remove();
}

export function downloadBlob(blob: Blob, name: string): void {
  const url = URL.createObjectURL(blob);
  download(url, name);
  window.setTimeout(() => URL.revokeObjectURL(url), 10000);
}
