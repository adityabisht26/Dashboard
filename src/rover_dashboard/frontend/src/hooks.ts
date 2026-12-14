import { useEffect, useRef } from 'react';
import { link } from './link/connection';
import type { Frame } from './link/protocol';
import { useCell } from './link/store';
import type { Hello, Reply, Status } from './link/types';

/** The newest frame of a stream, however old. */
export function useStream<P = unknown, D = Record<string, unknown>>(stream: string): Frame<P, D> | undefined {
  return useCell(link.frame<P, D>(stream));
}

/** The newest frame of a stream if it arrived within `maxAge` ms of `now`: old data is not shown as live. */
export function useLive<P = unknown, D = Record<string, unknown>>(
  stream: string,
  now: number,
  maxAge = 3000,
): Frame<P, D> | undefined {
  const frame = useStream<P, D>(stream);
  return frame && now - frame.received <= maxAge ? frame : undefined;
}

export function useStatus(now: number): Status | undefined {
  return useLive<Status>('status', now, 4000)?.payload;
}

export function useHello(): Hello | null {
  return useCell(link.hello);
}

export function ask(body: Record<string, unknown>): Promise<Reply> {
  return link.request(body);
}

/** What each page shown now wants (pages and windows within this browser tab), so that a page that is left
 *  switches off only what the page that comes next does not want. */
const wantedByPages = new Map<number, string[]>();
let pageCount = 0;

/** Streams a page needs, switched on while it is shown; the `heavy` ones are switched off again when the page
 *  is left, unless the next page wants them too (CAMERA and TRAVERSAL both show the drive camera). Never in
 *  AUTONOMOUS, which takes no stream switches: the page then shows what is on. */
export function usePageStreams(names: string[], heavy: string[], status: Status | undefined): void {
  const id = useRef(0);
  if (!id.current) id.current = ++pageCount;
  const asked = useRef(0);
  const askedOn = useRef(new Set<string>()); // asked for here: perhaps on before the status says so
  const latest = useRef(status);
  latest.current = status;
  const off = status && !status.read_only ? names.filter((name) => status.link.streams[name] && !status.link.streams[name].on) : [];
  const key = off.join(',');
  const all = names.join(',');
  useEffect(() => {
    wantedByPages.set(id.current, all.split(','));
  }, [all]);
  useEffect(() => {
    if (!key || Date.now() - asked.current < 3000) return;
    asked.current = Date.now();
    const wanted = key.split(',');
    wanted.forEach((name) => askedOn.current.add(name));
    void ask({ t: 'streams', set: Object.fromEntries(wanted.map((name) => [name, true])) });
  }, [key, status?.time]);
  useEffect(() => {
    const me = id.current;
    return () => {
      wantedByPages.delete(me);
      window.setTimeout(() => {
        // after the next page has said what it wants
        const last = latest.current;
        if (!last || last.read_only) return;
        const next = new Set([...wantedByPages.values()].flat());
        const on = heavy.filter((name) => !next.has(name) && (last.link.streams[name]?.on || askedOn.current.has(name)));
        if (on.length) void ask({ t: 'streams', set: Object.fromEntries(on.map((name) => [name, false])) });
      }, 0);
    };
  }, []); // once, when the page is left
}
