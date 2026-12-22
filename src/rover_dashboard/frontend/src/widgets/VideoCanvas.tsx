import { useEffect, useRef, type ReactNode } from 'react';
import { whyNoVideo } from '../cameras';
import { fixed } from '../format';
import { useStream } from '../hooks';
import { asBlob, type Frame } from '../link/protocol';
import type { OutletStatus, PictureDescription, VideoState } from '../link/types';

/**
 * A camera's video (the drive camera, the CAMERA page's tiles). The rover sends it as H.264; the base station
 * decodes it and hands this page JPEG pictures. Every picture is decoded off the page's own thread
 * (createImageBitmap) and drawn on a canvas. Only the newest waits: when pictures come faster than they can
 * be drawn, those in between are skipped instead of piling up, so the video never lags behind the rover.
 * Things laid over the video (the read-outs, the map) are its children. `video` is what the rover and the base
 * station say of this camera: while no picture comes, the reason is shown.
 */
export function VideoCanvas({
  stream,
  label,
  now,
  outlet,
  video,
  locked,
  fill,
  children,
}: {
  stream: string;
  label: string;
  now: number;
  outlet?: OutletStatus;
  video?: VideoState;
  locked: boolean;
  /** true: the picture covers the whole area and is cut off at its edges where it does not fit; else all of it
   *  is shown, with black beside it */
  fill?: boolean;
  children?: ReactNode;
}) {
  const frame = useStream<Uint8Array, PictureDescription>(stream);
  const canvas = useRef<HTMLCanvasElement>(null);
  const waiting = useRef<Frame<Uint8Array, PictureDescription> | null>(null);
  const busy = useRef(false);
  const drawn = useRef<number[]>([]); // when pictures were drawn, ms, the last 2 s
  const shown = useRef<{ w: number; h: number; size: number } | null>(null);

  useEffect(() => {
    if (!frame) return;
    waiting.current = frame;
    if (busy.current) return;
    busy.current = true;
    const next = async () => {
      while (waiting.current) {
        const picture = waiting.current;
        waiting.current = null;
        try {
          const bitmap = await createImageBitmap(asBlob(picture.payload, 'image/jpeg'));
          const element = canvas.current;
          if (element) {
            if (element.width !== bitmap.width || element.height !== bitmap.height) {
              element.width = bitmap.width;
              element.height = bitmap.height;
            }
            element.getContext('2d')?.drawImage(bitmap, 0, 0);
            shown.current = { w: bitmap.width, h: bitmap.height, size: picture.size };
            const at = performance.now();
            drawn.current.push(at);
            while (drawn.current.length && at - drawn.current[0] > 2000) drawn.current.shift();
          }
          bitmap.close();
        } catch {
          // a picture that cannot be decoded is skipped; the next one is drawn
        }
      }
      busy.current = false;
    };
    void next();
  }, [frame]);

  const old = frame ? (now - frame.received) / 1000 : null;
  const stale = old !== null && old > 1;
  const times = drawn.current;
  const fps = times.length > 1 && performance.now() - times[times.length - 1] < 1500 ? ((times.length - 1) * 1000) / (times[times.length - 1] - times[0]) : null;
  let message = '';
  if (outlet && !outlet.on) {
    message = locked
      ? `${label}: the video is off, and AUTONOMOUS takes no stream switches: switch it on before entering AUTONOMOUS`
      : `${label}: the video is off`;
  } else if (!frame || (old !== null && old > 3)) {
    message = `${label}: ${whyNoVideo(video)}`;
  }
  const info = shown.current;
  return (
    <div className={`video ${stale ? 'video-stale' : ''} ${fill ? 'video-fill' : ''}`}>
      <canvas ref={canvas} aria-label={label} style={{ visibility: message ? 'hidden' : 'visible' }} />
      {message && <div className="video-empty">{message}</div>}
      {!message && info && (
        <div className="video-info">
          {label} · {info.w} x {info.h} · {fixed(fps, 1)} fps
          {video?.kbps ? ` · ${video.kbps} kbit/s ${video.encoder ?? ''}` : ''}
          {stale && <span className="tone-bad"> · LAST PICTURE {fixed(old, 1)} s OLD</span>}
        </div>
      )}
      {children}
    </div>
  );
}
