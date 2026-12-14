// Driving from a page of the dashboard (TRAVERSAL, ABEX): the keyboard, arming and speed level, with what the
// rover reports about them. See driving.ts for the keys and rover_dashboard/drive.py for what the rover does.

import type { RefObject } from 'react';
import { useDriveKeys, type Action } from './driving';
import { ask, useLive } from './hooks';
import { link } from './link/connection';
import { useCell } from './link/store';
import type { Drive, Status } from './link/types';

export function toggleFullscreen(element: HTMLElement | null): void {
  if (document.fullscreenElement) void document.exitFullscreen().catch(() => undefined);
  else if (element?.requestFullscreen) void element.requestFullscreen().catch(() => undefined);
}

export function useDrive(status: Status | undefined, now: number, stage: RefObject<HTMLElement>, onMap?: () => void) {
  const drive = useLive<Drive>('drive', now, 2500)?.payload;
  const reply = useCell(link.driveReply);
  const connected = useCell(link.state).phase === 'open';
  const locked = status?.read_only ?? false;
  const on = drive?.available ? drive : undefined;
  const act = (action: Action) => {
    if (action.t === 'fullscreen') toggleFullscreen(stage.current);
    else if (action.t === 'map') onMap?.();
    else if (!locked && on) void ask(action.t === 'arm' ? { t: 'arm', on: action.on } : { t: 'speed', level: action.level });
  };
  useDriveKeys({
    enabled: !!on && !locked && connected,
    armed: on?.armed ?? false,
    level: on?.speed_level ?? 1,
    levels: on?.levels ?? 5,
    send: (keys) => link.tell({ t: 'drive', keys }),
    onAction: act,
  });
  return {
    drive,
    reply,
    connected,
    locked,
    arm: (value: boolean) => act({ t: 'arm', on: value }),
    speed: (level: number) => act({ t: 'speed', level }),
  };
}
