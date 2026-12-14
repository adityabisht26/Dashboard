import { C } from '../colours';
import { age, fixed } from '../format';
import { compassPoint, distanceText, latLonText, localMetres, niceStep } from '../geo';
import type { Gps, MissionObject } from '../link/types';
import { useStored } from '../link/store';
import { Canvas, Choice } from './basics';

// The map from the rover's GNSS: north up, metres on the plane that touches the earth where the first fix was.
// Offline: no tiles and nothing fetched; what is drawn is what the rover reports. Its track, its accuracy
// ring, its course over the ground, the targets of the parameter map.targets, the ABEx sites and the RADO
// objects that have a place on the globe.

const SPANS = ['FIT', 20, 50, 100, 250, 500] as const;
type Span = (typeof SPANS)[number];
const FRESH_S = 2; // a fix older than this is shown as old (gps.py FRESH_S)
const MIN_FIT_M = 20;

type Point = [number, number];

/** The line above the map: what the receiver says now, or why there is no position. */
function fixLine(gps: Gps | undefined): { text: string; tone: string } {
  if (!gps) return { text: 'GNSS · no data from the rover', tone: 'note' };
  const fix = gps.fix;
  if (!gps.count || !fix) return { text: `NO GNSS · no messages on ${gps.topic || 'the GNSS topic'}`, tone: 'tone-bad' };
  if (!fix.located) return { text: `${fix.status_text} · the receiver has no position · ${age(fix.age_s)} ago`, tone: 'tone-warn' };
  const where = `${latLonText(fix.lat, fix.lon)} · ±${fixed(fix.accuracy_m, 1)} m · alt ${fixed(fix.alt, 1)} m`;
  if (fix.age_s > FRESH_S) return { text: `LAST FIX ${age(fix.age_s)} OLD · ${where}`, tone: 'tone-warn' };
  return { text: `${fix.status_text} · ${where}`, tone: '' };
}

/** A label right of a marker, or left of it when it would run off the map. */
function label(g: CanvasRenderingContext2D, text: string, x: number, y: number, colour: string, room = Infinity) {
  g.font = '11px "DejaVu Sans Mono", monospace';
  const width = g.measureText(text).width;
  if (x + width + 2 > room) x = Math.max(2, x - width - 20);
  g.fillStyle = 'rgba(4, 13, 17, 0.78)';
  g.fillRect(x - 2, y - 10, width + 4, 13);
  g.fillStyle = colour;
  g.fillText(text, x, y);
}

