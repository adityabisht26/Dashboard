// The robot arm on the ARM page: which keys move which joint, and the reports of what is held. As with the
// drive keys (driving.ts), what is held goes to the rover 10 times a second while anything is held and once
// more when the last is let go; the rover stops the joints when the reports stop (the dead man of
// rover_dashboard/manipulator.py). Keys are read by their place on the keyboard (event.code).

import { useEffect, useRef } from 'react';
import { REPEAT_MS } from './driving';

/** One column of the keyboard per joint: the upper key moves it one way (+), the key below it the other (-). */
export const JOINT_KEYS: [string, string][] = [
  ['KeyQ', 'KeyA'],
  ['KeyW', 'KeyS'],
  ['KeyE', 'KeyD'],
  ['KeyR', 'KeyF'],
  ['KeyT', 'KeyG'],
  ['KeyY', 'KeyH'],
  ['KeyU', 'KeyJ'],
  ['KeyI', 'KeyK'],
  ['KeyO', 'KeyL'],
  ['KeyP', 'Semicolon'],
];

/** The letters of a joint's two keys on a QWERTY keyboard, for the page; '' for a joint without keys. */
export function keyNames(joint: number): [string, string] {
  const pair = JOINT_KEYS[joint];
  if (!pair) return ['', ''];
  const name = (code: string) => (code === 'Semicolon' ? ';' : code.replace('Key', ''));
  return [name(pair[0]), name(pair[1])];
}

/** [joint, direction] of a key, or null: only the joints the arm has. */
export function jointOfKey(code: string, joints: number): [number, 1 | -1] | null {
  for (let joint = 0; joint < Math.min(joints, JOINT_KEYS.length); joint++) {
    if (JOINT_KEYS[joint][0] === code) return [joint, 1];
    if (JOINT_KEYS[joint][1] === code) return [joint, -1];
  }
  return null;
}

export type Held = [number, 1 | -1][];
export type ArmAction = { t: 'enable'; on: boolean } | { t: 'speed'; level: number };

/** What a key that moves no joint asks for: Enter enables or disables, Space disables, 1 .. 5 a speed level. */
export function armKeyAction(code: string, enabled: boolean, levels: number): ArmAction | null {
  if (code === 'Enter' || code === 'NumpadEnter') return { t: 'enable', on: !enabled };
  if (code === 'Space') return { t: 'enable', on: false };
  const digit = /^(?:Digit|Numpad)([1-9])$/.exec(code);
  if (digit) return Number(digit[1]) <= levels ? { t: 'speed', level: Number(digit[1]) } : null;
  return null;
}

/** What is held of the arm in this browser, by key or by button, and its reports. A joint held both ways
 *  stands still. `send` gets [joint, direction] pairs, sorted by joint. */
export class JogReporter {
  private down = new Set<string>(); // "joint:direction"
  private timer: ReturnType<typeof setInterval> | undefined;

  constructor(private send: (held: Held) => void, private every = REPEAT_MS) {}

  held(): Held {
    const sum = new Map<number, number>();
    for (const entry of this.down) {
      const [joint, direction] = entry.split(':').map(Number);
      sum.set(joint, (sum.get(joint) ?? 0) + direction);
    }
    return [...sum.entries()].filter(([, direction]) => direction !== 0).map(([joint, direction]) => [joint, direction > 0 ? 1 : -1] as [number, 1 | -1]).sort((a, b) => a[0] - b[0]);
  }

  set(joint: number, direction: 1 | -1, on: boolean): void {
    const key = `${joint}:${direction}`;
    if (on === this.down.has(key)) return; // the keyboard's own repeat
    if (on) this.down.add(key);
    else this.down.delete(key);
    this.send(this.held());
    if (this.down.size && this.timer === undefined) this.timer = setInterval(() => this.send(this.held()), this.every);
    if (!this.down.size) this.quiet();
  }

  /** Everything let go: the page lost the keyboard or the pointer (another window, another tab, the page left). */
  releaseAll(): void {
    const had = this.down.size > 0;
    this.down.clear();
    this.quiet();
    if (had) this.send([]);
  }

  private quiet(): void {
    if (this.timer !== undefined) clearInterval(this.timer);
    this.timer = undefined;
  }
}

export interface ArmKeysOptions {
  /** false: nothing is sent (no connection, AUTONOMOUS, the arm not set up); what is held is let go */
  enabled: boolean;
  joints: number;
  armEnabled: boolean;
  levels: number;
  send: (held: Held) => void;
  onAction: (action: ArmAction) => void;
}

/** The keyboard and the hold buttons of the ARM page, while the page is shown. Returns what a hold button
 *  calls. Keys typed into a text field are left alone, and so are those with Ctrl, Alt or Meta. */
export function useArmKeys(options: ArmKeysOptions): (joint: number, direction: 1 | -1, on: boolean) => void {
  const latest = useRef(options);
  latest.current = options;
  const reporter = useRef<JogReporter | null>(null);
  if (!reporter.current) reporter.current = new JogReporter((held) => latest.current.send(held));

  useEffect(() => {
    if (!options.enabled) reporter.current?.releaseAll();
  }, [options.enabled]);

  useEffect(() => {
    const jog = reporter.current!;
    const typing = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      return !!target && (['INPUT', 'SELECT', 'TEXTAREA'].includes(target.tagName) || target.isContentEditable);
    };
    const onDown = (event: KeyboardEvent) => {
      if (typing(event) || event.ctrlKey || event.altKey || event.metaKey) return;
      const joint = jointOfKey(event.code, latest.current.joints);
      if (joint) {
        event.preventDefault();
        if (latest.current.enabled) jog.set(joint[0], joint[1], true);
        return;
      }
      const action = armKeyAction(event.code, latest.current.armEnabled, latest.current.levels);
      if (!action) return;
      event.preventDefault(); // Space would press the button that has the focus, or scroll the page
      if (!event.repeat && latest.current.enabled) latest.current.onAction(action);
    };
    const onUp = (event: KeyboardEvent) => {
      const joint = jointOfKey(event.code, JOINT_KEYS.length);
      if (joint) jog.set(joint[0], joint[1], false);
    };
    const letGo = () => jog.releaseAll();
    const onVisibility = () => {
      if (document.hidden) jog.releaseAll();
    };
    window.addEventListener('keydown', onDown);
    window.addEventListener('keyup', onUp);
    window.addEventListener('blur', letGo);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.removeEventListener('keydown', onDown);
      window.removeEventListener('keyup', onUp);
      window.removeEventListener('blur', letGo);
      document.removeEventListener('visibilitychange', onVisibility);
      jog.releaseAll();
    };
  }, []);

  return (joint, direction, on) => {
    if (on && !latest.current.enabled) return;
    reporter.current?.set(joint, direction, on);
  };
}
