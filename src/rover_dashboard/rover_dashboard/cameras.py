"""The six cameras of the CAMERA page: what each tile shows, and the recordings and photos kept on the rover.

The tiles are fixed:

    1    drive_video  the drive camera: its own JPEG pictures, as on the TRAVERSAL page
    2    d455_video   the D455's colour camera: raw pictures, made into JPEG here
    3-6  cam3 .. cam6 further USB cameras: their own JPEG pictures, published by rover_bringup's `cameras`
                      node on /cameras/cam3 .. /cameras/cam6

RECORD writes every picture of a camera that arrives into an AVI file of motion JPEG. A camera's own JPEG
pictures go in as they came: nothing is decoded or encoded again (the D455's raw pictures are encoded once,
at cameras.record_quality). AVI, because every player opens it (VLC, mpv, ffplay, Windows' own) and because it
needs no library: AviWriter below writes it. A file is closed at 1 GiB and the next one begun (_2, _3 ...):
some players read no further in this kind of AVI. An AVI has one frame rate: the rate written is the mean
rate of the recording, so where the camera slowed down the video plays a little fast.

PHOTO keeps the newest picture of a camera, at most FRESH_S old, as a JPEG file.

Each recording has a thread of its own that writes; the ROS callbacks only hand it the message. A disk slower
than the camera drops pictures (counted) instead of holding up the callbacks. A recording stops by itself
when the disk has less than cameras.min_free_gb left.

No ROS imports.
"""
import collections
import os
import re
import shutil
import struct
import threading
import time

from rover_dashboard import encoders

FRESH_S = 1.0                   # a photo is of a picture at most this old
SEGMENT_BYTES = 1 << 30         # a file of a recording is closed at this size and the next one begun
QUEUE_BYTES = 64 << 20          # pictures waiting for the disk; beyond this the oldest are dropped
CHECK_S = 2.0                   # a recording looks at the free space and writes its header this often
FILES_SHOWN = 12

# stream: (input of ros_side it is made from, kind of picture, label, start of the names of its files)
TILES = (
    ('drive_video', 'drive_image', 'jpeg', 'DRIVE CAMERA', 'drive'),
    ('d455_video', 'colour_image', 'raw', 'D455 COLOUR', 'd455'),
    ('cam3', 'cam3_image', 'jpeg', 'CAMERA 3', 'cam3'),
    ('cam4', 'cam4_image', 'jpeg', 'CAMERA 4', 'cam4'),
    ('cam5', 'cam5_image', 'jpeg', 'CAMERA 5', 'cam5'),
    ('cam6', 'cam6_image', 'jpeg', 'CAMERA 6', 'cam6'),
)
STREAMS = tuple(tile[0] for tile in TILES)
SOURCE = {tile[0]: tile[1] for tile in TILES}
KIND = {tile[0]: tile[2] for tile in TILES}
LABEL = {tile[0]: tile[3] for tile in TILES}
PREFIX = {tile[0]: tile[4] for tile in TILES}
_CAMERA = '(drive|d455|cam[3-6])'
NAME = re.compile(r'^(?:%s_\d{8}_\d{6}_\d{3}Z(?:_\d+)?\.avi|photo_%s_\d{8}_\d{6}_\d{3}Z\.jpg)$' % (_CAMERA, _CAMERA))
TYPES = {'.avi': 'video/x-msvideo', '.jpg': 'image/jpeg'}


def stamp_utc(seconds):
    """20261209_101530_123Z: UTC, as the ABEx records are named."""
    return time.strftime('%Y%m%d_%H%M%S', time.gmtime(seconds)) + '_%03dZ' % int(seconds % 1 * 1000)


def free_bytes(folder):
    """Free space of the disk the folder is on (of its nearest existing parent), or None."""
    path = folder
    while path and not os.path.isdir(path):
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def _chunk(fourcc, data):
    return fourcc + struct.pack('<I', len(data)) + data + (b'\0' if len(data) & 1 else b'')