export function GpsMap({ gps, objects, site, compact = false }: { gps?: Gps; objects?: MissionObject[]; site?: number; compact?: boolean }) {
  const [chosen, setSpan] = useStored<Span>('dashboard.map.span', 'FIT');
  const span: Span = compact ? 'FIT' : chosen; // the small map shows everything; M makes it large, with the choice
  const line = fixLine(gps);

  const draw = (g: CanvasRenderingContext2D, width: number, height: number) => {
    g.fillStyle = 'rgba(4, 13, 17, 0.9)';
    g.fillRect(0, 0, width, height);
    if (!gps?.origin) {
      g.fillStyle = C.dim;
      g.font = '12px "DejaVu Sans Mono", monospace';
      g.textAlign = 'center';
      g.fillText(gps?.count ? 'no position yet' : 'no GNSS data: nothing to draw', width / 2, height / 2);
      g.textAlign = 'left';
      return;
    }
    const [lat0, lon0] = gps.origin;
    const fix = gps.fix;
    const here: Point | null = fix?.located && fix.lat !== null && fix.lon !== null ? localMetres(lat0, lon0, fix.lat, fix.lon) : null;
    const track: Point[] = gps.track.map(([east, north]) => [east / 10, north / 10]);
    const targets = gps.targets.map((target) => ({ ...target, at: localMetres(lat0, lon0, target.lat, target.lon) }));
    const sites = gps.sites.map(([number, name, lat, lon]) => ({ number, name, at: localMetres(lat0, lon0, lat, lon) }));
    const things = (objects ?? [])
      .filter((thing) => thing.lat !== null && thing.lon !== null)
      .map((thing) => ({ thing, at: localMetres(lat0, lon0, thing.lat!, thing.lon!) }));

    // the view: everything in it, or the rover in the middle with a chosen width
    const short = Math.min(width, height);
    let centre: Point;
    let scale: number; // pixels per metre
    if (span === 'FIT') {
      const all: Point[] = [...track, ...(here ? [here] : []), ...targets.map((t) => t.at), ...sites.map((s) => s.at), ...things.map((t) => t.at)];
      const es = all.map((p) => p[0]);
      const ns = all.map((p) => p[1]);
      const [e0, e1, n0, n1] = all.length ? [Math.min(...es), Math.max(...es), Math.min(...ns), Math.max(...ns)] : [0, 0, 0, 0];
      centre = [(e0 + e1) / 2, (n0 + n1) / 2];
      const margin = 36;
      scale = Math.min((width - 2 * margin) / Math.max(e1 - e0, 1e-6), (height - 2 * margin) / Math.max(n1 - n0, 1e-6), short / MIN_FIT_M);
    } else {
      centre = here ?? track[track.length - 1] ?? [0, 0];
      scale = short / span;
    }
    const at = ([east, north]: Point): Point => [width / 2 + (east - centre[0]) * scale, height / 2 - (north - centre[1]) * scale];

    // grid every `step` metres
    const across = width / scale;
    const step = niceStep(across / 5);
    g.strokeStyle = 'rgba(36, 88, 94, 0.45)';
    g.lineWidth = 1;
    g.beginPath();
    const eFrom = Math.floor((centre[0] - width / 2 / scale) / step) * step;
    const nFrom = Math.floor((centre[1] - height / 2 / scale) / step) * step;
    for (let e = eFrom; e <= centre[0] + width / 2 / scale; e += step) {
      const [x] = at([e, 0]);
      g.moveTo(Math.round(x) + 0.5, 0);
      g.lineTo(Math.round(x) + 0.5, height);
    }
    for (let n = nFrom; n <= centre[1] + height / 2 / scale; n += step) {
      const [, y] = at([0, n]);
      g.moveTo(0, Math.round(y) + 0.5);
      g.lineTo(width, Math.round(y) + 0.5);
    }
    g.stroke();

    // the track
    if (track.length > 1) {
      g.strokeStyle = C.accent;
      g.globalAlpha = 0.75;
      g.lineWidth = 2;
      g.beginPath();
      track.forEach((point, i) => {
        const [x, y] = at(point);
        if (i) g.lineTo(x, y);
        else g.moveTo(x, y);
      });
      g.stroke();
      g.globalAlpha = 1;
    }

    // targets, with the way to them
    for (const target of targets) {
      const [x, y] = at(target.at);
      if (here) {
        const [hx, hy] = at(here);
        g.setLineDash([5, 5]);
        g.strokeStyle = 'rgba(255, 186, 80, 0.6)';
        g.lineWidth = 1;
        g.beginPath();
        g.moveTo(hx, hy);
        g.lineTo(x, y);
        g.stroke();
        g.setLineDash([]);
      }
      g.fillStyle = C.warn;
      g.beginPath();
      g.moveTo(x, y - 7);
      g.lineTo(x + 7, y);
      g.lineTo(x, y + 7);
      g.lineTo(x - 7, y);
      g.closePath();
      g.fill();
      const way = target.distance_m === null ? '' : ` ${distanceText(target.distance_m)} ${fixed(target.bearing_deg, 0)}° ${compassPoint(target.bearing_deg ?? 0)}`;
      label(g, `${target.name}${way}`, x + 10, y + 4, C.warn, width);
    }

    // ABEx sites
    for (const place of sites) {
      const [x, y] = at(place.at);
      const chosen = place.number === site;
      g.fillStyle = chosen ? C.bright : C.accent;
      g.fillRect(x - 5, y - 5, 10, 10);
      if (chosen) {
        g.strokeStyle = C.bright;
        g.strokeRect(x - 9, y - 9, 18, 18);
      }
      label(g, `S${place.number} ${place.name}`, x + 10, y + 4, chosen ? C.bright : C.accent, width);
    }

    // RADO objects with a place on the globe
    for (const { thing, at: place } of things) {
      const [x, y] = at(place);
      g.fillStyle = C.object;
      g.beginPath();
      g.moveTo(x, y - 6);
      g.lineTo(x + 5, y + 4);
      g.lineTo(x - 5, y + 4);
      g.closePath();
      g.fill();
      if (!compact) label(g, `#${thing.id} ${thing.cls}`, x + 8, y + 4, C.object, width);
    }

    // the rover: accuracy ring, then itself along its course
    if (here) {
      const [x, y] = at(here);
      if (fix?.accuracy_m) {
        g.fillStyle = 'rgba(47, 214, 194, 0.12)';
        g.strokeStyle = 'rgba(47, 214, 194, 0.55)';
        g.beginPath();
        g.arc(x, y, Math.max(2, fix.accuracy_m * scale), 0, 2 * Math.PI);
        g.fill();
        g.stroke();
      }
      g.fillStyle = (fix?.age_s ?? 0) > FRESH_S ? C.warn : C.bright;
      g.strokeStyle = C.back;
      g.lineWidth = 1.5;
      if (gps.course_deg !== null) {
        const angle = (gps.course_deg * Math.PI) / 180;
        const point = (forward: number, side: number): Point => [
          x + forward * Math.sin(angle) + side * Math.cos(angle),
          y - forward * Math.cos(angle) + side * Math.sin(angle),
        ];
        g.beginPath();
        g.moveTo(...point(11, 0));
        g.lineTo(...point(-7, 7));
        g.lineTo(...point(-3, 0));
        g.lineTo(...point(-7, -7));
        g.closePath();
        g.fill();
        g.stroke();
      } else {
        g.beginPath();
        g.arc(x, y, 6, 0, 2 * Math.PI);
        g.fill();
        g.stroke();
      }
    }

    // north and the scale
    g.fillStyle = C.bright;
    g.strokeStyle = C.bright;
    g.lineWidth = 2;
    g.beginPath();
    g.moveTo(width - 18, 34);
    g.lineTo(width - 18, 14);
    g.stroke();
    g.beginPath();
    g.moveTo(width - 18, 9);
    g.lineTo(width - 23, 17);
    g.lineTo(width - 13, 17);
    g.closePath();
    g.fill();
    g.font = 'bold 11px "DejaVu Sans Mono", monospace';
    g.fillText('N', width - 22, 47);
    const bar = niceStep(across / 4);
    const pixels = bar * scale;
    g.lineWidth = 2;
    g.beginPath();
    g.moveTo(10, height - 12);
    g.lineTo(10 + pixels, height - 12);
    g.moveTo(10, height - 17);
    g.lineTo(10, height - 7);
    g.moveTo(10 + pixels, height - 17);
    g.lineTo(10 + pixels, height - 7);
    g.stroke();
    label(g, distanceText(bar), 14, height - 18, C.bright);
    if (gps.course_deg !== null && !compact) {
      label(g, `COURSE ${fixed(gps.course_deg, 0)}° ${compassPoint(gps.course_deg)} · ${fixed(gps.speed_mps, 2)} m/s`, 10, 16, C.text);
    }
  };

  return (
    <div className={`gps-map ${compact ? 'gps-map-compact' : ''}`}>
      <div className="gps-map-head">
        <span className={`gps-map-fix ${line.tone}`} title="WGS 84, as the receiver reports it; accuracy is 1 sigma from its covariance">
          {line.text}
        </span>
        {!compact && (
          <span className="gps-map-span" title="FIT: everything on the map; a number: metres across, the rover in the middle">
            <Choice options={[...SPANS]} value={span} onChange={setSpan} /> m
          </span>
        )}
      </div>
      <Canvas draw={draw} />
    </div>
  );
}
