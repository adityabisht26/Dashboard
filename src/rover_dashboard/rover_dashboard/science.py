"""The science kit of the Astrobiology Expedition (ABEx, IRC 2027 rulebook section 3.2), as the dashboard shows
and records it.

What the rulebook asks for, and where it is here:

    sub-surface temperature, humidity, pH and atmospheric pressure,    channels, read from the kit's topics
    measured on board; any further test of the team's choice
    a sample of at least 10 g from 10 cm or deeper                     channels, if the kit measures them
    per site: a panorama of at least 1:3 (height:width) with GPS       panorama: taken while the rover turns,
    coordinates, elevation and accuracy, cardinal directions, scale    stitched on the rover
    a close-up, well-focused, high-resolution picture of the site      photo: the drive camera at full size
    the mission report, within 30 minutes of the end                   the expedition folder, as one ZIP

Channels. The kit's measurements arrive on ROS topics, one channel per topic. Which channels there are and
their topics are parameters (`science.channels`), because the kit's own topics are not known yet. A channel
shows only what arrived on its topic: without messages it reads "no data", and nothing is made up.

Records. One folder per expedition on the rover, `science.folder`/abex_<date>_<time>, made at the first site:

    sites.csv                       a row per site: number, name, time (UTC), latitude and longitude (WGS 84,
                                    decimal degrees), altitude, accuracy, fix, photos, panoramas, note
    readings.csv                    a row per LOG READINGS: site, time, every channel's newest value and age
    abex.json                       all of it in one file, for the report
    site_NN/photo_NN.jpg, .json     a picture of the drive camera as it came, with where and when
    site_NN/panorama_NN/frame_NNN.jpg   the pictures of a panorama as they were taken
    site_NN/panorama_NN.jpg, .json  the panorama stitched on the rover, with its caption band

No ROS imports. What touches the disk runs in worker threads; nothing here is called in a ROS callback but
on_value() and take(), which only store and queue.
"""
import collections
import concurrent.futures
import csv
import io
import json
import math
import os
import re
import tempfile
import threading
import time
import zipfile

import cv2

from rover_dashboard import encoders, panorama

TYPES = ('temperature', 'humidity', 'pressure', 'illuminance', 'range', 'float32', 'float64')
ACTIONS = ('site', 'locate', 'reading', 'photo', 'panorama', 'cancel', 'note', 'expedition')
KEY = re.compile(r'[a-z][a-z0-9_]{0,31}$')
PICTURE_NAME = re.compile(r'site_\d{2}/(photo|panorama)_\d{2}\.jpg$')     # what a browser may fetch
FRAME_FRESH_S = 1.0             # a camera picture older than this is not taken
PANORAMA_MAX_S = 180.0          # a panorama that is not stopped ends by itself after this long
Channel = collections.namedtuple('Channel', 'key label topic type unit required')

DEFAULT_CHANNELS = [            # the rulebook's four on-board analyses and the sample; topics are placeholders
    'soil_temperature | Sub-surface temperature | /science/soil/temperature | temperature | °C | required',
    'soil_humidity | Soil humidity | /science/soil/humidity | humidity | % | required',
    'soil_ph | Soil pH | /science/soil/ph | float32 | pH | required',
    'air_pressure | Atmospheric pressure | /science/air/pressure | pressure | hPa | required',
    'air_temperature | Air temperature | /science/air/temperature | temperature | °C',
    'air_humidity | Air humidity | /science/air/humidity | humidity | %',
    'sample_depth | Sampling depth | /science/sample/depth | range | cm',
    'sample_mass | Sample mass | /science/sample/mass | float32 | g',
]


def parse_channels(entries):
    """[Channel] from "key | label | topic | type | unit [| required]" entries. ValueError says what is wrong."""
    channels, keys = [], set()
    for entry in entries or []:
        if not entry.strip():
            continue
        parts = [part.strip() for part in entry.split('|')]
        if len(parts) not in (5, 6):
            raise ValueError('science.channels: "%s" is not "key | label | topic | type | unit [| required]"'
                             % entry[:80])
        key, label, topic, kind, unit = parts[:5]
        flag = parts[5].lower() if len(parts) == 6 else ''
        if not KEY.match(key):
            raise ValueError('science.channels: key "%s" is not lower case letters, digits and _' % key[:40])
        if key in keys:
            raise ValueError('science.channels: key "%s" is there twice' % key)
        if kind not in TYPES:
            raise ValueError('science.channels: type "%s" of %s is not one of %s' % (kind[:20], key, ', '.join(TYPES)))
        if not topic.startswith('/'):
            raise ValueError('science.channels: topic "%s" of %s does not start with /' % (topic[:60], key))
        if flag not in ('', 'required', 'optional'):
            raise ValueError('science.channels: "%s" of %s is neither required nor optional' % (flag[:20], key))
        keys.add(key)
        channels.append(Channel(key, label[:40] or key, topic, kind, unit[:12], flag == 'required'))
    return channels


