import { age, driver, duration, fixed, KIND, kbit } from '../format';
import { useLive } from '../hooks';
import type { Objects, Obstacles, State, Status } from '../link/types';
import { Badge, Panel, Readout } from '../widgets/basics';
import { Picture } from '../widgets/Picture';

const COMPONENTS: [string, string][] = [
  ['perception', 'PERCEPTION'],
  ['d455', 'D455'],
  ['terrain', 'TERRAIN'],
  ['detection', 'DETECTION'],
  ['mapping', 'MAPPING'],
  ['costmaps', 'COSTMAPS'],
  ['objects', 'OBJECT MAP'],
  ['localisation', 'LOCALISATION'],
  ['ros2', 'ROS 2'],
];

/** Who drives the rover now: MANUAL (the operators: TELEOP, RECON) or AUTONOMOUS, since when and set by what. */
function ModeView({ status }: { status?: Status }) {
  const who = driver(status?.mode);
  if (!status || !who) {
    return (
      <Panel title="MODE">
        <div className="mode-view mode-none">
          <span className="mode-word">—</span>
          <span className="mode-detail">no status from the rover</span>
        </div>
      </Panel>
    );
  }
  const autonomous = who === 'AUTONOMOUS';
  return (
    <Panel title="MODE" right={`set by ${status.mode_source}`}>
      <div className={`mode-view ${autonomous ? 'mode-auto' : 'mode-manual'}`}>
        <span className="mode-word">{who}</span>
        <span className="mode-detail">
          {status.mode} · for {duration(status.time - status.mode_since)}
        </span>
      </div>
      <div className="note">
        {autonomous
          ? 'The rover drives itself: this dashboard sends it no commands, video and telemetry still come. Tell the judges each time AUTONOMOUS is entered.'
          : `The operators drive (${status.mode}). Mode changes: CONTROLS.`}
      </div>
    </Panel>
  );
}

/** The base station's link to the rover: is it up, how fast, and in words what is wrong when it is not. */
export function RoverLinkRows({ status }: { status?: Status }) {
  const rover = status?.link.rover;
  if (!rover) return <div className="note">No status from the base station program.</div>;
  return (
    <>
      <Readout label="ROVER" value={`${rover.address} · ${rover.connected ? `linked for ${duration(rover.connected_s ?? 0)}` : 'NOT LINKED'}`} tone={rover.connected ? '' : 'tone-bad'} />
      {!rover.connected && <div className="note tone-bad">{rover.text}</div>}
      <Readout label="ROUND TRIP" value={rover.rtt_ms === null ? '—' : `${fixed(rover.rtt_ms, 0)} ms`} tone={rover.rtt_ms !== null && rover.rtt_ms > 500 ? 'tone-warn' : ''} />
      <Readout label="TELEMETRY FROM THE ROVER" value={rover.connected ? kbit(rover.bps) : '—'} />
      <Readout label="ROVER'S STATUS" value={rover.status_age_s === null ? 'never heard' : `${fixed(rover.status_age_s, 1)} s old`} tone={rover.status_age_s !== null && rover.status_age_s > 3 ? 'tone-bad' : ''} />
      <Readout label="BROWSERS CONNECTED" value={status.link.clients} />
    </>
  );
}

export function Overview({ status, now }: { status?: Status; now: number }) {
  const obstacles = useLive<Obstacles>('obstacles', now)?.payload;
  const objects = useLive<Objects>('objects', now, 6000)?.payload;
  const health = status?.health;
  const closest = obstacles?.terrain?.closest;
  const picture = status?.link.streams.detections?.on === false && status?.link.streams.rgb?.on ? 'rgb' : 'detections';
  return (
    <div className="grid-overview">
      <div className="stage">
        <Picture stream={picture} label={picture === 'rgb' ? 'COLOUR CAMERA' : 'CAMERA WITH DETECTIONS'} status={status} now={now} />
        <div className="strip">
          <Readout
            label="CLOSEST OBSTACLE"
            value={closest ? `${fixed(closest.range, 2)} m at ${fixed(closest.bearing, 0)}° (${KIND[closest.kind] ?? '?'})` : obstacles?.terrain ? 'none in view' : 'no depth camera output'}
            tone={closest && closest.range < 1 ? 'tone-warn' : ''}
          />
          <Readout label="MISSION OBJECTS" value={objects?.map ? `${objects.map.objects.length} on the map` : 'no object map'} />
          <Readout label="SIGHTINGS NOW" value={objects?.sightings ? objects.sightings.rows.length : '—'} />
          <Readout label="NO-GO CELLS IN VIEW" value={obstacles?.no_go ? obstacles.no_go.cells_cm.length / 2 : '—'} tone={obstacles?.no_go?.cells_cm.length ? 'tone-bad' : ''} />
        </div>
      </div>
      <div className="side">
        <ModeView status={status} />
        <Panel title="SYSTEM">
          {!health && <div className="note">No status from the rover.</div>}
          {health &&
            COMPONENTS.map(([key, label]) => {
              const part = health.components[key];
              const state: State = part?.state ?? 'disconnected';
              return (
                <div className="component" key={key}>
                  <span className="component-name">{label}</span>
                  <Badge state={state}>{state.toUpperCase()}</Badge>
                  <span className="component-text" title={part?.text ?? ''}>{part?.text ?? ''}</span>
                </div>
              );
            })}
        </Panel>
        <Panel title="TOPICS" right="rate · last message">
          <table className="table">
            <tbody>
              {(health?.topics ?? []).map((row) => (
                <tr key={row.key} className={`row-${row.state}`}>
                  <td className="cell-mark">●</td>
                  <td title={row.text}>{row.topic}</td>
                  <td className="cell-number">{row.count ? fixed(row.hz, 1) + ' Hz' : '—'}</td>
                  <td className="cell-number">{age(row.age)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
        <Panel title="LINK">
          <RoverLinkRows status={status} />
        </Panel>
      </div>
    </div>
  );
}
