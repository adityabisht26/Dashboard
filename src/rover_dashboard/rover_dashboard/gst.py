"""The video, made by GStreamer.

    ROVER   camera -> H.264 encoder -> RTP -> UDP   ----radio---->   BASE   UDP -> H.264 decoder -> JPEG -> browser

Every pipeline here runs as a program of its own, `gst-launch-1.0 <pipeline>`, never inside the dashboard:

  * the exact command is in the log. Paste it into a terminal to try it by hand;
  * when GStreamer fails, the video stops and the dashboard goes on;
  * GStreamer's libraries are never loaded into a ROS 2 process (Ubuntu's bring libunwind, which can break
    the C++ exceptions of ROS 2's DDS).

JPEG pictures that Python needs (the rover's photos and recordings, the base station's pictures for the browser)
come out of the program's standard output, each with a small header in front (multipartmux):

    --frame\r\nContent-Type: image/jpeg\r\nContent-Length: 12345\r\n\r\n<12345 bytes of JPEG>\r\n

Try it by hand, test picture instead of a camera, both ends on one computer:

    python3 -m rover_dashboard.gst send 127.0.0.1 5600        # prints the command it runs
    python3 -m rover_dashboard.gst receive 5600               # prints pictures per second

No ROS imports.
"""
import ctypes
import glob
import os
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import threading
import time

GST_LAUNCH = shutil.which('gst-launch-1.0')
GST_INSPECT = shutil.which('gst-inspect-1.0')
INSTALL = ('sudo apt install gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good '
           'gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly gstreamer1.0-libav')
BOUNDARY = b'--frame'

# ---- the H.264 encoders: JPEG pictures in, H.264 out ---------------------------------------------------
# {w} {h}: size sent, {kbps} / {bps}: bitrate, {gop}: pictures from one keyframe to the next.
# name: (an element that must exist for it to be tried, the pipeline)
JETSON_ENCODER = ('nvv4l2h264enc bitrate={bps} control-rate=1 iframeinterval={gop} idrinterval={gop} '
                  'insert-sps-pps=true preset-level=1 maxperf-enable=true')
ENCODERS = {
    # Jetson: the hardware decodes the JPEG and the hardware encodes
    'jetson': ('nvv4l2h264enc',
               'nvv4l2decoder mjpeg=1 ! nvvidconv ! video/x-raw(memory:NVMM),format=NV12,width={w},height={h} ! '
               + JETSON_ENCODER),
    # Jetson: the CPU decodes the JPEG (for cameras whose JPEG the hardware decoder refuses)
    'jetson-cpu-decode': ('nvv4l2h264enc',
                          'jpegdec ! videoconvert ! video/x-raw,format=I420 ! nvvidconv ! '
                          'video/x-raw(memory:NVMM),format=NV12,width={w},height={h} ! ' + JETSON_ENCODER),
    # any computer: x264 in software, tuned for low delay (a Jetson Orin Nano has no hardware encoder)
    'x264': ('x264enc',
             'jpegdec ! videoconvert ! videoscale ! video/x-raw,format=I420,width={w},height={h} ! '
             'x264enc tune=zerolatency speed-preset=ultrafast bitrate={kbps} key-int-max={gop} bframes=0 '
             'vbv-buf-capacity=300'),
}
# RTP packets of at most 1200 bytes: no packet is cut in pieces on its way over the radio
RTP_OUT = 'rtph264pay config-interval=1 pt=96 mtu=1200 ! udpsink host={host} port={port} sync=false async=false'
RTP_CAPS = 'application/x-rtp,media=video,clock-rate=90000,encoding-name=H264,payload=96'
QUEUE = 'queue max-size-buffers=2 leaky=downstream'         # the newest pictures; older ones are dropped
JPEG_OUT = 'multipartmux boundary=frame ! fdsink fd=1 sync=false'

_exists = {}


