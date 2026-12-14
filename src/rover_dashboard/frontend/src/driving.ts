// The keyboard of the TRAVERSAL and ABEX pages: the keys of rover_control's dashboard. The drive keys that are
// down go to the rover 10 times a second while any is down, and once more when the last is let go. The rover
// stops when they stop coming (the dead man of rover_dashboard/drive.py): a stalled link, a frozen tab or a
// closed laptop stop the rover. Keys are read by their place on the keyboard (event.code), not by the letter
// they make, so that the layout of the keyboard does not matter.

import { useEffect, useRef } from 'react';

export type DriveKey = 'forward' | 'reverse' | 'left' | 'right' | 'boost';

export const DRIVE_CODES: Record<string, DriveKey> = {
  KeyW: 'forward',
  ArrowUp: 'forward',
  KeyS: 'reverse',
  ArrowDown: 'reverse',
  KeyA: 'left',
  ArrowLeft: 'left',
  KeyD: 'right',
  ArrowRight: 'right',
  ShiftLeft: 'boost',
  ShiftRight: 'boost',
};

export const REPEAT_MS = 100;

export type Action = { t: 'arm'; on: boolean } | { t: 'speed'; level: number } | { t: 'fullscreen' } | { t: 'map' };

/** What a key that does not drive asks for, given what the rover reports: R arms or disarms, Space disarms,
 *  Q / E one speed level down or up, 1 .. 5 a speed level, F full screen, M the map. */
export function keyAction(code: string, armed: boolean, level: number, levels: number): Action | null {
  if (code === 'KeyR') return { t: 'arm', on: !armed };
  if (code === 'Space') return { t: 'arm', on: false };
  if (code === 'KeyQ') return level > 1 ? { t: 'speed', level: level - 1 } : null;
  if (code === 'KeyE') return level < levels ? { t: 'speed', level: level + 1 } : null;
  const digit = /^(?:Digit|Numpad)([1-9])$/.exec(code);
  if (digit) return Number(digit[1]) <= levels ? { t: 'speed', level: Number(digit[1]) } : null;
  if (code === 'KeyF') return { t: 'fullscreen' };
  if (code === 'KeyM') return { t: 'map' };
  return null;
}

/** The drive keys held in this browser and their reports. `send` gets the held keys, sorted. */
export class KeyReporter {
  private held = new Set<DriveKey>();
  private timer: ReturnType<typeof setInterval> | undefined;

  constructor(private send: (keys: DriveKey[]) => void, private every = REPEAT_MS) {}

  keys(): DriveKey[] {
    return [...this.held].sort();
  }

  down(key: DriveKey): void {
    if (this.held.has(key)) return; // the keyboard's own repeat
    this.held.add(key);
    this.send(this.keys());
    if (this.timer === undefined) this.timer = setInterval(() => this.send(this.keys()), this.every);
  }

  up(key: DriveKey): void {
    if (!this.held.delete(key)) return;
    this.send(this.keys());
    if (!this.held.size) this.quiet();
  }

  /** Every key let go: the page lost the keyboard (another window, another tab, the page left). */
  releaseAll(): void {
    const had = this.held.size > 0;
    this.held.clear();
    this.quiet();
    if (had) this.send([]);
  }

  private quiet(): void {
    if (this.timer !== undefined) clearInterval(this.timer);
    this.timer = undefined;
  }
}

function typing(event: KeyboardEvent): boolean {
  const target = event.target as HTMLElement | null;
  return !!target && (['INPUT', 'SELECT', 'TEXTAREA'].includes(target.tagName) || target.isContentEditable);
}

export interface DriveKeysOptions {
  /** false: keys are not sent (no connection, AUTONOMOUS, rover_control missing); held ones are let go */
  enabled: boolean;
  armed: boolean;
  level: number;
  levels: number;
  send: (keys: DriveKey[]) => void;
  onAction: (action: Action) => void;
}

/** The keyboard of a driving page, while the page is shown. Keys typed into a text field are left alone, and
 *  so are those with Ctrl, Alt or Meta (the browser's own shortcuts). */
export function useDriveKeys(options: DriveKeysOptions): void {
  const latest = useRef(options);
  latest.current = options;
  const reporter = useRef<KeyReporter | null>(null);
  if (!reporter.current) reporter.current = new KeyReporter((keys) => latest.current.send(keys));

  useEffect(() => {
    if (!options.enabled) reporter.current?.releaseAll();
  }, [options.enabled]);

  useEffect(() => {
    const keys = reporter.current!;
    const onDown = (event: KeyboardEvent) => {
      if (typing(event) || event.ctrlKey || event.altKey || event.metaKey) return;
      const drive = DRIVE_CODES[event.code];
      if (drive) {
        event.preventDefault(); // the arrows would scroll the page
        if (latest.current.enabled) keys.down(drive);
        return;
      }
      const { armed, level, levels } = latest.current;
      const action = keyAction(event.code, armed, level, levels);
      if (!action) return;
      event.preventDefault();
      if (!event.repeat) latest.current.onAction(action);
    };
    const onUp = (event: KeyboardEvent) => {
      const drive = DRIVE_CODES[event.code];
      if (drive) keys.up(drive);
    };
    const letGo = () => keys.releaseAll();
    const onVisibility = () => {
      if (document.hidden) keys.releaseAll();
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
      keys.releaseAll();
    };
  }, []);
}
