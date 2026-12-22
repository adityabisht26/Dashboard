// The CAMERA page's six tiles without React: their names, what a tile says without a picture, and how a photo
// or recording reaches this computer. See rover_dashboard/cameras.py for the rover's half.

import type { CameraTile, VideoState } from './link/types';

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

/** Why a camera shows no picture, in the words of the end that knows: the base station's if it has any (no link,
 *  nothing arriving on the UDP port), else the rover's (no camera, the encoder failed, still starting). */
export function whyNoVideo(video?: VideoState): string {
  if (!video) return 'no picture yet';
  if (video.rx_text) return video.rx_text;
  if (video.state === 'on') return 'the rover sends it; waiting for the first picture';
  if (video.state === undefined) return 'no picture: the rover is not heard';
  return `${video.state.toUpperCase()} on the rover${video.text ? ': ' + video.text : ''}`;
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
