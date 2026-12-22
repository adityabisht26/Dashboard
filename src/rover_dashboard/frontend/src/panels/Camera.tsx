import { useEffect, useState } from 'react';
import { browserPhotoName, CAMERA_TILES, download, downloadBlob, fileUrl } from '../cameras';
import { duration, fixed, sizeText } from '../format';
import { ask, useHello, useLive, usePageStreams } from '../hooks';
import { link } from '../link/connection';
import { asBlob } from '../link/protocol';
import type { Cameras, CameraTile, CameraTileState, OutletStatus, PictureDescription, Recording, Status, VideoState } from '../link/types';
import { Choice } from '../widgets/basics';
import { VideoCanvas } from '../widgets/VideoCanvas';

// The rover's six cameras at once: the drive camera, the D455's colour camera and up to four more USB cameras,
// each as large as its camera makes it (1920 x 1080 for the USB cameras). Three things per tile: EXPAND (that
// camera alone on the page, the others paused so that it has the link to itself), RECORD (on the rover, the
// camera's own pictures in an AVI file) and PHOTO (the newest picture kept on the rover, a copy downloaded here).
// PICTURES SENT sets the height all six are sent at (1080p, 720p, 480p): a taller picture is shrunk on the
// rover, which saves the link; what the cameras take, the recordings and the photos stay as they are.
// See rover_dashboard/cameras.py.

interface Notice {
  text: string;
  tone: string;
  at: number;
}
const NOTICE_MS = 10000;
const FILES_SHOWN = 6;
const HEIGHTS = [1080, 720, 480];
const BITRATES = [300, 800, 1500, 3000]; // kbit/s for each of the cameras but the drive camera

