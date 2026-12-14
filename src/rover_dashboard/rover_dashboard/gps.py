"""Where the rover is on the globe, for the map of the dashboard: the newest GNSS fix and the track.

Read from sensor_msgs/NavSatFix as the receiver's driver publishes it. Nothing is added: a message without a
position (status -1, or a latitude that is not a number) is a missing fix, the track holds only fixes with a
position, and an accuracy is given only when the driver sends a covariance. Coordinates are WGS 84 in
decimal degrees, the form the rulebook uses (IRC 2027, 1.8). The altitude is passed on as the driver sends it
(NavSatFix defines it as height above the WGS 84 ellipsoid; some drivers put the height above sea level
there). The map is drawn by the browser from these numbers: no map picture is fetched from anywhere.

Targets are places typed in by the team (`map.targets`: "name, latitude, longitude"), such as the delivery
points the organisers give; the map shows the distance and the bearing from the rover to each.

No ROS imports: the ROS side hands over the message's fields. Times are seconds of a steady clock.
"""
import collections
import math
import threading

EARTH_M = 6371008.8                 # mean radius of the earth: good to 0.5 % over the few km of a field
STATUS_TEXT = {-1: 'NO FIX', 0: 'FIX', 1: 'SBAS FIX', 2: 'GBAS FIX'}
COVARIANCE_TEXT = {0: 'unknown', 1: 'approximated', 2: 'diagonal known', 3: 'known'}
COURSE_FROM_M = 2.0                 # course over ground: from the last fix at least this far back ...
COURSE_WITHIN_S = 10.0              # ... and no older than this
FRESH_S = 2.0                       # a fix older than this is not taken for a site


def finite(*values):
    return all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in values)


def local_metres(lat0, lon0, lat, lon):
    """(east, north) in metres of a point from an origin, on the plane that touches the earth there."""
    north = math.radians(lat - lat0) * EARTH_M
    east = math.radians((lon - lon0 + 540.0) % 360.0 - 180.0) * EARTH_M * math.cos(math.radians(lat0))
    return east, north


def distance_bearing(lat0, lon0, lat1, lon1):
    """Great-circle distance (m) from the first point to the second and the bearing to it (degrees clockwise
    from north, 0 .. 360)."""
    p0, p1 = math.radians(lat0), math.radians(lat1)
    dp, dl = p1 - p0, math.radians(lon1 - lon0)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p0) * math.cos(p1) * math.sin(dl / 2.0) ** 2
    distance = 2.0 * EARTH_M * math.asin(min(1.0, math.sqrt(a)))
    y = math.sin(dl) * math.cos(p1)
    x = math.cos(p0) * math.sin(p1) - math.sin(p0) * math.cos(p1) * math.cos(dl)
    return distance, math.degrees(math.atan2(y, x)) % 360.0


