import { useEffect, useRef, useState } from 'react';
import { age, fixed } from '../format';
import { latLonText } from '../geo';
import { ask, useHello, useLive, usePageStreams, useStream } from '../hooks';
import { useStored } from '../link/store';
import type { Gps, Objects, PanoramaRecord, Reply, Science, ScienceChannel, Site, Status } from '../link/types';
import { useDrive } from '../useDrive';
import { Panel, Readout } from '../widgets/basics';
import { DriveStrip, KeyHints } from '../widgets/DriveHud';
import { GpsMap } from '../widgets/GpsMap';
import { VideoCanvas } from '../widgets/VideoCanvas';

// The Astrobiology Expedition (rulebook 3.2): the drive camera and the map to reach a site, the science kit's
// readings, and the records the AbEx Mission Report is written from: sites with their place on the globe,
// readings, close-up photos and panoramas stitched on the rover. Everything is written on the rover
// (rover_dashboard/science.py) and comes back as one ZIP.

const HISTORY = 120; // readings kept for the small graphs: one minute at two a second
const STALE_S = 5;
const KEEP: Record<string, string> = { done: '', stitching: 'tone-warn', taking: 'tone-warn', failed: 'tone-bad', cancelled: 'note' };

function science(body: Record<string, unknown>): Promise<Reply> {
  return ask({ t: 'science', ...body });
}

/** The readings of each channel in the last minute, for the small graphs; kept in this browser only. */
function useHistory(): Record<string, number[]> {
  const frame = useStream<Science>('science');
  const series = useRef<Record<string, number[]>>({});
  useEffect(() => {
    if (!frame) return;
    for (const channel of frame.payload.channels) {
      const values = (series.current[channel.key] ??= []);
      if (channel.value !== null && channel.age_s !== null && channel.age_s < STALE_S) values.push(channel.value);
      if (values.length > HISTORY) values.splice(0, values.length - HISTORY);
    }
  }, [frame]);
  return series.current;
}

function Sparkline({ values }: { values: number[] }) {
  if (values.length < 2) return <svg className="spark" />;
  const low = Math.min(...values);
  const high = Math.max(...values);
  const span = high - low || 1;
  const points = values.map((value, i) => `${((i / (values.length - 1)) * 100).toFixed(1)},${(17 - ((value - low) / span) * 15).toFixed(1)}`).join(' ');
  return (
    <svg className="spark" viewBox="0 0 100 18" preserveAspectRatio="none">
      <polyline points={points} />
    </svg>
  );
}

function ChannelRow({ channel, values }: { channel: ScienceChannel; values: number[] }) {
  const stale = channel.age_s !== null && channel.age_s > STALE_S;
  let state = '';
  if (!channel.count) state = 'no messages';
  else if (channel.invalid) state = 'not a number';
  else if (stale) state = `${age(channel.age_s)} old`;
  return (
    <div className={`channel ${!channel.count ? 'channel-none' : stale ? 'channel-stale' : ''}`} title={`${channel.topic} (${channel.type})`}>
      <span className="channel-label">
        {channel.label}
        {channel.required && <span className="channel-required">REQUIRED</span>}
      </span>
      <Sparkline values={values} />
      <span className="channel-value">
        {channel.value === null ? '—' : fixed(channel.value, Math.abs(channel.value) >= 100 ? 1 : 2)}
        <span className="channel-unit"> {channel.unit}</span>
      </span>
      <span className={`channel-state ${!channel.count || channel.invalid ? 'tone-bad' : stale ? 'tone-warn' : ''}`}>{state || age(channel.age_s)}</span>
    </div>
  );
}

function Expedition({ data, locked, onDone }: { data?: Science; locked: boolean; onDone: (text: string, ok: boolean) => void }) {
  const [sure, setSure] = useState(0);
  const recorded = !!data?.expedition;
  const fresh = Date.now() - sure < 4000;
  return (
    <Panel title="ABEX EXPEDITION" right={data?.expedition || 'nothing recorded yet'}>
      <Readout label="RECORDS ON THE ROVER" value={<span className="small-path">{data?.folder ?? '—'}</span>} />
      <Readout label="SITES · READINGS LOGGED" value={data ? `${data.sites.length} · ${data.readings}` : '—'} />
      {data?.problem && <div className="tone-bad notice">{data.problem}</div>}
      <div className="controls-row">
        <a className={`button ${recorded ? '' : 'button-off'}`} href="api/abex/export.zip" download title="sites.csv, readings.csv, abex.json and every photo, panorama and panorama picture">
          DOWNLOAD ZIP
        </a>
        <button
          type="button"
          disabled={locked || !recorded || !!data?.taking}
          title="The records so far stay on the rover; the next site starts a new folder"
          onClick={() => {
            if (!fresh) {
              setSure(Date.now());
              return;
            }
            setSure(0);
            void science({ action: 'expedition' }).then((reply) => onDone(reply.ok ? 'a new expedition starts with the next site' : reply.reason, reply.ok));
          }}
        >
          {fresh ? 'SURE? CLICK AGAIN' : 'NEW EXPEDITION'}
        </button>
      </div>
    </Panel>
  );
}