def has(element):
    """Whether GStreamer has this element on this computer (asked once).

    Asked with `gst-inspect-1.0 <element>`, not with its --exists: that one also wants the element's plugin to
    be as new as GStreamer itself, and NVIDIA's plugins on a Jetson carry old version numbers (1.14, 1.2.3), so
    --exists says no to an encoder that is there and works."""
    if element not in _exists:
        _exists[element] = bool(GST_INSPECT) and subprocess.call(
            [GST_INSPECT, element], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
    return _exists[element]


def encoders_here(wanted='auto'):
    """The encoders to try on this computer, best first. `wanted`: auto, or the name of one."""
    if wanted != 'auto':
        if wanted not in ENCODERS:
            raise ValueError('video encoder "%s": one of auto, %s' % (wanted, ', '.join(ENCODERS)))
        return [wanted]
    return [name for name, (element, _) in ENCODERS.items() if has(element)]


def size_sent(width, height, wanted_height):
    """(w, h) of the video sent: wanted_height, never taller than the camera's picture, same shape, even."""
    h = max(2, min(int(wanted_height), int(height)) // 2 * 2)
    w = max(2, int(round(width * h / float(height) / 2.0)) * 2)
    return w, h


# ---- pipelines -----------------------------------------------------------------------------------------

def h264_branch(encoder, width, height, send_height, kbps, key_s, fps, host, port):
    w, h = size_sent(width, height, send_height)
    gop = max(1, int(round(key_s * fps)))
    middle = ENCODERS[encoder][1].format(w=w, h=h, kbps=int(kbps), bps=int(kbps) * 1000, gop=gop)
    return middle + ' ! ' + RTP_OUT.format(host=host, port=int(port))


def camera_pipeline(source, width, height, fps, encoder, send_height, send_fps, kbps, key_s, host, port):
    """A USB camera to the base station, and every picture of it as JPEG on the standard output.

    source: '/dev/video0' (a camera that makes JPEG pictures itself, as nearly all USB cameras do),
            'raw:/dev/video0' (a camera that only makes raw pictures), or 'test' (a moving test picture)."""
    caps = 'width=%d,height=%d,framerate=%d/1' % (width, height, fps)
    if source == 'test':                    # a ball that moves, and the running time where GStreamer can write
        clock = ' ! timeoverlay halignment=center valignment=center shaded-background=true' \
            if has('timeoverlay') else ''
        head = 'videotestsrc is-live=true pattern=ball ! video/x-raw,%s%s ! jpegenc quality=85' % (caps, clock)
    elif source.startswith('raw:'):
        head = 'v4l2src device=%s do-timestamp=true ! video/x-raw,%s ! videoconvert ! jpegenc quality=90' \
            % (source[4:], caps)
    else:
        head = 'v4l2src device=%s do-timestamp=true ! image/jpeg,%s' % (source, caps)
    send_fps = max(1, min(int(send_fps), int(fps)))
    video = h264_branch(encoder, width, height, send_height, kbps, key_s, send_fps, host, port)
    text = ('%s ! tee name=t '
            't. ! %s ! videorate drop-only=true ! image/jpeg,framerate=%d/1 ! %s '
            't. ! %s ! %s' % (head, QUEUE, send_fps, video, QUEUE, JPEG_OUT))
    return text.split()


def stdin_pipeline(width, height, fps, encoder, send_height, kbps, key_s, host, port):
    """JPEG pictures written to the program's standard input (those of a ROS topic) to the base station."""
    video = h264_branch(encoder, width, height, send_height, kbps, key_s, fps, host, port)
    return ('fdsrc fd=0 do-timestamp=true ! jpegparse ! %s' % video).split()


def receiver_pipeline(port, quality=85, latency_ms=50):
    """H.264 from the rover on a UDP port, as JPEG pictures on the standard output."""
    text = ('udpsrc port=%d caps=%s ! rtpjitterbuffer latency=%d drop-on-latency=true ! rtph264depay ! '
            'avdec_h264 ! videoconvert ! jpegenc quality=%d ! %s'
            % (int(port), RTP_CAPS, int(latency_ms), int(quality), JPEG_OUT))
    return text.split()


def command_line(words):
    """The pipeline as a command to paste into a terminal."""
    return 'gst-launch-1.0 ' + ' '.join(word if word == '!' else shlex.quote(word) for word in words)


# ---- the cameras of this computer ------------------------------------------------------------------------

def usb_cameras(root='/sys/class/video4linux'):
    """[(device, name)] of every camera the kernel knows, in the order of their numbers. A camera has several
    /dev/video entries; only the first of each carries pictures."""
    found = []
    for entry in glob.glob(os.path.join(root, 'video*')):
        try:
            with open(os.path.join(entry, 'name')) as fh:
                name = fh.read().strip()
            with open(os.path.join(entry, 'index')) as fh:
                first = int(fh.read()) == 0
            number = int(os.path.basename(entry)[5:])
        except (OSError, ValueError):
            continue
        if first:
            found.append((number, '/dev/video%d' % number, name))
    return [(device, name) for _, device, name in sorted(found)]


def assign_cameras(sources, found):
    """Which device each stream gets. sources: {stream: 'auto' | '/dev/...' | 'raw:/dev/...' | 'test' |
    'topic:...' | 'off'} in the order of the tiles. 'auto' takes the next camera of `found` that is not a
    RealSense (those belong to their own driver) and that no stream names itself. Returns
    {stream: (source, name of the camera)}; a stream for which no camera is left gets ('', '')."""
    named = {source.replace('raw:', '') for source in sources.values() if source.startswith(('/dev/', 'raw:'))}
    named = {os.path.realpath(device) for device in named}
    free = [(device, name) for device, name in found
            if 'realsense' not in name.lower() and os.path.realpath(device) not in named]
    names = {os.path.realpath(device): name for device, name in found}
    given = {}
    for stream, source in sources.items():
        if source == 'auto':
            given[stream] = free.pop(0) if free else ('', '')
        elif source.startswith(('/dev/', 'raw:')):
            given[stream] = (source, names.get(os.path.realpath(source.replace('raw:', '')), ''))
        else:
            given[stream] = (source, {'test': 'test picture'}.get(source, ''))
    return given


# ---- JPEG pictures ------------------------------------------------------------------------------------------

def jpeg_size(data):
    """(width, height) of a JPEG read from its header, or None. Nothing is decoded."""
    data = bytes(data[:65536]) if len(data) > 65536 else bytes(data)
    if data[:2] != b'\xff\xd8':
        return None
    position = 2
    while position + 9 < len(data):
        if data[position] != 0xff:
            return None
        marker = data[position + 1]
        if marker == 0xff:                          # fill byte
            position += 1
            continue
        if 0xd0 <= marker <= 0xd9 or marker == 0x01:        # markers without a length
            position += 2
            continue
        length = struct.unpack_from('>H', data, position + 2)[0]
        if 0xc0 <= marker <= 0xcf and marker not in (0xc4, 0xc8, 0xcc):
            height, width = struct.unpack_from('>HH', data, position + 5)
            return width, height
        position += 2 + length
    return None


# ---- one gst-launch-1.0 program ----------------------------------------------------------------------------

_libc = ctypes.CDLL(None)


def _end_with_parent():
    """Runs in the new program before gst-launch-1.0 starts: the kernel ends it when the thread that started
    it ends (PR_SET_PDEATHSIG). So a dashboard that was killed leaves no GStreamer behind that still holds the
    camera or the UDP port. Start a GstProgram from a thread that lives as long as the program should."""
    _libc.prctl(1, signal.SIGTERM)


def split_jpegs(pending):
    """(pictures, rest) of what came out of a pipeline that ends in JPEG_OUT: the whole JPEG pictures in
    `pending`, and the bytes after them that are not a whole picture yet."""
    pictures = []
    while True:
        start = pending.find(BOUNDARY)
        if start < 0:
            return pictures, pending[-len(BOUNDARY):]
        head_end = pending.find(b'\r\n\r\n', start)
        if head_end < 0:
            return pictures, pending[start:]
        length = None
        for line in pending[start:head_end].split(b'\r\n'):
            if line.lower().startswith(b'content-length:'):
                length = int(line.split(b':', 1)[1])
        if length is None:                      # not a header after all: look further on
            pending = pending[start + len(BOUNDARY):]
            continue
        body = head_end + 4
        if len(pending) < body + length:
            return pictures, pending[start:]
        pictures.append(pending[body:body + length])
        pending = pending[body + length:]


class GstProgram:
    """gst-launch-1.0 running one pipeline.

    on_jpeg(bytes) is called, from a thread of this object, with every JPEG picture the pipeline writes to its
    standard output. With stdin=True, write(bytes) hands the pipeline a JPEG picture.

    What it is doing is in plain attributes: command, started, pictures, bytes, last_picture, errors."""

    def __init__(self, name, words, on_jpeg=None, stdin=False, log=None):
        self.name, self.words, self.on_jpeg, self.log = name, list(words), on_jpeg, log
        self.command = command_line(self.words)
        self.started = time.monotonic()
        self.pictures = self.bytes = 0          # JPEG pictures that came out, and their bytes
        self.last_picture = None                # when the newest came out (time.monotonic())
        self.errors = []                        # the last lines the program wrote to its error output
        self.fault = ''                         # the last fault of on_jpeg, so that it is logged once
        self.stopped = False
        if not GST_LAUNCH:
            raise OSError('gst-launch-1.0 is not installed: ' + INSTALL)
        self.process = subprocess.Popen(
            [GST_LAUNCH, '-q'] + self.words, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0, start_new_session=True,
            preexec_fn=_end_with_parent)
        threading.Thread(target=self._read_output, name='gst-out ' + name, daemon=True).start()
        threading.Thread(target=self._read_errors, name='gst-err ' + name, daemon=True).start()
        if log:
            log.info('video %s: started  %s' % (name, self.command))

    @property
    def running(self):
        return self.process.poll() is None

    def age(self):
        return time.monotonic() - self.started

    def error(self):
        """Why it failed, in the program's own words: its ERROR lines, else the last it said."""
        lines = [line for line in self.errors if 'ERROR' in line or 'rror:' in line]
        text = ' / '.join((lines or self.errors)[-3:])
        if not text and not self.running:
            text = 'gst-launch-1.0 ended with status %s' % self.process.returncode
        return text

    def write(self, data):
        """One JPEG picture for a pipeline that reads its standard input. False when the program has ended.
        Blocks while the pipeline is busy: call it from a thread that may wait."""
        try:
            self.process.stdin.write(data)
            return True
        except (OSError, ValueError):
            return False

    def stop(self):
        if self.stopped:
            return
        self.stopped = True
        for pipe in (self.process.stdin,):
            try:
                if pipe:
                    pipe.close()
            except OSError:
                pass
        if self.running:
            self.process.terminate()
            try:
                self.process.wait(1.0)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(1.0)
        if self.log:
            self.log.info('video %s: stopped' % self.name)

    def _read_output(self):
        pending = b''
        while True:
            try:
                chunk = os.read(self.process.stdout.fileno(), 1 << 20)
            except (OSError, ValueError):
                return
            if not chunk:
                return
            pictures, pending = split_jpegs(pending + chunk)
            for picture in pictures:
                self.pictures += 1
                self.bytes += len(picture)
                self.last_picture = time.monotonic()
                if self.on_jpeg and not self.stopped:
                    try:
                        self.on_jpeg(picture)
                    except Exception as exc:    # noqa: B902 a fault in the taker must not end the reading
                        if self.log and repr(exc) != self.fault:        # said once, not for every picture
                            self.log.error('video %s: a picture could not be handled: %r' % (self.name, exc))
                        self.fault = repr(exc)

    def _read_errors(self):
        for line in iter(self.process.stderr.readline, b''):
            text = line.decode('utf-8', 'replace').strip()
            if text:
                self.errors = (self.errors + [text])[-20:]
                if self.log and not self.stopped:
                    # NVIDIA's encoder announces itself on the error output ("NvMMLiteOpen", "NVENC"): only
                    # what calls itself an error or a warning is logged as one. (Two calls on two lines: a ROS
                    # logger does not let one line of code log at two levels.)
                    if 'ERROR' in text or 'rror:' in text or 'WARNING' in text:
                        self.log.warning('video %s: gst-launch-1.0 says: %s' % (self.name, text))
                    else:
                        self.log.info('video %s: gst-launch-1.0 says: %s' % (self.name, text))


class Rate:
    """Pictures and bits per second over the last two seconds: add(bytes) for each picture."""

    def __init__(self, window_s=2.0):
        self.window_s, self.events, self.lock = window_s, [], threading.Lock()

    def add(self, size, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            self.events.append((now, size))
            if len(self.events) > 2000:
                self.events = [event for event in self.events if now - event[0] <= self.window_s]

    def read(self, now=None):
        """(pictures per second, bits per second)"""
        now = time.monotonic() if now is None else now
        with self.lock:
            self.events = [event for event in self.events if now - event[0] <= self.window_s]
            return len(self.events) / self.window_s, 8.0 * sum(size for _, size in self.events) / self.window_s


# ---- by hand ---------------------------------------------------------------------------------------------

class _Print:
    def info(self, text):
        print(text, flush=True)
    warning = error = info


def main(arguments=None):
    """python3 -m rover_dashboard.gst send <host> <port> [camera]   |   receive <port>   |   cameras"""
    arguments = sys.argv[1:] if arguments is None else arguments
    if not GST_LAUNCH:
        print('gst-launch-1.0 is not installed:\n    ' + INSTALL)
        return 1
    if arguments[:1] == ['cameras']:
        for device, name in usb_cameras():
            print('%-14s %s' % (device, name))
        print('encoders here, best first: %s' % (', '.join(encoders_here()) or 'none: ' + INSTALL))
        return 0
    rate = Rate()
    if arguments[:1] == ['send'] and len(arguments) >= 3:
        source = arguments[3] if len(arguments) > 3 else 'test'
        for encoder in encoders_here():
            words = camera_pipeline(source, 1280, 720, 30, encoder, 720, 30, 1500, 1.0, arguments[1], arguments[2])
            program = GstProgram('%s (%s)' % (source, encoder), words, lambda jpeg: rate.add(len(jpeg)), log=_Print())
            try:
                while program.running:
                    time.sleep(2.0)
                    print('  the camera gives %.1f pictures/s' % rate.read()[0], flush=True)
            except KeyboardInterrupt:
                program.stop()
                return 0
            print('  encoder %s does not work here: %s' % (encoder, program.error()))
        return 1
    if arguments[:1] == ['receive'] and len(arguments) >= 2:
        program = GstProgram('receiver', receiver_pipeline(arguments[1]), lambda jpeg: rate.add(len(jpeg)),
                             log=_Print())
        try:
            while program.running:
                time.sleep(2.0)
                fps, bps = rate.read()
                print('  %.1f pictures/s decoded (%.0f kB each as JPEG)' % (fps, bps / 8e3 / fps if fps else 0),
                      flush=True)
        except KeyboardInterrupt:
            pass
        program.stop()
        return 0
    print(main.__doc__)
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