def shown(kind, unit, value):
    """The number a message carries, in the unit its channel shows: RelativeHumidity is a fraction, FluidPressure
    is in Pa and Range in m."""
    if kind == 'humidity':
        return value * 100.0
    if kind == 'pressure':
        return value / {'hpa': 100.0, 'mbar': 100.0, 'kpa': 1000.0}.get(unit.lower(), 1.0)
    if kind == 'range':
        return value * {'cm': 100.0, 'mm': 1000.0}.get(unit.lower(), 1.0)
    return value


def utc(wall):
    return time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(wall))


def where(fix, reason):
    """The site's position fields from a GNSS fix (dict of gps.Track.current) or the reason there is none."""
    if fix is None:
        return {'lat': None, 'lon': None, 'alt': None, 'accuracy_m': None, 'fix': 'none', 'fix_note': reason}
    return {'lat': round(fix['lat'], 8), 'lon': round(fix['lon'], 8),
            'alt': None if fix['alt'] is None else round(fix['alt'], 2),
            'accuracy_m': None if fix['accuracy_m'] is None else round(fix['accuracy_m'], 2),
            'fix': fix['status_text'], 'fix_note': 'covariance %s' % fix['covariance']}


def place_text(site):
    """Where a site is, in one line of ASCII."""
    if site['lat'] is None:
        return 'position: none (%s)' % site['fix_note']
    text = '%.7f %s, %.7f %s (WGS 84)' % (abs(site['lat']), 'N' if site['lat'] >= 0 else 'S',
                                          abs(site['lon']), 'E' if site['lon'] >= 0 else 'W')
    text += ' - altitude %s' % ('%.1f m (as the GNSS reports it)' % site['alt'] if site['alt'] is not None
                                else 'not reported')
    text += ' - accuracy %s' % ('+/- %.1f m (1 sigma)' % site['accuracy_m'] if site['accuracy_m'] is not None
                                else 'not reported by the GNSS')
    return text + ' - %s' % site['fix']