class AviWriter:
    """Motion JPEG in an AVI file: RIFF, one video stream, an index at the end. The header is rewritten with
    what is known so far every time sync() is called, so a file whose writing was cut short (a killed process)
    still says how many pictures it holds; players read such a file without its index."""

    HEADER = 224                # bytes before the first picture, whatever the numbers in them

    def __init__(self, path):
        self.path = path
        self.file = open(path, 'wb')
        self.index = bytearray()
        self.frames, self.largest, self.movi = 0, 0, 0     # movi: bytes of the pictures' chunks so far
        self.size = None                                   # (width, height) of the first picture
        self.first_t = self.last_t = None
        self.closed = False
        self.file.write(self.header())

    def fps(self):
        """The mean rate of the pictures written; 30 until two of them say otherwise."""
        if self.frames >= 2 and self.last_t is not None and self.last_t > self.first_t:
            return min(240.0, max(0.1, (self.frames - 1) / (self.last_t - self.first_t)))
        return 30.0

    def header(self):
        width, height = self.size or (0, 0)
        fps = self.fps()
        avih = struct.pack('<14I', int(round(1e6 / fps)), int(self.largest * fps), 0, 0x10, self.frames, 0, 1,
                           self.largest, width, height, 0, 0, 0, 0)
        strh = struct.pack('<4s4sIHHIIIIIIIIhhhh', b'vids', b'MJPG', 0, 0, 0, 0, 1000, int(round(fps * 1000)), 0,
                           self.frames, self.largest, 0xFFFFFFFF, 0, 0, 0, min(width, 32767), min(height, 32767))
        strf = struct.pack('<IiiHH4sIiiII', 40, width, height, 1, 24, b'MJPG', width * height * 3, 0, 0, 0, 0)
        strl = b'strl' + _chunk(b'strh', strh) + _chunk(b'strf', strf)
        hdrl = b'hdrl' + _chunk(b'avih', avih) + b'LIST' + struct.pack('<I', len(strl)) + strl
        index = 8 + len(self.index) if self.closed else 0
        riff = 4 + 8 + len(hdrl) + 8 + 4 + self.movi + index
        made = (b'RIFF' + struct.pack('<I', riff) + b'AVI ' + b'LIST' + struct.pack('<I', len(hdrl)) + hdrl
                + b'LIST' + struct.pack('<I', 4 + self.movi) + b'movi')
        assert len(made) == self.HEADER
        return made

    @property
    def written(self):
        return self.HEADER + self.movi

    def add(self, data, at):
        """One picture (JPEG bytes) that arrived at `at` (seconds)."""
        if self.size is None:
            self.size = encoders.jpeg_size(data) or (0, 0)
        offset = 4 + self.movi                          # from the 'movi' of the list to this chunk
        chunk = _chunk(b'00dc', data)
        self.file.write(chunk)
        self.index += b'00dc' + struct.pack('<III', 0x10, offset, len(data))
        self.movi += len(chunk)
        self.frames += 1
        self.largest = max(self.largest, len(data))
        if self.first_t is None:
            self.first_t = at
        self.last_t = at

    def sync(self):
        self.file.seek(0)
        self.file.write(self.header())
        self.file.seek(0, os.SEEK_END)
        self.file.flush()

    def close(self):
        if self.closed:
            return
        self.file.write(b'idx1' + struct.pack('<I', len(self.index)) + bytes(self.index))
        self.closed = True
        self.sync()
        self.file.close()


def jpeg_of(kind, message, quality):
    """The picture of a message as JPEG bytes: as the camera made it, or encoded here from a raw image."""
    if kind == 'raw':
        image = encoders.picture(message.height, message.width, message.encoding, message.step, message.data)
        return encoders.jpeg(image, image.shape[0], quality)[0]
    data = bytes(message.data)
    if data[:2] != b'\xff\xd8':
        raise ValueError('not a JPEG picture')
    return data


