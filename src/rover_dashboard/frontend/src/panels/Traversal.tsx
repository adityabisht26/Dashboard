import { useRef } from 'react';
import { ask, useHello, useLive, usePageStreams } from '../hooks';
import { useStored } from '../link/store';
import type { Gps, Objects, Status } from '../link/types';
import { toggleFullscreen, useDrive } from '../useDrive';
import { Choice } from '../widgets/basics';
import { DriveHud, KeyHints } from '../widgets/DriveHud';
import { GpsMap } from '../widgets/GpsMap';
import { VideoCanvas } from '../widgets/VideoCanvas';

// Driving the rover: the drive camera as large as the page (F: the whole screen), the read-outs of the team's
// VYOMI dashboard over its right side and the GNSS map over its lower left corner (M: small, large, off).

const HEIGHTS = [1080, 720, 480];
const RATES = [30, 15, 5];
const BITRATES = [500, 1000, 1500, 3000, 6000]; // kbit/s
const MAP_SIZES = ['small', 'large', 'off'] as const;
type MapSize = (typeof MAP_SIZES)[number];

export function Traversal({ status, now }: { status?: Status; now: number }) {
  const hello = useHello();
  const stage = useRef<HTMLDivElement>(null);
  const [map, setMap] = useStored<MapSize>('dashboard.traversal.map', 'small');
  const [fill, setFill] = useStored<boolean>('dashboard.traversal.fill', true);
  const nextMap = () => setMap(MAP_SIZES[(MAP_SIZES.indexOf(map) + 1) % MAP_SIZES.length]);
  const { drive, reply, connected, locked, arm, speed } = useDrive(status, now, stage, nextMap);
  const gps = useLive<Gps>('gps', now, 5000)?.payload;
  const objects = useLive<Objects>('objects', now)?.payload;
  usePageStreams(['drive_video', 'drive', 'gps'], ['drive_video'], status);
  const height = status?.settings['drive_video.height'];
  const rate = status?.settings['rate.drive_video'];
  const kbps = status?.settings['drive_video.kbps'];
  const set = (name: string, value: number) => void ask({ t: 'setting', name, value });
  return (
    <div className="traversal" ref={stage}>
      <VideoCanvas stream="drive_video" label="DRIVE CAMERA" now={now} outlet={status?.link.streams.drive_video} video={status?.video?.drive_video} locked={locked} fill={fill}>
        <div className="trav-bar">
          <span title="Height of the video the rover sends (H.264): a taller picture from the camera is shrunk on the rover">
            VIDEO <Choice options={HEIGHTS} value={height ?? 0} onChange={(value) => set('drive_video.height', value)} unit="p" />
          </span>
          <span title="Pictures per second of the video">
            RATE <Choice options={RATES} value={rate ?? 0} onChange={(value) => set('rate.drive_video', value)} />
          </span>
          <span title="What the video takes of the radio link, kbit/s: lower when the link is weak, higher for a finer picture">
            KBIT/S <Choice options={BITRATES} value={kbps ?? 0} onChange={(value) => set('drive_video.kbps', value)} />
          </span>
          <button
            type="button"
            onClick={() => setFill(!fill)}
            title="FILL: the picture covers the whole page, without black beside it; where its shape differs from the window's, a strip is cut off at its edges (top and bottom in a wide window). FIT: all of the picture, with black beside it"
          >
            PICTURE {fill ? 'FILL' : 'FIT'}
          </button>
          <button type="button" onClick={nextMap} title="M">
            MAP {map.toUpperCase()}
          </button>
          <button type="button" onClick={() => toggleFullscreen(stage.current)} title="F">
            FULL SCREEN
          </button>
        </div>
        <div className="trav-hud">
          <DriveHud drive={drive} you={hello?.you} reply={reply} locked={locked} connected={connected} onArm={arm} onSpeed={speed} />
        </div>
        {map !== 'off' && (
          <div className={`trav-map trav-map-${map}`}>
            <GpsMap gps={gps} objects={objects?.map?.objects} compact={map === 'small'} />
          </div>
        )}
        <div className="trav-keys">
          <KeyHints />
        </div>
      </VideoCanvas>
    </div>
  );
}