class Science:
    """Readings and records. Thread-safe; `clock` is steady, `wall` the time of day (UTC files)."""

    def __init__(self, channels, folder, interval_s=1.0, most_frames=36, stitch_width=1280,
                 clock=time.monotonic, wall=time.time):
        self.channels = list(channels)
        self.root = os.path.abspath(os.path.expanduser(folder)) if folder else ''
        self.interval_s, self.most_frames, self.stitch_width = interval_s, most_frames, stitch_width
        self.clock, self.wall = clock, wall
        self.lock = threading.RLock()
        self.values = {c.key: None for c in self.channels}      # key: (value, arrival, stamp) or None
        self.counts = {c.key: 0 for c in self.channels}
        self.expedition = ''
        self.sites, self.readings = [], []
        self.taking = None                                      # the panorama being taken
        self.disk = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix='abex_disk')
        self.stitcher = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix='abex_stitch')
        self.problem = ''

    # ---- readings ----------------------------------------------------------------------------------------

    def on_value(self, key, value, stamp):
        """A message of a channel's topic arrived, carrying `value` in the message's own unit."""
        channel = next((c for c in self.channels if c.key == key), None)
        if channel is None:
            return
        number = float(value)
        with self.lock:
            self.values[key] = (shown(channel.type, channel.unit, number) if math.isfinite(number) else None,
                                self.clock(), stamp)
            self.counts[key] += 1

    def channel_rows(self, now):
        rows = []
        for c in self.channels:
            latest = self.values[c.key]
            row = {'key': c.key, 'label': c.label, 'unit': c.unit, 'required': c.required, 'topic': c.topic,
                   'type': c.type, 'count': self.counts[c.key], 'value': None, 'age_s': None, 'invalid': False}
            if latest is not None:
                value, arrived, _ = latest
                row.update(value=None if value is None else round(value, 4), age_s=round(now - arrived, 2),
                           invalid=value is None)
            rows.append(row)
        return rows

    # ---- records -----------------------------------------------------------------------------------------

    def folder(self):
        """The expedition's folder, made at the first record."""
        if not self.root:
            raise OSError('no folder for the records: science.folder is empty')
        if not self.expedition:
            self.expedition = time.strftime('abex_%Y%m%d_%H%M%S', time.gmtime(self.wall()))
        path = os.path.join(self.root, self.expedition)
        os.makedirs(path, exist_ok=True)
        return path

    def site(self, number):
        found = next((s for s in self.sites if s['number'] == number), None)
        if found is None:
            raise LookupError('there is no site %d' % number)
        return found

    def site_folder(self, site):
        path = os.path.join(self.folder(), 'site_%02d' % site['number'])
        os.makedirs(path, exist_ok=True)
        return path

    def write_lists(self):
        """sites.csv, readings.csv and abex.json, written anew (they are small). Call with the lock held."""
        folder = self.folder()
        out = io.StringIO()
        table = csv.writer(out)
        table.writerow(['site', 'name', 'time_utc', 'latitude', 'longitude', 'altitude_m', 'accuracy_m', 'fix',
                        'photos', 'panoramas', 'readings', 'note'])
        for s in self.sites:
            table.writerow([s['number'], s['name'], s['time'], s['lat'], s['lon'], s['alt'], s['accuracy_m'],
                            s['fix'], ' '.join(s['photos']), ' '.join(p['file'] for p in s['panoramas'] if p['file']),
                            s['readings'], s['note']])
        self.replace(os.path.join(folder, 'sites.csv'), out.getvalue().encode())
        out = io.StringIO()
        table = csv.writer(out)
        table.writerow(['site', 'time_utc'] + ['%s_%s' % (c.key, c.unit) if c.unit else c.key for c in self.channels]
                       + ['%s_age_s' % c.key for c in self.channels])
        for row in self.readings:
            table.writerow([row['site'], row['time']] + [row['values'].get(c.key) for c in self.channels]
                           + [row['ages'].get(c.key) for c in self.channels])
        self.replace(os.path.join(folder, 'readings.csv'), out.getvalue().encode())
        document = {'expedition': self.expedition, 'written': utc(self.wall()),
                    'rulebook': 'IRC 2027, 3.2 Astrobiology Expedition (ABEx)',
                    'channels': [dict(c._asdict()) for c in self.channels], 'sites': self.sites,
                    'readings': self.readings}
        self.replace(os.path.join(folder, 'abex.json'), json.dumps(document, indent=1, ensure_ascii=False).encode())

    @staticmethod
    def replace(path, data):
        """Write a file so that a reader never sees half of it."""
        temporary = path + '.part'
        with open(temporary, 'wb') as out:
            out.write(data)
        os.replace(temporary, path)

    def new_site(self, name, fix, reason):
        with self.lock:
            number = max([s['number'] for s in self.sites] + [0]) + 1
            wall = self.wall()
            site = {'number': number, 'name': (name or 'site %d' % number)[:60], 'time': utc(wall),
                    'epoch': round(wall, 3), 'note': '', 'photos': [], 'panoramas': [], 'readings': 0}
            site.update(where(fix, reason))
            self.sites.append(site)
            self.write_lists()
            return number

    def locate(self, number, fix, reason):
        with self.lock:
            site = self.site(number)
            if fix is None:
                raise LookupError(reason)
            site.update(where(fix, reason))
            self.write_lists()

    def note(self, number, text):
        with self.lock:
            self.site(number)['note'] = text[:1000]
            self.write_lists()

    def log_readings(self, number):
        """One row of every channel's newest value for the site. Channels without data are left empty."""
        with self.lock:
            site = self.site(number)
            now, wall = self.clock(), self.wall()
            values, ages = {}, {}
            for c in self.channels:
                latest = self.values[c.key]
                if latest is not None and latest[0] is not None:
                    values[c.key] = round(latest[0], 4)
                    ages[c.key] = round(now - latest[1], 2)
            self.readings.append({'site': number, 'time': utc(wall), 'epoch': round(wall, 3), 'values': values,
                                  'ages': ages})
            site['readings'] += 1
            self.write_lists()
            return len(values)

    def photo(self, number, data, fix, reason):
        """Keep a camera picture (JPEG bytes as the camera made it) for the site."""
        with self.lock:
            site = self.site(number)
            folder = self.site_folder(site)
            name = 'site_%02d/photo_%02d.jpg' % (number, len(site['photos']) + 1)
            size = encoders.jpeg_size(data)
            self.replace(os.path.join(self.folder(), name), bytes(data))
            about = {'site': number, 'site_name': site['name'], 'time': utc(self.wall()),
                     'size': list(size) if size else None, 'camera': 'drive camera, as the camera made the picture'}
            about.update(where(fix, reason))
            self.replace(os.path.join(folder, os.path.basename(name)[:-4] + '.json'),
                         json.dumps(about, indent=1).encode())
            site['photos'].append(name)
            self.write_lists()
            return name, size

    # ---- panoramas -----------------------------------------------------------------------------------------

    def start_panorama(self, number, heading, fix, reason):
        with self.lock:
            if self.taking is not None:
                raise LookupError('a panorama of site %d is being taken' % self.taking['site'])
            site = self.site(number)
            index = len(site['panoramas']) + 1
            frames = os.path.join(self.site_folder(site), 'panorama_%02d' % index)
            os.makedirs(frames, exist_ok=True)
            record = {'number': index, 'state': 'taking', 'frames': 0, 'file': '', 'size': None, 'ratio': None,
                      'message': '', 'heading_deg': heading, 'started': utc(self.wall())}
            record.update(where(fix, reason))
            site['panoramas'].append(record)
            self.taking = {'site': number, 'record': record, 'folder': frames, 'started': self.clock(),
                           'last': -1e9, 'sequence': None, 'paths': []}
            self.write_lists()
            return index

    def take(self, sequence, data, arrived):
        """Offer the newest camera picture (called a few times a second while a panorama is taken). Returns what
        happened: '', 'taken', or why the panorama ended by itself."""
        with self.lock:
            taking = self.taking
            if taking is None:
                return ''
            now = self.clock()
            if now - taking['started'] > PANORAMA_MAX_S:
                self.finish('stopped after %.0f s' % PANORAMA_MAX_S)
                return 'stopped after %.0f s' % PANORAMA_MAX_S
            if data is None or sequence == taking['sequence'] or now - arrived > FRAME_FRESH_S:
                return ''
            if now - taking['last'] < self.interval_s:
                return ''
            taking['sequence'], taking['last'] = sequence, now
            path = os.path.join(taking['folder'], 'frame_%03d.jpg' % (len(taking['paths']) + 1))
            taking['paths'].append(path)
            taking['record']['frames'] = len(taking['paths'])
            self.disk.submit(self.keep, path, bytes(data))
            if len(taking['paths']) >= self.most_frames:
                self.finish('%d pictures taken, the most there may be' % self.most_frames)
                return 'full'
            return 'taken'

    def keep(self, path, data):
        try:
            self.replace(path, data)
        except OSError as exc:
            self.problem = 'a panorama picture was not written: %s' % exc

    def stop_panorama(self):
        """Stop taking pictures and stitch them (in the background)."""
        with self.lock:
            if self.taking is None:
                raise LookupError('no panorama is being taken')
            self.finish('')

    def finish(self, why):
        """Call with the lock held."""
        taking, self.taking = self.taking, None
        record = taking['record']
        site = self.site(taking['site'])
        record.update(state='stitching', message=why)
        self.write_lists()
        self.stitcher.submit(self.make_panorama, site, record, list(taking['paths']))

    def cancel_panorama(self):
        with self.lock:
            if self.taking is None:
                raise LookupError('no panorama is being taken')
            taking, self.taking = self.taking, None
            taking['record'].update(state='cancelled', message='cancelled; its pictures are kept')
            self.write_lists()

    def make_panorama(self, site, record, paths):
        """Stitcher thread: the panorama of the pictures taken, with its caption."""
        try:
            self.disk.submit(lambda: None).result(30.0)         # every picture is on the disk
            pictures = [picture for picture in (cv2.imread(path) for path in paths) if picture is not None]
            started = time.monotonic()
            result, message = panorama.stitch(pictures, self.stitch_width)
            took = time.monotonic() - started
            if result is None:
                with self.lock:
                    record.update(state='failed', message=message + '; the %d pictures are kept' % len(paths))
                    self.write_lists()
                return
            height, width = result.shape[:2]
            ratio = panorama.ratio_text(height, width)
            heading = record['heading_deg']
            lines = [panorama.ascii_only('ABEx site %d "%s" - panorama %d - %s'
                                         % (site['number'], site['name'], record['number'], record['started'])),
                     panorama.ascii_only(place_text(record)),
                     panorama.ascii_only('height:width %s - %d pictures stitched on the rover - first picture '
                                         'faces %s' % (ratio, len(pictures), '%.0f deg from north (operator)'
                                                       % heading if heading is not None else 'not recorded'))]
            finished = panorama.caption(result, lines)
            name = 'site_%02d/panorama_%02d.jpg' % (site['number'], record['number'])
            ok, encoded = cv2.imencode('.jpg', finished, [cv2.IMWRITE_JPEG_QUALITY, 90])
            if not ok:
                raise OSError('the panorama could not be encoded')
            with self.lock:
                folder = self.folder()
                self.replace(os.path.join(folder, name), encoded.tobytes())
                record.update(state='done', file=name, size=[width, height], ratio=round(width / float(height), 2),
                              message='stitched in %.0f s' % took)
                about = dict(record, site=site['number'], site_name=site['name'], caption=lines)
                self.replace(os.path.join(folder, name[:-4] + '.json'), json.dumps(about, indent=1).encode())
                self.write_lists()
        except Exception as exc:        # noqa: B902 the expedition goes on without this panorama
            with self.lock:
                record.update(state='failed', message='%s; the pictures are kept' % exc)
                try:
                    self.write_lists()
                except OSError:
                    pass

    def taking_now(self):
        return self.taking is not None

    # ---- the expedition ------------------------------------------------------------------------------------

    def new_expedition(self):
        with self.lock:
            if self.taking is not None:
                raise LookupError('a panorama is being taken')
            self.expedition, self.sites, self.readings = '', [], []

    def document(self):
        with self.lock:
            now = self.clock()
            taking = None
            if self.taking is not None:
                taking = {'site': self.taking['site'], 'number': self.taking['record']['number'],
                          'frames': len(self.taking['paths']), 'seconds': round(now - self.taking['started'], 1),
                          'interval_s': self.interval_s, 'most': self.most_frames}
            return {'channels': self.channel_rows(now), 'expedition': self.expedition,
                    'folder': os.path.join(self.root, self.expedition) if self.expedition else self.root,
                    'sites': json.loads(json.dumps(self.sites)), 'readings': len(self.readings),
                    'taking': taking, 'problem': self.problem}

    def archive(self):
        """A ZIP of the expedition folder as an open temporary file at its start, its size and its name."""
        with self.lock:
            if not self.expedition:
                raise LookupError('nothing recorded yet')
            folder = os.path.join(self.root, self.expedition)
            name = self.expedition
        out = tempfile.TemporaryFile()
        with zipfile.ZipFile(out, 'w') as bundle:
            for top, _, names in os.walk(folder):
                for entry in sorted(names):
                    if entry.endswith('.part'):
                        continue
                    path = os.path.join(top, entry)
                    inside = os.path.relpath(path, folder)
                    pressed = zipfile.ZIP_STORED if entry.lower().endswith('.jpg') else zipfile.ZIP_DEFLATED
                    bundle.write(path, '%s/%s' % (name, inside), compress_type=pressed)
        size = out.tell()
        out.seek(0)
        return out, size, name

    def open_picture(self, name):
        """A photo or panorama of the expedition, by its name in the records (site_01/panorama_01.jpg): (open
        file, size). LookupError when there is no such picture; nothing else of the folder is served."""
        if not PICTURE_NAME.match(name):
            raise LookupError('not the name of a photo or panorama of a site: %s' % name[:80])
        with self.lock:
            if not self.expedition:
                raise LookupError('nothing recorded yet')
            path, expedition = os.path.join(self.root, self.expedition, name), self.expedition
        try:
            source = open(path, 'rb')
        except OSError:
            raise LookupError('there is no %s in %s' % (name, expedition)) from None
        size = os.fstat(source.fileno()).st_size
        return source, size

    def close(self):
        self.disk.shutdown(wait=True)
        self.stitcher.shutdown(wait=False)