class Recording:
    """One camera being recorded: put() hands over the messages, a thread of its own writes them."""

    def __init__(self, folder, stream, quality, min_free, free=free_bytes, wall=time.time, clock=time.monotonic,
                 segment_bytes=SEGMENT_BYTES, queue_bytes=QUEUE_BYTES):
        self.folder, self.stream, self.kind, self.quality = folder, stream, KIND[stream], quality
        self.min_free, self.free, self.clock = min_free, free, clock
        self.segment_bytes, self.queue_bytes = segment_bytes, queue_bytes
        self.base = '%s_%s' % (PREFIX[stream], stamp_utc(wall()))
        self.started_wall, self.started = wall(), clock()
        self.ended = None
        self.files, self.writer = [], None
        self.frames = self.bytes = self.dropped = self.broken = 0
        self.reason = ''                                # why it stopped by itself; '' when it was stopped
        self.pending, self.pending_bytes = collections.deque(), 0
        self.condition = threading.Condition()
        self.running = True
        os.makedirs(folder, exist_ok=True)
        self.thread = threading.Thread(target=self.run, name='record ' + stream, daemon=True)
        self.thread.start()

    def put(self, message, size, at):
        """A message of the camera, `size` bytes of picture, arrived at `at`. ROS thread: nothing is written."""
        with self.condition:
            if not self.running:
                return
            self.pending.append((message, size, at))
            self.pending_bytes += size
            while self.pending_bytes > self.queue_bytes and len(self.pending) > 1:
                self.pending_bytes -= self.pending.popleft()[1]
                self.dropped += 1
            self.condition.notify()

    def stop(self, reason='', wait_s=10.0):
        """Write what is waiting, close the file, end the thread."""
        with self.condition:
            if self.running and reason:
                self.reason = reason
            self.running = False
            self.condition.notify()
        if threading.current_thread() is not self.thread:
            self.thread.join(wait_s)

    @property
    def active(self):
        return self.thread.is_alive()

    def next_file(self):
        if self.writer is not None:
            self.writer.close()
        name = '%s%s.avi' % (self.base, '' if not self.files else '_%d' % (len(self.files) + 1))
        self.writer = AviWriter(os.path.join(self.folder, name))
        self.files.append(name)

    def write(self, message, at):
        try:
            data = jpeg_of(self.kind, message, self.quality)
        except ValueError:
            self.broken += 1
            return
        if self.writer is None or self.writer.written + 8 + len(data) > self.segment_bytes:
            self.next_file()
        self.writer.add(data, at)
        self.frames += 1
        self.bytes += len(data)

    def low_disk(self):
        free = self.free(self.folder)
        if free is not None and free < self.min_free:
            return 'stopped: the disk has less than %.1f GB left (cameras.min_free_gb)' % (self.min_free / 1e9)
        return ''

    def run(self):
        checked = self.clock()
        try:
            while True:
                with self.condition:
                    while self.running and not self.pending:
                        self.condition.wait(0.5)
                        if self.clock() - checked >= CHECK_S:
                            break
                    item = None
                    if self.pending:
                        item = self.pending.popleft()
                        self.pending_bytes -= item[1]
                    elif not self.running:
                        break
                if item is not None:
                    self.write(item[0], item[2])
                if self.clock() - checked >= CHECK_S:
                    checked = self.clock()
                    if self.writer is not None:
                        self.writer.sync()
                    reason = self.low_disk()
                    if reason:
                        with self.condition:
                            if self.running:
                                self.reason, self.running = reason, False
                            self.dropped += len(self.pending)       # nothing more goes to a full disk
                            self.pending.clear()
                            self.pending_bytes = 0
        except OSError as exc:
            with self.condition:
                self.reason, self.running = 'stopped: %s' % exc, False
                self.pending.clear()
        finally:
            if self.writer is not None:
                try:
                    self.writer.close()
                except OSError as exc:
                    self.reason = self.reason or 'the file could not be closed: %s' % exc
            self.ended = self.clock()

    def summary(self, now=None):
        now = self.clock() if now is None else now
        seconds = (self.ended if self.ended is not None else now) - self.started
        return {'stream': self.stream, 'file': self.files[0] if self.files else self.base + '.avi',
                'files': list(self.files), 'seconds': round(seconds, 1), 'frames': self.frames,
                'bytes': self.bytes, 'dropped': self.dropped, 'broken': self.broken,
                'fps': round(self.writer.fps(), 1) if self.writer is not None and self.frames > 1 else None,
                'started': round(self.started_wall, 1), 'reason': self.reason}


