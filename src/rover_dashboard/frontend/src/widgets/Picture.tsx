import { useEffect, useRef, useState } from 'react';
import { fixed } from '../format';
import { useStream } from '../hooks';
import { asBlob } from '../link/protocol';
import type { PictureDescription, Status } from '../link/types';

/** Colour bar of a depth picture: far at the top, near at the bottom, depths in metres. */
export function DepthLegend({ ticks, bar, scale }: { ticks: number[]; bar: string[]; scale?: string }) {
  const hint =
    scale === 'fixed'
      ? 'fixed scale (depth.min_m .. depth.max_m): the same colour is always the same distance'
      : 'dynamic scale, as the RealSense Viewer: the colours are spread over the depths in view, so a colour is ' +
        'no fixed distance; the depths written are where they fall on the bar';
  return (
    <div className="depth-legend" title={hint}>
      <div className="depth-legend-title">m</div>
      <div className="depth-legend-body">
        <div className="depth-legend-bar" style={{ background: `linear-gradient(to top, ${bar.join(', ')})` }} />
        <div className="depth-legend-ticks">
          {[...ticks].reverse().map((tick, i) => (
            <span key={i}>{fixed(tick, tick < 10 ? 2 : 1)}</span>
          ))}
        </div>
      </div>
    </div>
  );
}

/** The newest picture of a JPEG stream, with what is known about it. Old pictures are marked as old. */
export function Picture({ stream, label, status, now }: { stream: string; label: string; status?: Status; now: number }) {
  const frame = useStream<Uint8Array, PictureDescription>(stream);
  const [url, setUrl] = useState<string>('');
  const last = useRef<string>('');

  useEffect(() => {
    if (!frame) return;
    const next = URL.createObjectURL(asBlob(frame.payload, 'image/jpeg'));
    setUrl(next);
    const before = last.current;
    last.current = next;
    if (before) window.setTimeout(() => URL.revokeObjectURL(before), 1000);
  }, [frame]);

  useEffect(() => () => URL.revokeObjectURL(last.current), []);

  const outlet = status?.link.streams[stream];
  const old = frame ? (now - frame.received) / 1000 : null;
  const stale = old !== null && old > 2;
  let message = '';
  if (outlet && !outlet.on) message = `${label}: stream is switched off`;
  else if (!frame) message = `${label}: no picture has arrived`;
  const legend = frame?.description.ticks?.length && frame.description.bar?.length ? frame.description : null;
  return (
    <div className={`picture ${stale ? 'picture-stale' : ''}`}>
      {url && !message ? (
        <div className="picture-area">
          <img src={url} alt={label} />
          {legend && <DepthLegend ticks={legend.ticks!} bar={legend.bar!} scale={legend.scale} />}
        </div>
      ) : (
        <div className="picture-empty">{message || label}</div>
      )}
      <div className="picture-caption">
        <span>{label}</span>
        {frame && !message && (
          <span>
            {frame.description.w} x {frame.description.h} · {fixed(outlet?.fps, 1)} fps · {Math.round(frame.size / 1024)} kB
            {frame.description.valid !== undefined && ` · depth in ${Math.round(frame.description.valid * 100)} % of pixels`}
            {stale && ` · ${fixed(old, 0)} s old`}
          </span>
        )}
      </div>
    </div>
  );
}
