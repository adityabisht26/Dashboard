import { useState } from 'react';
import { fixed, kbit } from '../format';
import { ask, useHello } from '../hooks';
import { link } from '../link/connection';
import { useCell } from '../link/store';
import type { Mode, Status } from '../link/types';
import { Panel, Toggle } from '../widgets/basics';

const TEXT: Record<string, string> = {
  'drive_video.height': 'DRIVE CAMERA: HEIGHT OF THE VIDEO (pixels)',
  'drive_video.kbps': 'DRIVE CAMERA: BITRATE (kbit/s)',
  'rate.drive_video': 'DRIVE CAMERA: PICTURES PER SECOND',
  'cameras.height': 'OTHER CAMERAS: HEIGHT OF THE VIDEO (pixels)',
  'cameras.kbps': 'OTHER CAMERAS: BITRATE EACH (kbit/s)',
  'cameras.fps': 'OTHER CAMERAS: PICTURES PER SECOND',
  'jpeg.height': 'MAPPING PICTURES: HEIGHT (pixels)',
  'jpeg.quality': 'MAPPING PICTURES: JPEG QUALITY',
  'depth.decimation': 'DEPTH PICTURE: DECIMATION (1 = off)',
  'depth.speckle_px': 'DEPTH PICTURE: SPECKLE (pixels, 0 = off)',
  'detector.confidence': 'DETECTOR: LOWEST SCORE',
  'detector.annotated_rate_hz': 'DETECTOR: PICTURES PER SECOND',
};

function Setting({ name, limits, current, locked, kind }: { name: string; limits: [number, number]; current: number | null | undefined; locked: boolean; kind: 'setting' | 'parameter' }) {
  const [draft, setDraft] = useState<string>('');
  const value = draft === '' ? current ?? '' : draft;
  const number = Number(value);
  const usable = draft !== '' && Number.isFinite(number) && number >= limits[0] && number <= limits[1];
  return (
    <div className="setting">
      <label htmlFor={name}>{TEXT[name] ?? name.replace('rate.', 'MOST FRAMES/S: ').toUpperCase()}</label>
      <input id={name} type="number" min={limits[0]} max={limits[1]} step="any" value={value} disabled={locked} onChange={(event) => setDraft(event.target.value)} />
      <span className="note">
        {limits[0]} … {limits[1]}
      </span>
      <button type="button" disabled={locked || !usable} onClick={() => ask({ t: kind, name, value: number }).then(() => setDraft(''))}>
        SET
      </button>
    </div>
  );
}

export function Controls({ status }: { status?: Status }) {
  const hello = useHello();
  const notices = useCell(link.notices);
  const locked = status?.read_only ?? false;
  const outlets = status?.link.streams ?? {};
  const setMode = (mode: Mode) => {
    if (mode === 'AUTONOMOUS' && !window.confirm('Switch to AUTONOMOUS?\n\nThe dashboard becomes read-only and cannot switch back: AUTONOMOUS is left on the rover.')) return;
    ask({ t: 'mode', mode });
  };
  return (
    <div className="grid-columns">
      <div className="column">
        {locked && <div className="lock-note">READ-ONLY: the rover is in AUTONOMOUS mode and acts on nothing this page sends. Switches that only change what this browser shows are on the other pages and still work.</div>}
        <Panel title="MISSION MODE" right={status ? `${status.mode} · set by ${status.mode_source}` : ''}>
          <div className="controls-row">
            {(hello?.modes ?? []).map((mode) => (
              <button type="button" key={mode} className={status?.mode === mode ? 'choice-on' : ''} disabled={locked || status?.mode === mode} onClick={() => setMode(mode)}>
                {mode}
              </button>
            ))}
          </div>
          <div className="note">AUTONOMOUS is left on the rover only: its mission software, or `ros2 param set /rover_dashboard mode TELEOP`.</div>
        </Panel>
        <Panel title="STREAMS FROM THE ROVER" right="what this browser gets; the rover sends a stream while any browser has it on">
          {(hello?.switchable ?? []).map((name) => {
            const outlet = outlets[name];
            return (
              <div className="controls-row" key={name}>
                <Toggle label={name.toUpperCase().replace('_', ' ')} on={outlet?.on ?? false} disabled={locked || !outlet} onChange={(on) => ask({ t: 'streams', set: { [name]: on } })} hint={locked ? 'read-only in AUTONOMOUS' : ''} />
                <span className="note">{outlet?.on ? `${kbit(outlet.bps)} · ${fixed(outlet.fps, 1)} per s` : 'off'}</span>
              </div>
            );
          })}
          <div className="controls-row">
            <button type="button" disabled={locked} onClick={() => ask({ t: 'streams', set: Object.fromEntries((hello?.switchable ?? []).map((name) => [name, false])) })}>
              STOP ALL
            </button>
            <button type="button" disabled={locked} onClick={() => ask({ t: 'streams', set: { diagnostics: true, poses: true, objects: true, obstacles: true, costmap: true, photo: true, detections: true, mapping: true } })}>
              START DEFAULT SET
            </button>
          </div>
        </Panel>
      </div>
      <div className="column">
        <Panel title="VIDEO, PICTURES AND RATES" right="rover-side settings; a change of the video starts it again">
          {Object.entries(hello?.settings ?? {}).map(([name, limits]) => (
            <Setting key={name} name={name} limits={limits} current={status?.settings[name]} locked={locked} kind="setting" />
          ))}
        </Panel>
        <Panel title="DETECTION THRESHOLDS" right="checked by the backend and by the detector">
          {Object.entries(hello?.remote ?? {}).map(([name, [low, high]]) => (
            <Setting key={name} name={name} limits={[low, high]} current={status?.health?.remote[name]} locked={locked} kind="parameter" />
          ))}
          {status?.health && Object.keys(status.health.remote).length === 0 && <div className="note">The detector does not answer: its present values are not known.</div>}
        </Panel>
        <Panel title="REQUESTS FROM THIS BROWSER" right="all are in the audit trail on the rover">
          {notices.length === 0 && <div className="note">None yet.</div>}
          {notices.map((notice, i) => (
            <div key={i} className={`notice ${notice.ok ? '' : 'tone-bad'}`}>
              {new Date(notice.at).toLocaleTimeString()} · {notice.text}
            </div>
          ))}
        </Panel>
      </div>
    </div>
  );
}
