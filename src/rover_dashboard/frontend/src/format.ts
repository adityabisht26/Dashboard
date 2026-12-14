// Numbers as they are shown. Nothing is invented: a value that is not there is shown as a dash.

export const DASH = '—';

export function fixed(value: number | null | undefined, digits = 1, unit = ''): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return DASH;
  return value.toFixed(digits) + unit;
}

export function kbit(bitsPerSecond: number | null | undefined): string {
  if (bitsPerSecond === null || bitsPerSecond === undefined || !Number.isFinite(bitsPerSecond)) return DASH;
  return bitsPerSecond >= 1e6 ? (bitsPerSecond / 1e6).toFixed(2) + ' Mbit/s' : Math.round(bitsPerSecond / 1e3) + ' kbit/s';
}

export function age(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return DASH;
  if (seconds < 10) return seconds.toFixed(1) + ' s';
  if (seconds < 120) return Math.round(seconds) + ' s';
  return Math.round(seconds / 60) + ' min';
}

/** m:ss of a number of seconds; negative values count up after the limit with a minus sign. */
export function clock(seconds: number): string {
  const sign = seconds < 0 ? '-' : '';
  const whole = Math.floor(Math.abs(seconds));
  return `${sign}${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, '0')}`;
}

/** A length of time: m:ss below an hour, h:mm:ss above. */
export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return DASH;
  const whole = Math.max(0, Math.floor(seconds));
  const hours = Math.floor(whole / 3600);
  const rest = clock(whole % 3600);
  return hours ? `${hours}:${rest.padStart(5, '0')}` : rest;
}

/** A file's size. */
export function sizeText(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes)) return DASH;
  if (bytes < 1e3) return `${bytes} B`;
  if (bytes < 1e6) return `${Math.round(bytes / 1e3)} kB`;
  if (bytes < 1e9) return `${(bytes / 1e6).toFixed(1)} MB`;
  return `${(bytes / 1e9).toFixed(2)} GB`;
}

/** Who drives: AUTONOMOUS, or MANUAL for the modes in which the operators do (TELEOP, RECON). */
export function driver(mode: string | undefined): 'MANUAL' | 'AUTONOMOUS' | undefined {
  if (!mode) return undefined;
  return mode === 'AUTONOMOUS' ? 'AUTONOMOUS' : 'MANUAL';
}

export function degrees(value: number | null | undefined, digits = 6): string {
  return value === null || value === undefined || !Number.isFinite(value) ? DASH : value.toFixed(digits);
}

export function megabytes(value: number | null | undefined): string {
  if (value === null || value === undefined) return DASH;
  return value >= 1024 ? (value / 1024).toFixed(1) + ' GB' : value + ' MB';
}

/** What an obstacle of the depth camera is, by its shape (rover_interfaces/Obstacle: KIND_RAISED, KIND_DROP). */
export const KIND: Record<number, string> = { 0: 'raised', 1: 'drop' };
export const GEO: Record<number, string> = { 0: 'no position on the globe', 1: 'from the localisation', 2: 'flat-earth estimate' };

/** A request to the rover in a few words, for the list of what this browser asked. */
export function described(body: Record<string, unknown>): string {
  if (body.t === 'setting' || body.t === 'parameter') return `${String(body.name)} = ${String(body.value)}`;
  if (body.t === 'mode') return `mode ${String(body.mode)}`;
  if (body.t === 'cloud') return 'point cloud';
  if (body.t === 'arm') return body.on ? 'arm' : 'disarm';
  if (body.t === 'speed') return `speed level ${String(body.level)}`;
  if (body.t === 'science') return `ABEx ${String(body.action)}${body.site ? ' site ' + String(body.site) : ''}`;
  if (body.t === 'camera') return body.action === 'photo' ? `photo of ${String(body.stream)}` : `recording of ${String(body.stream)} ${body.on ? 'on' : 'off'}`;
  if (body.t === 'streams' && body.set && typeof body.set === 'object') {
    const entries = Object.entries(body.set as Record<string, boolean>);
    if (entries.length > 3) return `${entries.filter(([, on]) => on).length} streams on, ${entries.filter(([, on]) => !on).length} off`;
    return entries.map(([name, on]) => `${name} ${on ? 'on' : 'off'}`).join(', ');
  }
  return String(body.t);
}
