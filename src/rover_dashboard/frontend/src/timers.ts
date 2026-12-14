// The mission timers (10 min recon, 15 min delivery). They live in the browser only: nothing is sent to the
// rover, so they work in every mission mode. Times are ms of the browser's clock.

export interface Timer {
  limit: number; // s
  startedAt: number | null; // running since; null = stopped
  banked: number; // ms that had run before the last stop
}

export function fresh(limit: number): Timer {
  return { limit, startedAt: null, banked: 0 };
}

export function start(timer: Timer, now: number): Timer {
  return timer.startedAt === null ? { ...timer, startedAt: now } : timer;
}

export function stop(timer: Timer, now: number): Timer {
  return timer.startedAt === null ? timer : { ...timer, startedAt: null, banked: timer.banked + now - timer.startedAt };
}

export function reset(timer: Timer): Timer {
  return fresh(timer.limit);
}

export function elapsed(timer: Timer, now: number): number {
  return (timer.banked + (timer.startedAt === null ? 0 : now - timer.startedAt)) / 1000;
}

/** Seconds left; negative once the limit has passed. */
export function remaining(timer: Timer, now: number): number {
  return timer.limit - elapsed(timer, now);
}

export function parse(text: string | null, limit: number): Timer {
  try {
    const stored = JSON.parse(text ?? '');
    if (typeof stored.banked === 'number' && (stored.startedAt === null || typeof stored.startedAt === 'number')) {
      return { limit, startedAt: stored.startedAt, banked: stored.banked };
    }
  } catch {
    // nothing stored, or not ours
  }
  return fresh(limit);
}
