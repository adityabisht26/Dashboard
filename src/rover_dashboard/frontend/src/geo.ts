// Places on the globe for the map of the TRAVERSAL and ABEX pages. Offline: nothing is fetched, no tiles. The
// formulas are those of rover_dashboard/gps.py, so that the map and the rover's own numbers agree.

export const EARTH_M = 6371008.8; // mean radius, as gps.py

const rad = (degrees: number) => (degrees * Math.PI) / 180;

/** [east, north] in metres of a point from an origin, on the plane that touches the earth at the origin. */
export function localMetres(lat0: number, lon0: number, lat: number, lon: number): [number, number] {
  const north = rad(lat - lat0) * EARTH_M;
  const east = rad(((lon - lon0 + 540) % 360) - 180) * EARTH_M * Math.cos(rad(lat0));
  return [east, north];
}

/** Great-circle distance (m) from the first point to the second, and the bearing to it (degrees clockwise
 *  from north, 0 .. 360). */
export function distanceBearing(lat0: number, lon0: number, lat1: number, lon1: number): [number, number] {
  const p0 = rad(lat0);
  const p1 = rad(lat1);
  const dp = p1 - p0;
  const dl = rad(lon1 - lon0);
  const a = Math.sin(dp / 2) ** 2 + Math.cos(p0) * Math.cos(p1) * Math.sin(dl / 2) ** 2;
  const distance = 2 * EARTH_M * Math.asin(Math.min(1, Math.sqrt(a)));
  const y = Math.sin(dl) * Math.cos(p1);
  const x = Math.cos(p0) * Math.sin(p1) - Math.sin(p0) * Math.cos(p1) * Math.cos(dl);
  const bearing = ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
  return [distance, bearing];
}

/** The largest 1, 2 or 5 times a power of ten that is not more than `metres`: a length for a scale bar. */
export function niceStep(metres: number): number {
  if (!(metres > 0) || !Number.isFinite(metres)) return 1;
  const power = 10 ** Math.floor(Math.log10(metres));
  const first = metres / power;
  return (first >= 5 ? 5 : first >= 2 ? 2 : 1) * power;
}

const POINTS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];

/** The nearest of the eight compass points to a bearing. */
export function compassPoint(degrees: number): string {
  return POINTS[Math.round((((degrees % 360) + 360) % 360) / 45) % 8];
}

/** 28.6139012° N, 77.2090034° E: WGS 84 decimal degrees as the rulebook asks for them. */
export function latLonText(lat: number | null | undefined, lon: number | null | undefined, digits = 7): string {
  if (lat === null || lat === undefined || lon === null || lon === undefined) return '—';
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) return '—';
  return `${Math.abs(lat).toFixed(digits)}° ${lat >= 0 ? 'N' : 'S'}, ${Math.abs(lon).toFixed(digits)}° ${lon >= 0 ? 'E' : 'W'}`;
}

/** A distance as it is read on a map: 8.4 m, 126 m, 1.24 km. */
export function distanceText(metres: number | null | undefined): string {
  if (metres === null || metres === undefined || !Number.isFinite(metres)) return '—';
  if (metres < 10) return metres.toFixed(1) + ' m';
  if (metres < 1000) return Math.round(metres) + ' m';
  return (metres / 1000).toFixed(2) + ' km';
}