function panoramaLine(record: PanoramaRecord): string {
  if (record.state === 'done') {
    return `1:${fixed(record.ratio, 1)} · ${record.size ? record.size.join(' x ') : ''} · ${record.message}${record.heading_deg === null ? ' · no heading entered' : ` · first picture ${fixed(record.heading_deg, 0)}°`}`;
  }
  if (record.state === 'taking') return `${record.frames} pictures so far`;
  if (record.state === 'stitching') return `stitching ${record.frames} pictures on the rover…`;
  return record.message;
}

function SitePanel({
  data,
  site,
  locked,
  onChoose,
  onShow,
  onDone,
}: {
  data?: Science;
  site?: Site;
  locked: boolean;
  onChoose: (number: number) => void;
  onShow: (name: string) => void;
  onDone: (text: string, ok: boolean) => void;
}) {
  const [name, setName] = useState('');
  const [heading, setHeading] = useState('');
  const [note, setNote] = useState<{ site: number; text: string } | null>(null);
  const sites = data?.sites ?? [];
  const taking = data?.taking ?? null;
  const run = (body: Record<string, unknown>, done: (reply: Reply) => string) =>
    void science(body).then((reply) => onDone(reply.ok ? done(reply) : reply.reason, reply.ok));
  const headingValue = heading.trim() === '' ? null : Number(heading);
  const headingBad = headingValue !== null && !(headingValue >= 0 && headingValue <= 360);
  const draft = note && site && note.site === site.number ? note.text : site?.note ?? '';
  return (
    <Panel title="SITE" right={site ? `S${site.number} · ${site.time}` : 'no site yet'}>
      <div className="controls-row">
        <select value={site?.number ?? ''} onChange={(event) => onChoose(Number(event.target.value))} disabled={!sites.length} aria-label="site">
          {!sites.length && <option value="">—</option>}
          {sites.map((entry) => (
            <option key={entry.number} value={entry.number}>
              S{entry.number} {entry.name}
            </option>
          ))}
        </select>
        <input value={name} maxLength={60} placeholder="name of a new site" onChange={(event) => setName(event.target.value)} aria-label="name of a new site" />
        <button
          type="button"
          disabled={locked}
          title="A new site at the rover's position now (from the GNSS; none is made up without a fix)"
          onClick={() =>
            run({ action: 'site', name }, (reply) => {
              setName('');
              if (typeof reply.site === 'number') onChoose(reply.site);
              return `site ${String(reply.site)} recorded · position: ${String(reply.position)}`;
            })
          }
        >
          NEW SITE
        </button>
      </div>
      {!site ? (
        <div className="note">NEW SITE records the rover's position as a site; the first site starts the expedition's folder.</div>
      ) : (
        <>
          <Readout label="POSITION (WGS 84)" value={site.lat === null ? <span className="tone-bad">none · {site.fix_note}</span> : latLonText(site.lat, site.lon)} />
          <Readout label="ALTITUDE · ACCURACY" value={`${site.alt === null ? 'not reported' : fixed(site.alt, 1) + ' m'} · ${site.accuracy_m === null ? 'not reported' : '±' + fixed(site.accuracy_m, 1) + ' m'}`} />
          <Readout label="FIX" value={`${site.fix} · ${site.fix_note}`} />
          <div className="controls-row">
            <button type="button" disabled={locked} title="Take the rover's position now for this site" onClick={() => run({ action: 'locate', site: site.number }, () => `site ${site.number}: position taken again`)}>
              LOCATE AGAIN
            </button>
            <button
              type="button"
              disabled={locked}
              title="One row of every channel's newest value for this site (readings.csv)"
              onClick={() => run({ action: 'reading', site: site.number }, (reply) => `site ${site.number}: readings logged, ${String(reply.values)} channels with a value`)}
            >
              LOG READINGS ({site.readings})
            </button>
            <button
              type="button"
              disabled={locked}
              title="The drive camera's newest picture, as the camera made it (a scale may be added afterwards, rulebook 3.2)"
              onClick={() => run({ action: 'photo', site: site.number }, (reply) => `${String(reply.file)} kept`)}
            >
              CLOSE-UP PHOTO ({site.photos.length})
            </button>
          </div>
          {site.photos.length > 0 && (
            <div className="files">
              {site.photos.map((file) => (
                <button type="button" className="file" key={file} onClick={() => onShow(file)}>
                  {file.split('/')[1]}
                </button>
              ))}
            </div>
          )}

          <div className="sub-title">PANORAMA</div>
          {taking && taking.site === site.number ? (
            <div className="controls-row">
              <span className="tone-warn">
                TAKING · {taking.frames} / {taking.most} pictures · {fixed(taking.seconds, 0)} s · turn the rover slowly on the spot
              </span>
              <button type="button" disabled={locked} onClick={() => run({ action: 'panorama', site: site.number, run: false }, () => 'stitching on the rover')}>
                STOP AND STITCH
              </button>
              <button type="button" disabled={locked} onClick={() => run({ action: 'cancel' }, () => 'panorama cancelled; its pictures are kept')}>
                CANCEL
              </button>
            </div>
          ) : taking ? (
            <div className="note">a panorama of site {taking.site} is being taken</div>
          ) : (
            <div className="controls-row">
              <input
                type="number"
                min={0}
                max={360}
                value={heading}
                placeholder="heading °"
                className={headingBad ? 'input-bad' : ''}
                title="Where the camera faces at the first picture, degrees from north (read off a compass). Optional: written in the caption."
                onChange={(event) => setHeading(event.target.value)}
                aria-label="heading of the first picture"
              />
              <button
                type="button"
                disabled={locked || headingBad}
                title={`One picture every ${fixed(data?.taking?.interval_s ?? 1, 1)} s while the rover turns on the spot, then stitched on the rover`}
                onClick={() => run({ action: 'panorama', site: site.number, run: true, heading: headingValue }, () => 'panorama started: turn the rover slowly on the spot (A or D)')}
              >
                START PANORAMA
              </button>
              <span className="note">turn on the spot at a low speed level; STOP when the turn is done</span>
            </div>
          )}
          {site.panoramas.map((record) => (
            <div className="panorama-row" key={record.number}>
              <span className={KEEP[record.state] ?? ''}>
                #{record.number} {record.state.toUpperCase()}
              </span>
              <span className="note">{panoramaLine(record)}</span>
              {record.state === 'done' && record.file && (
                <button type="button" className="file" onClick={() => onShow(record.file)}>
                  SHOW
                </button>
              )}
            </div>
          ))}

          <div className="sub-title">NOTE</div>
          <textarea
            className="site-note"
            value={draft}
            maxLength={1000}
            rows={3}
            placeholder="what is seen here: soil, rocks, the life-detection assay's result …"
            onChange={(event) => setNote({ site: site.number, text: event.target.value })}
          />
          <div className="controls-row">
            <button
              type="button"
              disabled={locked || draft === site.note}
              onClick={() =>
                run({ action: 'note', site: site.number, text: draft }, () => {
                  setNote(null);
                  return `site ${site.number}: note kept`;
                })
              }
            >
              SAVE NOTE
            </button>
          </div>
        </>
      )}
    </Panel>
  );
}