def parse_targets(entries):
    """[(name, latitude, longitude)] from "name, latitude, longitude" entries. ValueError says what is wrong."""
    targets = []
    for entry in entries or []:
        if not entry.strip():
            continue
        parts = [part.strip() for part in entry.rsplit(',', 2)]
        try:
            name, lat, lon = parts[0], float(parts[1]), float(parts[2])
        except (IndexError, ValueError):
            raise ValueError('map.targets: "%s" is not "name, latitude, longitude"' % entry[:80])
        if not (name and finite(lat, lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            raise ValueError('map.targets: "%s" has no name or is not on the globe' % entry[:80])
        targets.append((name[:40], lat, lon))
    return targets


def accuracy(covariance, covariance_type):
    """(horizontal, vertical) standard deviation in metres from a NavSatFix covariance (east, north, up, m^2),
    None where the driver gives none."""
    if covariance_type <= 0 or len(covariance) < 9 or not finite(covariance[0], covariance[4], covariance[8]):
        return None, None
    east, north, up = covariance[0], covariance[4], covariance[8]
    horizontal = math.sqrt((east + north) / 2.0) if east >= 0.0 and north >= 0.0 else None
    vertical = math.sqrt(up) if up >= 0.0 else None
    return horizontal, vertical


class Track:
    """The newest fix and the way the rover went. add() may be called from another thread than document()."""

    def __init__(self, spacing_m=1.0, limit=600):
        self.spacing_m, self.limit = spacing_m, max(limit, 10)
        self.lock = threading.Lock()
        self.fix = None                     # dict of the newest message
        self.origin = None                  # (lat, lon) of the first fix: the track is kept around it
        self.points = []                    # (lat, lon), at least spacing_m apart
        self.recent = collections.deque()   # (arrival, lat, lon) of the last COURSE_WITHIN_S
        self.count = 0

    def add(self, lat, lon, alt, status, service, covariance, covariance_type, stamp, now):
        """One NavSatFix: its position, status.status, status.service, position_covariance,
        position_covariance_type, the time stamp of its header (s) and the time it arrived."""
        with self.lock:
            self.count += 1
            located = status >= 0 and finite(lat, lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0
            horizontal, vertical = accuracy(covariance, covariance_type)
            self.fix = {'located': located, 'lat': lat if located else None, 'lon': lon if located else None,
                        'alt': alt if located and finite(alt) else None, 'status': int(status),
                        'status_text': STATUS_TEXT.get(int(status), 'STATUS %d' % status), 'service': int(service),
                        'accuracy_m': horizontal, 'vertical_m': vertical,
                        'covariance': COVARIANCE_TEXT.get(int(covariance_type), 'unknown'),
                        'stamp': stamp, 'arrived': now}
            if not located:
                return
            if self.origin is None:
                self.origin = (lat, lon)
            if not self.points or distance_bearing(*self.points[-1], lat, lon)[0] >= self.spacing_m:
                self.points.append((lat, lon))
                if len(self.points) > self.limit:       # the older half at half the density
                    half = len(self.points) // 2
                    self.points = self.points[:half:2] + self.points[half:]
            self.recent.append((now, lat, lon))
            while self.recent and now - self.recent[0][0] > COURSE_WITHIN_S:
                self.recent.popleft()

    def course(self):
        """(course over ground in degrees, speed in m/s) from the recent fixes, (None, None) while the rover has
        not moved COURSE_FROM_M."""
        if len(self.recent) < 2:
            return None, None
        t1, lat1, lon1 = self.recent[-1]
        for t0, lat0, lon0 in reversed(self.recent):
            distance, bearing = distance_bearing(lat0, lon0, lat1, lon1)
            if distance >= COURSE_FROM_M and t1 > t0:
                return bearing, distance / (t1 - t0)
        return None, None

    def current(self, now, fresh_s=FRESH_S):
        """(the newest fix if it has a position and is fresh, else None; why not)."""
        with self.lock:
            fix = self.fix
        if fix is None:
            return None, 'no GNSS message has arrived'
        if not fix['located']:
            return None, 'the GNSS has no fix (%s)' % fix['status_text']
        if now - fix['arrived'] > fresh_s:
            return None, 'the last GNSS fix is %.0f s old' % (now - fix['arrived'])
        return dict(fix, age_s=now - fix['arrived']), ''

    def document(self, now, targets=(), topic=''):
        """What the map needs: the fix, the track in decimetres east and north of the origin, the course and
        the targets with distance and bearing."""
        with self.lock:
            fix = dict(self.fix) if self.fix else None
            origin, points = self.origin, list(self.points)
            course, speed = self.course()
        if fix is not None:
            fix['age_s'] = round(now - fix.pop('arrived'), 2)
            for key, digits in (('lat', 8), ('lon', 8), ('alt', 2), ('accuracy_m', 2), ('vertical_m', 2),
                                ('stamp', 3)):
                fix[key] = None if fix[key] is None else round(fix[key], digits)
        track = []
        if origin is not None:
            for lat, lon in points:
                east, north = local_metres(origin[0], origin[1], lat, lon)
                track.append([int(round(east * 10.0)), int(round(north * 10.0))])
        here = (fix['lat'], fix['lon']) if fix and fix['located'] else None
        shown = []
        for name, lat, lon in targets:
            row = {'name': name, 'lat': lat, 'lon': lon, 'distance_m': None, 'bearing_deg': None}
            if here is not None:
                distance, bearing = distance_bearing(here[0], here[1], lat, lon)
                row.update(distance_m=round(distance, 1), bearing_deg=round(bearing, 1))
            shown.append(row)
        return {'topic': topic, 'count': self.count, 'fix': fix, 'origin': list(origin) if origin else None,
                'track': track, 'course_deg': None if course is None else round(course, 1),
                'speed_mps': None if speed is None else round(speed, 2), 'targets': shown}
