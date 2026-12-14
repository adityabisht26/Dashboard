import { useEffect, useRef, type ReactNode } from 'react';
import { fixed } from '../format';
import { useStream } from '../hooks';
import { asBlob, type Frame } from '../link/protocol';
import type { OutletStatus, PictureDescription } from '../link/types';

/**
 * A camera's video (the drive camera, the CAMERA page's tiles): every picture is decoded by the browser off the page's own thread
 * (createImageBitmap) and drawn on a canvas. Only the newest waits: when pictures come faster than they can
 * be drawn, those in between are skipped instead of piling up, so the video never lags behind the rover.
 * Things laid over the video (the read-outs, the map) are its children. `missing` is what it says while no
 * picture has come.
 */
export function VideoCanvas({
  stream,
  label,
  now,
  outlet,
  topic,
  locked,
  missing,
  children,
}: {
  stream: string;
  label: string;
  now: number;
  outlet?: OutletStatus;
  topic?: string;
  locked: boolean;
  missing?: string;
  children?: ReactNode;
}) {
  const frame = useStream<Uint8Array, PictureDescription>(stream);
  const canvas = useRef<HTMLCanvasElement>(null);
  const waiting = useRef<Frame<Uint8Array, PictureDescription> | null>(null);
  const busy = useRef(false);
  const drawn = useRef<number[]>([]); // when pictures were drawn, ms, the last 2 s
  const shown = useRef<{ w: number; h: number; size: number } | null>(null);
  const held = useRef({ budget: -1, link: -1, budgetAt: -1e9, linkAt: -1e9 }); // pictures held back so far; -1 not known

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
  } else if (!frame) {
    message = missing ?? `${label}: no picture has arrived · is the drive camera running? (topic ${topic ?? '—'})`;
  }
  const info = shown.current;
  const counts = held.current;
  if (outlet) {
    if (counts.budget >= 0 && outlet.held_budget > counts.budget) counts.budgetAt = now;
    if (counts.link >= 0 && outlet.held_link > counts.link) counts.linkAt = now;
    counts.budget = outlet.held_budget;
    counts.link = outlet.held_link;
  }
  return (
    <div className={`video ${stale ? 'video-stale' : ''}`}>
      <canvas ref={canvas} aria-label={label} style={{ visibility: message ? 'hidden' : 'visible' }} />
      {message && <div className="video-empty">{message}</div>}
      {!message && info && (
        <div className="video-info">
          {label} · {info.w} x {info.h} · {fixed(fps, 1)} fps · {Math.round(info.size / 1024)} kB
          {now - counts.budgetAt < 2500 && <span className="tone-warn"> · pictures held back: over the budget</span>}
          {now - counts.linkAt < 2500 && <span className="tone-warn"> · pictures held back: the link is slower</span>}
          {stale && <span className="tone-bad"> · LAST PICTURE {fixed(old, 1)} s OLD</span>}
        </div>
      )}
      {children}
    </div>
  );
}
