import { clock } from '../format';
import { useStored } from '../link/store';
import { elapsed, fresh, remaining, reset, start, stop, type Timer } from '../timers';

const STAGES: { key: string; label: string; limit: number }[] = [
  { key: 'recon', label: 'RECON 10:00', limit: 600 },
  { key: 'delivery', label: 'DELIVERY 15:00', limit: 900 },
];

function Stage({ name, label, limit, now, compact }: { name: string; label: string; limit: number; now: number; compact: boolean }) {
  const [timer, setTimer] = useStored<Timer>(`dashboard.timer.${name}`, fresh(limit));
  const left = remaining({ ...timer, limit }, now);
  const running = timer.startedAt !== null;
  const tone = left < 0 ? 'tone-bad' : left < 60 ? 'tone-warn' : '';
  return (
    <div className="timer">
      <span className="timer-label">{label}</span>
      <span className={`timer-value ${tone}`}>{clock(left)}</span>
      {!compact && <span className="timer-elapsed">run {clock(elapsed(timer, now))}</span>}
      <span className="timer-keys">
        <button type="button" onClick={() => setTimer(running ? stop(timer, Date.now()) : start(timer, Date.now()))}>{running ? 'STOP' : 'START'}</button>
        <button type="button" onClick={() => setTimer(reset({ ...timer, limit }))}>RESET</button>
      </span>
    </div>
  );
}

/** The two mission timers. They are kept in this browser and nothing about them is sent to the rover. */
export function Timers({ now, compact = false }: { now: number; compact?: boolean }) {
  return (
    <div className="timers">
      {STAGES.map((stage) => (
        <Stage key={stage.key} name={stage.key} label={stage.label} limit={stage.limit} now={now} compact={compact} />
      ))}
    </div>
  );
}