type Check = [string, boolean | null, string]; // what, done (null: not known here), how

function checks(site: Site | undefined, channels: ScienceChannel[]): Check[] {
  if (!site) return [];
  const done = site.panoramas.filter((record) => record.state === 'done');
  const wide = done.filter((record) => (record.ratio ?? 0) >= 3);
  const required = channels.filter((channel) => channel.required);
  const silent = required.filter((channel) => channel.value === null || (channel.age_s ?? Infinity) > STALE_S);
  const value = (key: string) => channels.find((channel) => channel.key === key);
  const depth = value('sample_depth');
  const mass = value('sample_mass');
  const sample = (channel: ScienceChannel | undefined, least: number, unit: string): Check => {
    const what = `sample ${unit === 'cm' ? 'depth' : 'mass'} ≥ ${least} ${unit}`;
    if (!channel) return [what, null, 'no channel for it'];
    if (channel.value === null || channel.age_s === null) return [what, null, 'no reading'];
    const reading = `${fixed(channel.value, 1)} ${channel.unit}`;
    if (channel.age_s > STALE_S) return [what, null, `last reading ${reading}, ${age(channel.age_s)} ago`];
    return [what, channel.value >= least, `${reading} now`];
  };
  const headed = wide.filter((record) => record.heading_deg !== null);
  return [
    ['position, WGS 84 decimal degrees', site.lat !== null, site.lat === null ? 'no fix: LOCATE AGAIN' : site.accuracy_m === null ? 'accuracy not reported by the GNSS' : `±${fixed(site.accuracy_m, 1)} m`],
    ['panorama at least 1:3 (height:width)', wide.length > 0, done.length ? `widest 1:${fixed(Math.max(...done.map((r) => r.ratio ?? 0)), 1)}` : 'none stitched'],
    headed.length
      ? ['panorama with directions', null, `caption: first picture faces ${fixed(headed[0].heading_deg, 0)}° from north; N/E/S/W are not marked on the picture`]
      : ['panorama with directions', wide.length ? false : null, 'enter the heading of the first picture before START: it goes into the caption'],
    ['close-up photo', site.photos.length > 0, 'a scale may be added afterwards'],
    ['readings logged at the site', site.readings > 0, `${site.readings} rows`],
    ['required analyses reporting now', required.length ? silent.length === 0 : null, silent.length ? `silent: ${silent.map((channel) => channel.label).join(', ')}` : 'soil temperature, humidity, pH, air pressure'],
    sample(depth, 10, 'cm'),
    sample(mass, 10, 'g'),
    ['life-detection assay', null, 'not measured here: write its result in the note'],
  ];
}