export function Camera({ status, now }: { status?: Status; now: number }) {
  const hello = useHello();
  const tiles = hello?.cameras?.length ? hello.cameras : CAMERA_TILES;
  const streams = tiles.map((tile) => tile.stream);
  const doc = useLive<Cameras>('cameras', now, 5000)?.payload;
  const [expanded, setExpanded] = useState<string | null>(null);
  const locked = status?.read_only ?? false;
  const outlets = status?.link.streams;
  usePageStreams(expanded ? [expanded, 'cameras'] : [...streams, 'cameras'], [...streams, 'cameras'], status);

  useEffect(() => {
    if (!expanded || locked) return; // AUTONOMOUS takes no stream switches: then EXPAND only changes the page
    const others = streams.filter((stream) => stream !== expanded); // also those asked for and not yet on
    void ask({ t: 'streams', set: Object.fromEntries(others.map((stream) => [stream, false])) });
  }, [expanded]); // once for each EXPAND; BACK switches them on again (usePageStreams)

  useEffect(() => {
    if (!expanded) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setExpanded(null);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [expanded]);

  const shown = expanded ? tiles.filter((tile) => tile.stream === expanded) : tiles;
  const others = status?.settings['cameras.height']; // the D455 and cameras 3 to 6
  const drive = status?.settings['drive_video.height']; // the drive camera has its own: set on TRAVERSAL
  const driveKbps = status?.settings['drive_video.kbps'];
  const kbps = status?.settings['cameras.kbps'];
  const set = (name: string, value: number) => void ask({ t: 'setting', name, value });
  return (
    <div className="cameras">
      <div className="cam-bar">
        <span className="cam-files-title">D455 AND CAMERAS 3 TO 6</span>
        <Choice options={HEIGHTS} value={others ?? 0} onChange={(value) => set('cameras.height', value)} unit="p" disabled={locked || others === undefined} hint={locked ? 'read-only in AUTONOMOUS' : 'the height of the video of each of these cameras as the rover sends it'} />
        <span className="cam-files-title">KBIT/S EACH</span>
        <Choice options={BITRATES} value={kbps ?? 0} onChange={(value) => set('cameras.kbps', value)} disabled={locked || kbps === undefined} hint={locked ? 'read-only in AUTONOMOUS' : 'what each of these cameras takes of the radio link'} />
        <span className="note">
          drive camera: {drive ?? '—'}p at {driveKbps ?? '—'} kbit/s (set on TRAVERSAL) · sent as H.264 video; a taller picture is shrunk on the rover · recordings and photos keep the camera&apos;s own pictures at their own size
        </span>
      </div>
      <div className={expanded ? 'cam-grid cam-grid-one' : 'cam-grid'}>
        {shown.map((tile) => (
          <Tile
            key={tile.stream}
            tile={tile}
            state={doc?.tiles.find((entry) => entry.stream === tile.stream)}
            outlet={outlets?.[tile.stream]}
            video={status?.video?.[tile.stream]}
            now={now}
            locked={locked}
            expanded={expanded === tile.stream}
            onExpand={() => setExpanded(expanded === tile.stream ? null : tile.stream)}
          />
        ))}
      </div>
      <Files doc={doc} />
    </div>
  );
}

function Tile({
  tile,
  state,
  outlet,
  video,
  now,
  locked,
  expanded,
  onExpand,
}: {
  tile: CameraTile;
  state?: CameraTileState;
  outlet?: OutletStatus;
  video?: VideoState;
  now: number;
  locked: boolean;
  expanded: boolean;
  onExpand: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const say = (text: string, tone = '') => setNotice({ text, tone, at: Date.now() });
  const recording = state?.recording ?? null;
  const source = state?.source;

  const photo = async () => {
    if (locked) {
      // AUTONOMOUS takes no requests: this browser keeps the picture it shows, nothing is sent to the rover
      const frame = link.frame<Uint8Array, PictureDescription>(tile.stream).get();
      if (!frame) {
        say('PHOTO: no picture has arrived to keep', 'tone-bad');
        return;
      }
      const name = browserPhotoName(tile.stream, new Date());
      downloadBlob(asBlob(frame.payload, 'image/jpeg'), name);
      say(`AUTONOMOUS: the picture shown here (${frame.description.w} x ${frame.description.h}) is saved by this browser: ${name}`, 'tone-warn');
      return;
    }
    setBusy(true);
    const reply = await ask({ t: 'camera', action: 'photo', stream: tile.stream });
    setBusy(false);
    if (!reply.ok) {
      say(`PHOTO: ${reply.reason}`, 'tone-bad');
      return;
    }
    const file = String(reply.file);
    download(fileUrl(file), file);
    say(`PHOTO ${String(reply.w)} x ${String(reply.h)}, ${sizeText(Number(reply.size))}: kept on the rover as ${file}; a copy is downloading here`);
  };

  const record = async () => {
    const on = !recording;
    setBusy(true);
    const reply = await ask({ t: 'camera', action: 'record', stream: tile.stream, on });
    setBusy(false);
    if (!reply.ok) {
      say(`RECORD: ${reply.reason}`, 'tone-bad');
      return;
    }
    if (on) {
      say(`RECORDING on the rover: ${String(reply.file)}`);
      return;
    }
    const done = reply.recording as Recording | undefined; // what was written
    if (!done?.frames) {
      say(`RECORD: ${done?.reason || 'nothing was recorded'}`, 'tone-warn');
      return;
    }
    const more = done.files.length > 1 ? ` and ${done.files.length - 1} more` : '';
    const dropped = done.dropped ? ` · ${done.dropped} pictures dropped: the disk was too slow` : '';
    say(`SAVED on the rover: ${done.file}${more} · ${duration(done.seconds)} · ${done.frames} pictures · ${sizeText(done.bytes)}${dropped}`, done.dropped ? 'tone-warn' : '');
  };

  const fresh = notice && Date.now() - notice.at < NOTICE_MS ? notice : null;
  const stopped = !recording && state?.last?.reason?.startsWith('stopped') ? state.last : null;
  const about = [source?.name, source?.device, source?.text].filter(Boolean).join(' · ');
  return (
    <div className={`cam-tile ${recording ? 'cam-tile-rec' : ''}`}>
      <div className="cam-head">
        <span className="cam-label">{tile.label}</span>
        <span className={`cam-source ${source?.level === 2 ? 'tone-bad' : ''}`} title={about}>
          {source?.name || source?.text || ''}
        </span>
        <span className="cam-buttons">
          <button type="button" onClick={onExpand} title={expanded ? 'Back to all six (Esc)' : 'This camera alone on the page; the others pause'}>
            {expanded ? 'BACK' : 'EXPAND'}
          </button>
          <button
            type="button"
            className={recording ? 'cam-rec-on' : ''}
            disabled={busy || locked}
            onClick={() => void record()}
            title={locked ? 'AUTONOMOUS takes no requests: a recording started before goes on' : recording ? 'Stop the recording' : 'Record on the rover, the pictures as the camera makes them'}
          >
            {recording ? '■ STOP' : '● RECORD'}
          </button>
          <button type="button" disabled={busy} onClick={() => void photo()} title={locked ? 'AUTONOMOUS: this browser keeps the picture it shows' : 'The newest picture, kept on the rover; a copy comes here'}>
            PHOTO
          </button>
        </span>
      </div>
      <VideoCanvas stream={tile.stream} label={tile.label} now={now} outlet={outlet} video={video} locked={locked}>
        {recording && (
          <div className="cam-rec">
            <span className="cam-rec-dot">●</span> REC {duration(recording.seconds)} · {sizeText(recording.bytes)}
            {recording.dropped > 0 && <span className="tone-warn"> · {recording.dropped} dropped</span>}
          </div>
        )}
        {(fresh || stopped) && <div className={`cam-notice ${fresh ? fresh.tone : 'tone-bad'}`}>{fresh ? fresh.text : `RECORDING STOPPED: ${stopped?.reason}`}</div>}
      </VideoCanvas>
    </div>
  );
}

/** The recordings and photos on the rover: where, how many, the free space and the newest to fetch. */
function Files({ doc }: { doc?: Cameras }) {
  if (!doc) {
    return (
      <div className="cam-files">
        <span className="cam-files-title">ON THE ROVER</span>
        <span className="note">no word from the rover about its recordings and photos</span>
      </div>
    );
  }
  const low = doc.free_gb !== null && doc.free_gb < doc.min_free_gb * 2;
  return (
    <div className="cam-files">
      <span className="cam-files-title">ON THE ROVER</span>
      <span className="note" title="cameras.folder">
        {doc.folder}
      </span>
      <span>
        {doc.count} files · {sizeText(doc.bytes)}
      </span>
      <span className={low ? 'tone-warn' : ''} title={`a recording stops below ${doc.min_free_gb} GB free (cameras.min_free_gb)`}>
        {doc.free_gb === null ? 'free space not known' : `${fixed(doc.free_gb, 1)} GB free`}
      </span>
      {doc.files.slice(0, FILES_SHOWN).map((file) => {
        const text = `${file.kind === 'photo' ? 'PHOTO' : 'VIDEO'} ${file.camera} ${new Date(file.time * 1000).toTimeString().slice(0, 8)} · ${sizeText(file.bytes)}`;
        return file.busy ? (
          <span key={file.name} className="cam-file cam-file-busy" title={`${file.name}: being recorded`}>
            ● {text}
          </span>
        ) : (
          <a key={file.name} className="cam-file" href={fileUrl(file.name)} download={file.name} title={`${file.name}: download`}>
            {text} ↓
          </a>
        );
      })}
    </div>
  );
}