class Cameras:
    """The recordings and photos of all six tiles."""

    def __init__(self, folder, quality=90, min_free_gb=2.0, free=free_bytes, wall=time.time, clock=time.monotonic):
        self.shown_folder = folder
        self.folder = os.path.abspath(os.path.expanduser(folder))
        self.quality, self.min_free = int(quality), float(min_free_gb) * 1e9
        self.free, self.wall, self.clock = free, wall, clock
        self.recordings, self.finished, self.photos = {}, {}, {}
        self.lock = threading.Lock()

    def tidy(self):
        """Recordings that stopped by themselves (a full disk) move to the finished ones."""
        for stream, recording in list(self.recordings.items()):
            if not recording.active:
                self.finished[stream] = recording.summary()
                del self.recordings[stream]

    def recording(self):
        """The streams being recorded: their input has to stay subscribed."""
        with self.lock:
            self.tidy()
            return list(self.recordings)

    def on_frame(self, key, message, now):
        """Every message of a camera input (ROS thread): handed to its recording, if there is one."""
        for stream, recording in list(self.recordings.items()):
            if SOURCE[stream] == key:
                recording.put(message, len(message.data), now)

    def start(self, stream):
        """Start recording a camera. Returns the name of its first file; LookupError if it cannot."""
        with self.lock:
            self.tidy()
            if stream in self.recordings:
                raise LookupError('%s is being recorded already' % LABEL[stream])
            free = self.free(self.folder)
            if free is not None and free < self.min_free:
                raise LookupError('the disk has %.1f GB left, less than cameras.min_free_gb (%.1f GB)'
                                  % (free / 1e9, self.min_free / 1e9))
            recording = Recording(self.folder, stream, self.quality, self.min_free, self.free, self.wall,
                                  self.clock)
            self.recordings[stream] = recording
            return recording.base + '.avi'

    def stop(self, stream):
        """Stop recording a camera: what was written. LookupError if it was not being recorded."""
        with self.lock:
            recording = self.recordings.pop(stream, None)
            if recording is None:
                self.tidy()
                raise LookupError('%s is not being recorded' % LABEL[stream])
        recording.stop()
        summary = recording.summary()
        if not recording.frames:
            summary['reason'] = summary['reason'] or 'no picture arrived while recording: no file was written'
        with self.lock:
            self.finished[stream] = summary
        return summary

    def photo(self, stream, message, age_s):
        """The newest picture of a camera as a JPEG file: (name, bytes, width, height). LookupError if there is
        no picture of the last FRESH_S."""
        if message is None or age_s is None or age_s > FRESH_S:
            raise LookupError('no picture from the %s in the last second' % LABEL[stream])
        try:
            data = jpeg_of(KIND[stream], message, self.quality)
        except ValueError as exc:
            raise LookupError('the newest picture of the %s cannot be kept: %s' % (LABEL[stream], exc))
        os.makedirs(self.folder, exist_ok=True)
        name = 'photo_%s_%s.jpg' % (PREFIX[stream], stamp_utc(self.wall()))
        path = os.path.join(self.folder, name)
        with open(path + '.part', 'wb') as out:
            out.write(data)
        os.replace(path + '.part', path)
        width, height = encoders.jpeg_size(data) or (0, 0)
        with self.lock:
            self.photos[stream] = {'file': name, 'bytes': len(data), 'w': width, 'h': height,
                                   'time': round(self.wall(), 1)}
        return name, len(data), width, height

    def busy_files(self):
        with self.lock:
            return {name for recording in self.recordings.values() for name in recording.files}

    def files(self, limit=FILES_SHOWN):
        """The newest recordings and photos in the folder: [{name, bytes, time, kind, camera}], and how many
        there are and their size in all."""
        found = []
        try:
            entries = list(os.scandir(self.folder))
        except OSError:
            entries = []
        busy = self.busy_files()
        for entry in entries:
            match = NAME.match(entry.name)
            if not match:
                continue
            try:
                info = entry.stat()
            except OSError:
                continue
            found.append({'name': entry.name, 'bytes': info.st_size, 'time': round(info.st_mtime, 1),
                          'kind': 'photo' if entry.name.startswith('photo_') else 'video',
                          'camera': match.group(1) or match.group(2), 'busy': entry.name in busy})
        found.sort(key=lambda item: -item['time'])
        return found[:limit], len(found), sum(item['bytes'] for item in found)

    def open_file(self, name):
        """A recording or photo for a download: (open file, bytes, media type). LookupError if the name is not
        one of them, or the file is still being written."""
        if not isinstance(name, str) or not NAME.match(name):
            raise LookupError('no such recording or photo')
        if name in self.busy_files():
            raise LookupError('%s is still being recorded: stop the recording first' % name)
        path = os.path.join(self.folder, name)
        if not os.path.isfile(path):
            raise LookupError('no such recording or photo')
        source = open(path, 'rb')
        return source, os.fstat(source.fileno()).st_size, TYPES[os.path.splitext(name)[1]]

    def document(self, sources, now=None):
        """What the CAMERA page shows besides the pictures. sources: {stream: what is known of its camera}."""
        now = self.clock() if now is None else now
        with self.lock:
            self.tidy()
            recordings = {stream: recording.summary(now) for stream, recording in self.recordings.items()}
            finished, photos = dict(self.finished), dict(self.photos)
        files, count, total = self.files()
        free = self.free(self.folder)
        return {
            'folder': self.shown_folder, 'free_gb': round(free / 1e9, 1) if free is not None else None,
            'min_free_gb': round(self.min_free / 1e9, 1),
            'tiles': [{'stream': stream, 'label': label, 'kind': kind, 'source': sources.get(stream),
                       'recording': recordings.get(stream), 'last': finished.get(stream), 'photo': photos.get(stream)}
                      for stream, _, kind, label, _ in TILES],
            'files': files, 'count': count, 'bytes': total,
        }

    def close(self):
        """Every recording stopped and its file closed: when the dashboard stops."""
        with self.lock:
            recordings, self.recordings = list(self.recordings.items()), {}
        for stream, recording in recordings:
            recording.stop('the dashboard stopped')
            self.finished[stream] = recording.summary()