function Checklist({ site, channels }: { site?: Site; channels: ScienceChannel[] }) {
  const rows = checks(site, channels);
  return (
    <Panel title="RULEBOOK 3.2" right={site ? `site S${site.number}` : ''}>
      {!rows.length && <div className="note">for a site</div>}
      {rows.map(([what, done, how]) => (
        <div className="check" key={what}>
          <span className={done === true ? 'check-yes' : done === false ? 'check-no' : 'check-unknown'}>{done === true ? '✓' : done === false ? '✗' : '?'}</span>
          <span className="check-what">{what}</span>
          <span className="check-how">{how}</span>
        </div>
      ))}
      <div className="note">Report due within 30 min of the mission, at most 5 pages.</div>
    </Panel>
  );
}

function Viewer({ name, onClose }: { name: string; onClose: () => void }) {
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.code === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  return (
    <div className="viewer" role="dialog" aria-label={name} onClick={onClose}>
      <div className="viewer-head">
        {name} {loaded ? '' : '· loading over the link…'} <span className="note">· Esc or a click closes</span>
      </div>
      <img src={`api/abex/picture?name=${encodeURIComponent(name)}`} alt={name} onLoad={() => setLoaded(true)} />
    </div>
  );
}

export function Abex({ status, now }: { status?: Status; now: number }) {
  const hello = useHello();
  const stage = useRef<HTMLDivElement>(null);
  const { drive, reply } = useDrive(status, now, stage);
  const data = useLive<Science>('science', now, 3000)?.payload;
  const gps = useLive<Gps>('gps', now, 5000)?.payload;
  const objects = useLive<Objects>('objects', now)?.payload;
  const history = useHistory();
  usePageStreams(['drive_video', 'drive', 'gps', 'science'], ['drive_video'], status);
  const [chosen, setChosen] = useStored<number>('dashboard.abex.site', 0);
  const [shown, setShown] = useState('');
  const [result, setResult] = useState<{ text: string; ok: boolean; at: number } | null>(null);
  const locked = status?.read_only ?? false;
  const sites = data?.sites ?? [];
  const site = sites.find((entry) => entry.number === chosen) ?? sites[sites.length - 1];
  const channels = data?.channels ?? [];
  const done = (text: string, ok: boolean) => setResult({ text, ok, at: Date.now() });
  return (
    <div className="grid-abex">
      <div className="stage">
        <div className="abex-video" ref={stage}>
          <VideoCanvas stream="drive_video" label="DRIVE CAMERA" now={now} outlet={status?.link.streams.drive_video} topic={hello?.topics?.drive_video} locked={locked}>
            <div className="abex-strip">
              <DriveStrip drive={drive} you={hello?.you} reply={reply} />
            </div>
          </VideoCanvas>
        </div>
        <KeyHints map={false} />
        <div className="abex-map">
          <GpsMap gps={gps} objects={objects?.map?.objects} site={site?.number} />
        </div>
      </div>
      <div className="side">
        {locked && <div className="lock-note">AUTONOMOUS: nothing is recorded from here (rulebook 3.3.2)</div>}
        {result && now - result.at < 15000 && <div className={`result ${result.ok ? '' : 'tone-bad'}`}>{result.text}</div>}
        <Panel title="ON-BOARD ANALYSES" right={channels.length ? `${channels.filter((c) => c.count).length} of ${channels.length} channels report` : ''}>
          {!data && <div className="note">no ABEx data from the rover</div>}
          {channels.map((channel) => (
            <ChannelRow key={channel.key} channel={channel} values={history[channel.key] ?? []} />
          ))}
        </Panel>
        <SitePanel data={data} site={site} locked={locked} onChoose={setChosen} onShow={setShown} onDone={done} />
        <Checklist site={site} channels={channels} />
        <Expedition data={data} locked={locked} onDone={done} />
      </div>
      {shown && <Viewer name={shown} onClose={() => setShown('')} />}
    </div>
  );
}
