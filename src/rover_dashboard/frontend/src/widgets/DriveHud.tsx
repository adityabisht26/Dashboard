import { fixed } from '../format';
import type { Drive, DriveOn, Level, Reply, WheelRow } from '../link/types';

// The read-outs of rover_control's dashboard (VYOMI), laid over the video: the Teensy link, the four motors,
// what the rover drives at, the keys, the arming and the speed level. Every value is what the rover reports;
// a value it does not report is shown as a dash.

const TONE: Record<Level, string> = { good: 'hud-good', warn: 'hud-warn', bad: 'hud-bad', off: 'hud-off' };

/** h:mm:ss, as rover_control's model.clock; dashes when not known. */
export function stopwatch(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return '--:--:--';
  const whole = Math.max(0, Math.floor(seconds));
  const two = (value: number) => String(value).padStart(2, '0');
  return `${two(Math.floor(whole / 3600))}:${two(Math.floor(whole / 60) % 60)}:${two(whole % 60)}`;
}

/** 0.00s, 4.2s, >99s, as rover_control's model.age; dashes when not known. */
export function shortAge(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return '--';
  if (seconds >= 99) return '>99s';
  return seconds < 1 ? seconds.toFixed(2) + 's' : seconds.toFixed(1) + 's';
}

function percent(value: number | null): string {
  return value === null ? '--' : `${Math.round(value * 100)}%`;
}

function Wheel({ row }: { row: WheelRow }) {
  const [name, output, target, word] = row;
  const share = output === null ? 0 : Math.max(-1, Math.min(1, output));
  const mark = target === null ? null : Math.max(-1, Math.min(1, target));
  return (
    <div className="hud-wheel">
      <span className="hud-wheel-name">{name}</span>
      <span className="hud-wheel-bar">
        <span
          className={share < 0 ? 'hud-wheel-fill hud-wheel-back' : 'hud-wheel-fill'}
          style={{ left: `${50 + Math.min(0, share) * 50}%`, width: `${Math.abs(share) * 50}%` }}
        />
        {mark !== null && <span className="hud-wheel-target" style={{ left: `${50 + mark * 50}%` }} />}
      </span>
      <span className="hud-wheel-value">{percent(output)}</span>
      <span className="hud-wheel-target-text">TGT {percent(target)}</span>
      <span className={`hud-wheel-word ${word === 'NO DATA' ? 'hud-off' : ''}`}>{word}</span>
    </div>
  );
}

function who(name: string, you?: string): string {
  if (!name) return 'nobody';
  return name === you ? 'THIS BROWSER' : `another browser (${name})`;
}

/** The newest word of the rover about this browser's keys, if it refused them. */
function refusal(reply: Reply | null): string {
  return reply && !reply.ok ? reply.reason : '';
}

