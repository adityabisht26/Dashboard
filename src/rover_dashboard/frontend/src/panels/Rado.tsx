import { useEffect, useState } from 'react';
import { degrees, fixed, GEO } from '../format';
import { useLive } from '../hooks';
import { useCell } from '../link/store';
import type { Objects, Status } from '../link/types';
import { photoKey, photos } from '../photos';
import { Panel } from '../widgets/basics';
import { Timers } from '../widgets/Timers';

interface Run {
  run: string;
  written: number;
}

/** RADO: the mission's two stages against the clock (RECON 10:00, DELIVERY 15:00), the mission objects of the
 *  object map with their photographs, and the files of a run for the judges. */
export function Rado({ status, now }: { status?: Status; now: number }) {
  const objects = useLive<Objects>('objects', now, 6000)?.payload;
  const pictures = useCell(photos);
  const [runs, setRuns] = useState<Run[]>([]);
  const [chosen, setChosen] = useState<string>('');
  const map = objects?.map;
  const current = map?.run ?? '';

  const load = () => {
    fetch('/api/recon/runs')
      .then((answer) => answer.json())
      .then((body: { runs: Run[] }) => setRuns(body.runs))
      .catch(() => setRuns([]));
  };
  useEffect(load, [current]);

  const run = chosen || current || runs[0]?.run || '';
  const query = run ? `?run=${encodeURIComponent(run)}` : '';
  const photoOff = status?.link.streams.photo?.on === false;
  return (
    <div className="recon">
      <div className="recon-bar">
        <Timers now={now} />
        <div className="export">
          <span className="readout-label">EXPORT RUN</span>
          <select value={run} onChange={(event) => setChosen(event.target.value)} onFocus={load}>
            {current && <option value={current}>{current} (current)</option>}
            {runs
              .filter((entry) => entry.run !== current)
              .map((entry) => (
                <option key={entry.run} value={entry.run}>
                  {entry.run}
                </option>
              ))}
            {!run && <option value="">no run on the rover</option>}
          </select>
          <a className={`button ${run ? '' : 'button-off'}`} href={`/api/recon/objects.csv${query}`} download>
            CSV
          </a>
          <a className={`button ${run ? '' : 'button-off'}`} href={`/api/recon/export.zip${query}`} download>
            ZIP WITH PHOTOS
          </a>
        </div>
      </div>
      <Panel title="MISSION OBJECTS" right={map ? `run ${map.run} · ${map.objects.length} object${map.objects.length === 1 ? '' : 's'} · frame ${map.frame}` : ''}>
        {!map && <div className="note">No object map from the rover: the object map node is not running, or nothing has been sent yet.</div>}
        {map && map.objects.length === 0 && <div className="note">No object has been confirmed in this run yet.</div>}
        {photoOff && <div className="note">The photo stream is switched off: cards are shown without photographs.</div>}
        <div className="cards">
          {(map?.objects ?? []).map((object) => {
            const url = pictures.get(photoKey(map!.run, object.id));
            return (
              <article className="card" key={object.id}>
                <div className="card-photo">{url ? <img src={url} alt={`object ${object.id}`} /> : <span>{object.photo ? 'photograph on its way' : 'no photograph yet'}</span>}</div>
                <div className="card-title">
                  <span className="card-id">#{object.id}</span> {object.cls}
                </div>
                <div className="card-line">confidence {fixed(object.conf, 2)}</div>
                <div className="card-line">
                  lat {degrees(object.lat)} · lon {degrees(object.lon)}
                </div>
                <div className="card-line note">{GEO[object.geo] ?? ''}</div>
                <div className="card-line">
                  seen {object.n} time{object.n === 1 ? '' : 's'} · {map!.frame} x {fixed(object.x, 2)} y {fixed(object.y, 2)} m{object.sigma !== null ? ` ± ${fixed(object.sigma, 2)}` : ''}
                </div>
              </article>
            );
          })}
        </div>
      </Panel>
    </div>
  );
}
