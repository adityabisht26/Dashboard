import { useState } from 'react';
import { whyNoVideo } from '../cameras';
import { age, fixed, megabytes } from '../format';
import { useLive } from '../hooks';
import type { Diagnostics as Report, State, Status, VideoState } from '../link/types';
import { Badge, Panel, Readout } from '../widgets/basics';
import { RoverLinkRows } from './Overview';

const LEVEL: Record<number, State> = { 0: 'connected', 1: 'warning', 2: 'error', 3: 'error' };
const LEVEL_NAME: Record<number, string> = { 0: 'OK', 1: 'WARN', 2: 'ERROR', 3: 'STALE' };

export function Diagnostics({ status, now }: { status?: Status; now: number }) {
  const report = useLive<Report>('diagnostics', now, 5000)?.payload;
  const [open, setOpen] = useState<string>('');
  const health = status?.health;
  const system = report?.system;
  return (
    <div className="grid-columns">
      <div className="column">
        <Panel title="TOPICS" right="availability · rate · latency · count">
          <table className="table">
            <thead>
              <tr>
                <th></th>
                <th>topic</th>
                <th>pub</th>
                <th>rate</th>
                <th>expected</th>
                <th>last</th>
                <th>latency</th>
                <th>messages</th>
              </tr>
            </thead>
            <tbody>
              {(health?.topics ?? []).map((row) => (
                <tr key={row.key} className={`row-${row.state}`} title={row.text}>
                  <td className="cell-mark">●</td>
                  <td>{row.topic}</td>
                  <td className="cell-number">{row.publishers}</td>
                  <td className="cell-number">{row.count ? fixed(row.hz, 1) : '—'}</td>
                  <td className="cell-number">{row.expected ? row.expected : 'on change'}</td>
                  <td className="cell-number">{age(row.age)}</td>
                  <td className="cell-number">{row.latency_ms === null ? '—' : row.latency_ms + ' ms'}</td>
                  <td className="cell-number">{row.count}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {!health && <div className="note">No status from the rover.</div>}
        </Panel>
        <Panel title="TRANSFORMS">
          <table className="table">
            <thead>
              <tr>
                <th></th>
                <th>transform</th>
                <th>needed by</th>
                <th>age</th>
              </tr>
            </thead>
            <tbody>
              {(health?.transforms ?? []).map((row) => (
                <tr key={row.parent + row.child} className={row.ok ? 'row-connected' : 'row-error'}>
                  <td className="cell-mark">●</td>
                  <td>
                    {row.parent} → {row.child}
                  </td>
                  <td>{row.needed_by}</td>
                  <td className="cell-number">{row.ok ? (row.age === null ? 'fixed' : age(row.age)) : 'MISSING'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
        <Panel title="VIDEO" right="rover: camera → H.264 → UDP · base station: UDP → pictures for this page">
          {Object.entries(status?.video ?? {}).map(([name, video]) => (
            <VideoRow key={name} name={name} video={video} open={open === 'video ' + name} onOpen={() => setOpen(open === 'video ' + name ? '' : 'video ' + name)} />
          ))}
          {!status && <div className="note">No status from the base station program.</div>}
          <div className="note">Click a camera for the two GStreamer commands: each can be pasted into a terminal on its computer to try that half by hand.</div>
        </Panel>
        <Panel title="STREAMS TO THIS BROWSER" right="cap = most frames a second the rover sends">
          <table className="table">
            <thead>
              <tr>
                <th>stream</th>
                <th>on</th>
                <th>kbit/s</th>
                <th>fps</th>
                <th>cap</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(status?.link.streams ?? {}).map(([name, outlet]) => (
                <tr key={name} className={outlet.on ? '' : 'row-disconnected'}>
                  <td>{name}</td>
                  <td>{outlet.on ? 'on' : 'off'}</td>
                  <td className="cell-number">{fixed(outlet.bps / 1000, 0)}</td>
                  <td className="cell-number">{fixed(outlet.fps, 1)}</td>
                  <td className="cell-number">{outlet.cap ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
      </div>
      <div className="column">
        <Panel title="LINK TO THE ROVER" right={status?.rover ? `${status.rover.host} · version ${status.rover.version}` : ''}>
          <RoverLinkRows status={status} />
        </Panel>
        <Panel title="COMPUTER ON THE ROVER">
          {!system && <div className="note">No report from the rover.</div>}
          {system && (
            <>
              <Readout label="CPU" value={`${fixed(system.cpu, 0)} % of ${system.cores.length} cores`} tone={system.cpu > 75 ? 'tone-warn' : ''} />
              <div className="cores">
                {system.cores.map((load, i) => (
                  <span key={i} className="core" title={`core ${i}: ${load} %`}>
                    <span style={{ height: `${Math.min(100, load)}%` }} />
                  </span>
                ))}
              </div>
              <Readout label="RAM" value={`${megabytes(system.ram_used_mb)} of ${megabytes(system.ram_total_mb)}`} tone={system.ram_used_mb > 0.9 * system.ram_total_mb ? 'tone-warn' : ''} />
              <Readout label="SWAP" value={`${megabytes(system.swap_used_mb)} of ${megabytes(system.swap_total_mb)}`} />
              <Readout label="GPU" value={system.gpu ? `${fixed(system.gpu.load, 0)} %${system.gpu.temperature !== undefined ? `, ${fixed(system.gpu.temperature, 0)} °C` : ''}` : 'not available on this computer'} />
              {Object.entries(system.temperatures).map(([name, value]) => (
                <Readout key={name} label={`TEMP ${name.toUpperCase()}`} value={`${fixed(value, 0)} °C`} tone={value > 85 ? 'tone-bad' : value > 70 ? 'tone-warn' : ''} />
              ))}
              <Readout label="DASHBOARD'S NODE ON THE ROVER" value={`${fixed(system.backend.cpu, 0)} % of one core, ${system.backend.ram_mb} MB`} />
            </>
          )}
        </Panel>
        <Panel title="NODES" right="/diagnostics · click a node for its values">
          {(report?.nodes ?? []).map((node) => (
            <div key={node.name} className="node">
              <button type="button" className="node-head" onClick={() => setOpen(open === node.name ? '' : node.name)}>
                <Badge state={(node.age ?? 0) > 5 ? 'disconnected' : LEVEL[node.level] ?? 'error'}>{(node.age ?? 0) > 5 ? 'SILENT' : LEVEL_NAME[node.level] ?? '?'}</Badge>
                <span className="node-name">{node.name}</span>
              </button>
              <div className="node-message">{node.message}</div>
              {open === node.name && (
                <table className="table table-values">
                  <tbody>
                    {node.values.map(([key, value]) => (
                      <tr key={key}>
                        <td>{key}</td>
                        <td>{value}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          ))}
          {report && report.nodes.length === 0 && <div className="note">No node has reported on /diagnostics.</div>}
        </Panel>
        <Panel title="AUDIT TRAIL">
          <Readout label="ENTRIES WRITTEN / LOST" value={status ? `${status.audit.written} / ${status.audit.lost}` : '—'} tone={status?.audit.lost ? 'tone-warn' : ''} />
          {status?.audit.problem && <div className="note tone-bad">{status.audit.problem}</div>}
        </Panel>
      </div>
    </div>
  );
}

/** One camera: where its video stands on the rover and at the base station, and on a click the two commands. */
function VideoRow({ name, video, open, onOpen }: { name: string; video: VideoState; open: boolean; onOpen: () => void }) {
  const works = video.receiving && video.rx_fps > 0;
  const idle = !video.receiving && (video.state === 'off' || video.state === undefined);
  const state: State = works ? 'connected' : idle || video.state === 'no camera' ? 'disconnected' : video.state === 'starting' || video.state === 'waiting' ? 'warning' : 'error';
  const word = works ? `${fixed(video.rx_fps, 0)} FPS` : video.state === 'no camera' ? 'NO CAMERA' : idle ? 'OFF' : 'NO VIDEO';
  return (
    <div className="node">
      <button type="button" className="node-head" onClick={onOpen}>
        <Badge state={state}>{word}</Badge>
        <span className="node-name">
          {name} {video.name ? `· ${video.name}` : ''} {video.source ? `(${video.source})` : ''}
        </span>
      </button>
      <div className="node-message">{works ? video.text : idle ? 'not looked at: no browser has this camera on' : whyNoVideo(video)}</div>
      {open && (
        <table className="table table-values">
          <tbody>
            <tr>
              <td>on the rover</td>
              <td>
                {video.state ?? 'not heard'} {video.text}
              </td>
            </tr>
            <tr>
              <td>camera gives</td>
              <td>{video.camera_size ? `${video.camera_size[0]} x ${video.camera_size[1]} at ${fixed(video.camera_fps, 1)} pictures/s` : '—'}</td>
            </tr>
            <tr>
              <td>sent as</td>
              <td>{video.kbps ? `${video.height}p, ${video.fps} pictures/s, ${video.kbps} kbit/s, encoder ${video.encoder || '—'}, to ${video.to || 'nowhere'}` : '—'}</td>
            </tr>
            <tr>
              <td>arrives here</td>
              <td>
                UDP port {video.port}: {video.receiving ? `${fixed(video.rx_fps, 1)} pictures/s decoded` : 'not listening (no browser looks at it)'} {video.rx_text}
              </td>
            </tr>
            {Object.entries(video.tried ?? {}).map(([encoder, why]) => (
              <tr key={encoder}>
                <td>encoder {encoder}</td>
                <td>did not work: {why}</td>
              </tr>
            ))}
            <tr>
              <td>rover runs</td>
              <td className="command">{video.command || '—'}</td>
            </tr>
            <tr>
              <td>base station runs</td>
              <td className="command">{video.rx_command || '—'}</td>
            </tr>
          </tbody>
        </table>
      )}
    </div>
  );
}