export function DriveHud({
  drive,
  you,
  reply,
  locked,
  connected,
  onArm,
  onSpeed,
}: {
  drive?: Drive;
  you?: string;
  reply: Reply | null;
  locked: boolean;
  connected: boolean;
  onArm: (on: boolean) => void;
  onSpeed: (level: number) => void;
}) {
  if (!drive) {
    return (
      <div className="hud">
        <div className="hud-head">
          <span className="hud-title">DRIVE</span>
          <span className="hud-badge hud-off">NO DATA</span>
        </div>
        <div className="hud-note">{connected ? 'no drive read-outs from the rover yet' : 'no connection to the rover'}</div>
      </div>
    );
  }
  if (!drive.available) {
    return (
      <div className="hud">
        <div className="hud-head">
          <span className="hud-title">DRIVE</span>
          <span className="hud-badge hud-bad">CANNOT DRIVE</span>
        </div>
        <div className="hud-note hud-bad-text">{drive.reason}</div>
      </div>
    );
  }
  const d: DriveOn = drive;
  const refused = refusal(reply);
  return (
    <div className="hud">
      <div className="hud-head">
        <span className="hud-title">TEENSY LINK</span>
        <span className={`hud-badge ${TONE[d.link_level]}`}>{d.link}</span>
      </div>
      <div className="hud-line hud-dim">
        {d.transport}
        {d.port && ` · ${d.port}`}
      </div>
      <div className="hud-line hud-dim">
        RTT {d.round_trip_ms === null ? '--' : fixed(d.round_trip_ms, 1) + ' ms'} · HEARTBEAT {fixed(d.heartbeat_hz, 1)} Hz · {shortAge(d.updated_s)}
      </div>

      <div className="hud-section">MOTORS</div>
      {d.wheels.map((row) => (
        <Wheel key={row[0]} row={row} />
      ))}

      <div className="hud-section">DRIVE OUTPUT</div>
      <div className="hud-output">
        <span>
          <b className="hud-big">{fixed(d.v, 2)}</b> m/s
        </span>
        <span>
          <b className="hud-big">{fixed(d.w, 2)}</b> rad/s
        </span>
        <span className={d.state === 'RUN' ? 'hud-good-text' : d.state === 'ARMED' ? 'hud-warn-text' : 'hud-dim'}>{d.state || '--'}</span>
      </div>

      <div className="hud-section">COMMAND</div>
      <div className="hud-command">{d.command}</div>
      <div className="hud-line hud-dim">
        sent {fixed(d.sent[0], 2)} m/s, {fixed(d.sent[1], 2)} rad/s {d.publishing ? '· on the topic' : '· quiet'}
      </div>

      <div className="hud-row">
        <span className="hud-label">MOTOR SAFETY</span>
        <button
          type="button"
          className={`hud-badge hud-button ${d.armed ? 'hud-bad' : 'hud-off'}`}
          disabled={locked || !connected}
          title="R arms or disarms, Space disarms"
          onClick={() => onArm(!d.armed)}
        >
          {d.armed ? 'ARMED' : 'DISARMED'}
        </button>
      </div>
      <div className="hud-row">
        <span className="hud-label">SPEED LEVEL</span>
        <span className="hud-speed">
          <button type="button" className="hud-step" disabled={locked || !connected || d.speed_level <= 1} title="Q" onClick={() => onSpeed(d.speed_level - 1)}>
            −
          </button>
          <b>
            {d.speed_percent}% · LEVEL {d.speed_level}
          </b>
          <button type="button" className="hud-step" disabled={locked || !connected || d.speed_level >= d.levels} title="E" onClick={() => onSpeed(d.speed_level + 1)}>
            +
          </button>
        </span>
      </div>
      <div className="hud-row">
        <span className="hud-label">UPTIME</span>
        <b>{stopwatch(d.uptime_s)}</b>
      </div>
      <div className="hud-row">
        <span className="hud-label">LAST MOTOR CMD</span>
        <b>{shortAge(d.command_age_s)}</b>
      </div>
      <div className="hud-row" title="since a drive key was last pressed or let go">
        <span className="hud-label">KEYBOARD ACTIVE</span>
        <b>{shortAge(d.keyboard_s)}</b>
      </div>
      <div className="hud-row">
        <span className="hud-label">DRIVER</span>
        <b className={d.driver && d.driver !== you ? 'hud-warn-text' : ''}>{who(d.driver, you)}</b>
      </div>
      {locked && <div className="hud-alert hud-warn-text">AUTONOMOUS: the rover takes no drive command from here</div>}
      {d.notice && <div className="hud-alert hud-warn-text">{d.notice}</div>}
      {refused && <div className="hud-alert hud-bad-text">keys refused: {refused}</div>}
    </div>
  );
}

/** One line of the same read-outs, for the ABEX page. */
export function DriveStrip({ drive, you, reply }: { drive?: Drive; you?: string; reply: Reply | null }) {
  if (!drive) return <div className="drive-strip hud-dim">DRIVE · no read-outs from the rover</div>;
  if (!drive.available) return <div className="drive-strip hud-bad-text">CANNOT DRIVE · {drive.reason}</div>;
  const refused = refusal(reply);
  return (
    <div className="drive-strip">
      <span className={`hud-badge ${TONE[drive.link_level]}`}>{drive.link}</span>
      <span className={`hud-badge ${drive.armed ? 'hud-bad' : 'hud-off'}`}>{drive.armed ? 'ARMED' : 'DISARMED'}</span>
      <span>
        {drive.speed_percent}% · LEVEL {drive.speed_level}
      </span>
      <span>
        <b>{fixed(drive.v, 2)}</b> m/s <b>{fixed(drive.w, 2)}</b> rad/s
      </span>
      <span className="drive-strip-command">{drive.command}</span>
      {drive.driver && drive.driver !== you && <span className="hud-warn-text">driven by {drive.driver}</span>}
      {drive.notice && <span className="hud-warn-text">{drive.notice}</span>}
      {refused && <span className="hud-bad-text">keys refused: {refused}</span>}
    </div>
  );
}

export function KeyHints({ map = true }: { map?: boolean }) {
  return (
    <div className="key-hints">
      <span>
        <kbd>W</kbd>
        <kbd>A</kbd>
        <kbd>S</kbd>
        <kbd>D</kbd> / arrows drive
      </span>
      <span>
        <kbd>SHIFT</kbd> full power
      </span>
      <span>
        <kbd>R</kbd> arm / disarm
      </span>
      <span>
        <kbd>SPACE</kbd> disarm
      </span>
      <span>
        <kbd>Q</kbd>
        <kbd>E</kbd> <kbd>1</kbd>–<kbd>5</kbd> speed level
      </span>
      <span>
        <kbd>F</kbd> full screen
      </span>
      {map && (
        <span>
          <kbd>M</kbd> map
        </span>
      )}
    </div>
  );
}
