"""THE BASE STATION'S HALF of the dashboard. It runs on the operator's computer and needs no ROS:

    ros2 launch rover_dashboard base.launch.py rover:=192.168.50.147
    python3 -m rover_dashboard.base_server --rover 192.168.50.147      # the same without ROS, from src/rover_dashboard

Then open http://127.0.0.1:8080 in a browser on this computer.

What it does, and nothing else:

  1. serves the web page (the folder web/) and one WebSocket to each browser;
  2. keeps one TCP connection to the rover (rover_node.py, port 5500) and tries again when it breaks. Frames
     that arrive are passed on to the browsers that have their stream switched on; what a browser asks is passed
     on to the rover, and the rover's answer back to that browser;
  3. runs one GStreamer program per camera a browser looks at: it receives the rover's H.264 from a UDP port
     and hands JPEG pictures to those browsers (gst.py). The command of each is in the log;
  4. fetches the downloads (recordings, photos, records) from the rover's file port when a browser asks.

Everything runs in one thread (asyncio); only GStreamer's pictures come from threads of their own and are
handed over. Every ten seconds one log line says what is going on, and the page's DIAGNOSTICS shows the same.
"""
import argparse
import asyncio
import collections
import logging
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

import uvicorn
import wsproto      # noqa: F401 uvicorn is told to use it: fail here, with a clear name, if it is missing
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from rover_dashboard import gst, protocol
from rover_dashboard.files import packaged

VERSION = '0.2.0'
ON_AT_START = ('diagnostics', 'poses', 'objects', 'obstacles', 'costmap', 'photo', 'detections', 'mapping')
KEPT = ('map_grid', 'global_costmap', 'map_cloud')      # sent once by the rover: kept here for browsers that come later
SILENT_S = 5.0                  # the rover sends its status twice a second: nothing for this long is a lost link
BROWSER_SILENT_S = 10.0         # a browser pings twice a second: one not heard for this long is let go
RETRY_S = 1.0                   # the rover is tried again this long after the link broke
STALE_S = 3.0                   # the rover's status is not shown as current when it is older than this

log = logging.getLogger('base')


class Browser:
    """One browser on the WebSocket."""

    def __init__(self, websocket, name):
        self.websocket, self.name = websocket, name
        self.on = {stream: stream in ON_AT_START for stream in protocol.SWITCHABLE}
        self.waiting = {}                       # stream: its newest frame not yet sent (an older one is replaced)
        self.urgent = collections.deque()       # frames that must all arrive: the greeting, answers, photographs
        self.wake = asyncio.Event()
        self.heard = time.monotonic()
        self.rates = {}                         # stream: gst.Rate of what was sent to this browser

    def put(self, stream, frame, every=False):
        if every:
            self.urgent.append((stream, frame))
        else:
            self.waiting[stream] = frame
        self.wake.set()


class Receiver:
    """The video of one camera as it arrives here: a UDP port and the GStreamer program that listens on it."""

    def __init__(self, stream, port):
        self.stream, self.port = stream, port
        self.program = None                     # gst.GstProgram while a browser looks at the stream
        self.rate = gst.Rate()                  # pictures decoded per second
        self.retry_at = 0.0
        self.text = ''                          # what is wrong, in words
        self.sequence = 0


class Base:
    def __init__(self, options):
        self.options = options
        self.loop = None
        self.browsers = set()
        self.counter = 0                        # numbers the browsers
        self.receivers = {stream: Receiver(stream, options.video_port + index)
                          for index, stream in enumerate(protocol.VIDEO)}
        self.kept = {}                          # stream of KEPT: its newest frame
        self.photos = {}                        # (run, object id): the frame with its photograph
        # the link to the rover
        self.writer = None                      # the connection while there is one
        self.connected_at = None
        self.link_text = 'not tried yet'        # what the link is doing, in words
        self.attempts = 0
        self.rover_hello = None                 # the rover's greeting
        self.rover_status, self.status_at = None, -1e9      # its newest status and when it arrived
        self.rate = gst.Rate()                  # telemetry arriving from the rover
        self.pings = {}                         # id: when it was sent
        self.ping_id = 0
        self.rtt_ms = None
        self.sequence = 0
        self.wanted_sent = None

    # =================================================================================================
    # the link to the rover
    # =================================================================================================

    async def rover_link(self):
        """Connect to the rover, read its frames until the link breaks, try again. For ever."""
        host, port = self.options.rover, self.options.rover_port
        while True:
            self.attempts += 1
            try:
                reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 3.0)
            except (OSError, asyncio.TimeoutError) as exc:
                text = protocol.why_not_connected(exc, host, port)
                if text != self.link_text:
                    log.error('NO LINK TO THE ROVER: %s' % text)
                self.link_text = text
                await asyncio.sleep(RETRY_S)
                continue
            writer.get_extra_info('socket').setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.writer, self.connected_at, self.attempts = writer, time.monotonic(), 0
            self.link_text, self.wanted_sent = 'connected', None
            log.info('link to the rover %s:%d is up' % (host, port))
            self.send_wanted()                  # at once: the rover starts sending what the browsers look at
            try:
                frames = protocol.FrameReader()
                while True:
                    data = await asyncio.wait_for(reader.read(1 << 16), SILENT_S)
                    if not data:
                        raise ConnectionError('the rover closed the connection (did rover_node stop?)')
                    for frame in frames.feed(data):
                        self.on_rover_frame(frame)
            except asyncio.TimeoutError:
                self.link_text = 'the link broke: nothing from the rover for %.0f s' % SILENT_S
            except (OSError, ValueError) as exc:
                self.link_text = 'the link broke: %s' % exc
            log.error('LINK TO THE ROVER LOST: %s. Trying again.' % self.link_text)
            self.writer, self.connected_at, self.rtt_ms = None, None, None
            self.pings.clear()
            writer.close()
            await asyncio.sleep(RETRY_S)

    def tell_rover(self, request):
        """Send the rover one request. False when there is no link."""
        if self.writer is None:
            return False
        if self.writer.transport.get_write_buffer_size() > 1 << 20:     # the link takes nothing any more
            self.writer.transport.abort()
            return False
        self.writer.write(protocol.request_line(request))
        return True

    def on_rover_frame(self, frame):
        """One frame from the rover: kept if it is for this program, else passed on to the browsers."""
        self.rate.add(len(frame))
        stream = protocol.stream_of(frame)
        if stream == 'status':
            self.rover_status, self.status_at = protocol.unpack(frame)['payload'], time.monotonic()
        elif stream == 'hello':
            self.rover_hello = protocol.unpack(frame)['payload']
            log.info('the rover is "%s", version %s' % (self.rover_hello.get('title'), self.rover_hello.get('version')))
            for browser in self.browsers:
                self.greet(browser)
        elif stream in ('pong', 'reply'):
            answer = protocol.unpack(frame)['payload']
            if stream == 'pong' and answer.get('to') is None:       # the answer to a ping of this program
                sent = self.pings.pop(answer.get('id'), None)
                if sent is not None:
                    rtt = (time.monotonic() - sent) * 1000.0
                    self.rtt_ms = rtt if self.rtt_ms is None else 0.7 * self.rtt_ms + 0.3 * rtt
                return
            for browser in self.browsers:                           # the answer to what a browser asked
                if browser.name == answer.get('to'):
                    browser.put(stream, frame, every=True)
        else:
            if stream in KEPT:
                self.kept[stream] = frame
            elif stream == 'photo':
                about = protocol.unpack(frame)['description']
                self.photos[(about.get('run'), about.get('id'))] = frame
            for browser in self.browsers:
                if browser.on.get(stream):
                    browser.put(stream, frame, every=stream == 'photo')

    # =================================================================================================
    # the video: one GStreamer program per camera a browser looks at
    # =================================================================================================

    def looked_at(self, stream):
        return any(browser.on.get(stream) for browser in self.browsers)

    def tend_video(self):
        """Twice a second: a receiver runs exactly while a browser has its stream switched on."""
        now = time.monotonic()
        for receiver in self.receivers.values():
            wanted, program = self.looked_at(receiver.stream), receiver.program
            if program is not None and not wanted:
                program.stop()
                receiver.program, receiver.text = None, ''
            elif program is not None and not program.running:
                receiver.text = 'the receiving program ended: %s' % program.error()
                log.error('video %s: %s' % (receiver.stream, receiver.text))
                program.stop()
                receiver.program, receiver.retry_at = None, now + 2.0
            elif program is None and wanted and now >= receiver.retry_at:
                def on_jpeg(jpeg, receiver=receiver):       # called from the program's thread: handed over
                    self.loop.call_soon_threadsafe(self.on_video_jpeg, receiver, jpeg)
                try:
                    receiver.program = gst.GstProgram(
                        receiver.stream, gst.receiver_pipeline(receiver.port, self.options.jpeg_quality), on_jpeg,
                        log=log)
                    receiver.text = ''
                except OSError as exc:
                    receiver.text, receiver.retry_at = str(exc), now + 10.0
                    log.error('video %s: %s' % (receiver.stream, exc))

    def on_video_jpeg(self, receiver, jpeg):
        """One decoded picture of a camera: to every browser that looks at it."""
        receiver.rate.add(len(jpeg))
        receiver.sequence += 1
        size = gst.jpeg_size(jpeg) or (0, 0)
        frame = protocol.pack(receiver.stream, receiver.sequence, time.time(), {'w': size[0], 'h': size[1]}, jpeg)
        for browser in self.browsers:
            if browser.on.get(receiver.stream):
                browser.put(receiver.stream, frame)

    def video_report(self, stream, rover_side):
        """What is known of one camera's video at both ends, and in words what is wrong if something is."""
        receiver, now = self.receivers[stream], time.monotonic()
        fps, bps = receiver.rate.read(now)
        program = receiver.program
        report = dict(rover_side or {})
        report.update({'port': receiver.port, 'receiving': program is not None, 'rx_fps': round(fps, 1),
                       'rx_command': program.command if program else '', 'rx_text': receiver.text})
        if program is not None and not receiver.text and fps == 0.0 and program.age() > 3.0:
            if self.writer is None:
                report['rx_text'] = 'no video: no link to the rover'
            elif rover_side and rover_side.get('state') == 'on':    # else the rover's own words say why
                report['rx_text'] = ('the rover sends this video to %s, but nothing arrives on UDP port %d of this '
                                     'computer: a firewall here (sudo ufw allow %d/udp), or the rover cannot reach '
                                     'that address' % (rover_side.get('to') or '?', receiver.port, receiver.port))
        return report

    # =================================================================================================
    # the browsers
    # =================================================================================================

    def greet(self, browser):
        """The greeting: what streams there are and what the rover offers (as far as it has said)."""
        rover = self.rover_hello or {}
        hello = {
            'title': rover.get('title', self.options.title), 'version': VERSION, 'protocol': protocol.VERSION,
            'streams': {name: list(entry) for name, entry in protocol.STREAMS.items()},
            'switchable': list(protocol.SWITCHABLE), 'modes': rover.get('modes', ['TELEOP', 'RECON', 'AUTONOMOUS']),
            'settings': rover.get('settings', {}), 'remote': rover.get('remote', {}),
            'frames': rover.get('frames', {'base_frame': 'base_link', 'odom_frame': 'odom', 'map_frame': 'map',
                                           'camera_frame': 'camera_link'}),
            'you': browser.name, 'rover': '%s:%d' % (self.options.rover, self.options.rover_port),
        }
        for key in ('topics', 'cameras'):
            if key in rover:
                hello[key] = rover[key]
        self.sequence += 1
        browser.put('hello', protocol.pack_json('hello', self.sequence, time.time(), hello), every=True)

    def status_for(self, browser):
        """The status a browser gets twice a second: the rover's own, if it is current, and with it what this
        program knows: the link to the rover, the streams of this browser, the video as it arrives."""
        now = time.monotonic()
        current = self.rover_status is not None and now - self.status_at < STALE_S and self.writer is not None
        if self.rover_status is not None:
            status = dict(self.rover_status)
        else:
            status = {'mode': 'TELEOP', 'mode_source': 'not known: the rover has not been heard yet',
                      'mode_since': 0.0, 'read_only': False, 'settings': {},
                      'audit': {'written': 0, 'lost': 0, 'problem': ''}}
        if not current:
            status['health'] = None
        # 'time' stays the rover's own (its clock need not agree with this computer's): the page counts
        # "in this mode for ..." from two times of the same clock. Without a rover, this computer's.
        status.setdefault('time', round(time.time(), 3))
        streams = {}
        settings = status.get('settings') or {}
        for name in ('status',) + protocol.SWITCHABLE:
            fps, bps = browser.rates[name].read(now) if name in browser.rates else (0.0, 0.0)
            streams[name] = {'on': browser.on.get(name, True), 'bps': round(bps), 'fps': round(fps, 1),
                             'cap': settings.get('rate.' + name)}
        status['link'] = {
            'rover': {'connected': self.writer is not None,
                      'address': '%s:%d' % (self.options.rover, self.options.rover_port),
                      'text': self.link_text, 'attempts': self.attempts,
                      'connected_s': round(now - self.connected_at, 1) if self.connected_at else None,
                      'rtt_ms': round(self.rtt_ms, 1) if self.rtt_ms is not None else None,
                      'status_age_s': round(now - self.status_at, 1) if self.rover_status is not None else None,
                      'bps': round(self.rate.read(now)[1])},
            'clients': len(self.browsers), 'streams': streams,
        }
        rover_video = status.get('video') or {}
        status['video'] = {stream: self.video_report(stream, rover_video.get(stream) if current else None)
                           for stream in protocol.VIDEO}
        return status

    def answer(self, browser, kind, request, reason='', **more):
        """An answer this program gives itself, in the rover's form."""
        document = dict(more, t=kind, id=request.get('id') if isinstance(request, dict) else None, ok=not reason,
                        reason=reason)
        self.sequence += 1
        stream = 'pong' if kind == 'ping' and not reason else 'reply'
        browser.put(stream, protocol.pack_json(stream, self.sequence, time.time(), document), every=True)

    def on_request(self, browser, text):
        """What a browser asks: answered here when it is about this program, else passed on to the rover."""
        try:
            kind, request = protocol.parse_request(text)
        except protocol.BadRequest as exc:
            self.answer(browser, 'unreadable', protocol.readable_part(text), str(exc))
            return
        if kind == 'ping':
            self.answer(browser, kind, request, time=round(time.time(), 3))
        elif kind == 'streams':
            wanted = request.get('set')
            if (self.rover_status or {}).get('read_only'):
                self.answer(browser, kind, request, 'read-only: the rover is in AUTONOMOUS mode')
            elif not isinstance(wanted, dict) or not wanted or any(
                    name not in protocol.SWITCHABLE or not isinstance(on, bool) for name, on in wanted.items()):
                self.answer(browser, kind, request, 'streams: "set" names streams and says true or false for each')
            else:
                for name, on in wanted.items():
                    if on and not browser.on[name]:         # switched on: what the rover sent once goes out again
                        if name in self.kept:
                            browser.put(name, self.kept[name])
                        if name == 'photo':
                            for frame in self.photos.values():
                                browser.put(name, frame, every=True)
                    browser.on[name] = on
                self.answer(browser, kind, request)
                self.send_wanted()
        elif not self.tell_rover(dict(request, **{'from': browser.name})):
            self.answer(browser, kind, request, 'no link to the rover: %s' % self.link_text)

    def send_wanted(self, again=False):
        """Tell the rover which streams the browsers want, and on which UDP port each camera is listened for.
        Said again every second: the rover forgets a base station that falls silent."""
        streams = sorted({name for browser in self.browsers for name, on in browser.on.items() if on})
        video = {stream: self.receivers[stream].port for stream in streams if stream in self.receivers}
        wanted = {'t': 'want', 'streams': streams, 'video': video}
        if again or wanted != self.wanted_sent:
            if self.tell_rover(wanted):
                self.wanted_sent = wanted

    async def serve_browser(self, websocket):
        await websocket.accept()
        client = websocket.client
        self.counter += 1
        name = '%s@%s:%s#%d' % (socket.gethostname(), client.host if client else '?', client.port if client else '?',
                                self.counter)
        browser = Browser(websocket, name)
        self.browsers.add(browser)
        log.info('browser %s connected (%d now)' % (name, len(self.browsers)))
        self.greet(browser)
        for stream, frame in self.kept.items():
            if browser.on.get(stream):
                browser.put(stream, frame)
        if browser.on.get('photo'):
            for frame in self.photos.values():
                browser.put('photo', frame, every=True)
        self.send_wanted()
        tasks = [asyncio.ensure_future(self.receive_from(browser)), asyncio.ensure_future(self.send_to(browser))]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.browsers.discard(browser)
            self.tell_rover({'t': 'gone', 'from': name})        # what it drove is stopped on the rover
            self.send_wanted()
            log.info('browser %s gone (%d left)' % (name, len(self.browsers)))
            try:
                await websocket.close()
            except Exception:           # noqa: B902 it is closed already when the browser went first
                pass

    async def receive_from(self, browser):
        while True:
            message = await browser.websocket.receive()
            browser.heard = time.monotonic()
            if message['type'] == 'websocket.disconnect':
                return
            if message.get('text') is not None:
                self.on_request(browser, message['text'])

    async def send_to(self, browser):
        """Send a browser what waits for it: answers first, then of each stream the newest frame."""
        while time.monotonic() - browser.heard < BROWSER_SILENT_S:
            while browser.urgent or browser.waiting:
                if browser.urgent:
                    stream, frame = browser.urgent.popleft()
                else:
                    stream = next(iter(browser.waiting))
                    frame = browser.waiting.pop(stream)
                await browser.websocket.send_bytes(frame)
                browser.rates.setdefault(stream, gst.Rate()).add(len(frame))
            try:
                await asyncio.wait_for(browser.wake.wait(), 1.0)
            except asyncio.TimeoutError:
                pass
            browser.wake.clear()

    # =================================================================================================
    # the timers
    # =================================================================================================

    async def every_half(self):
        """Twice a second: the status to every browser, a ping to the rover, the video receivers looked after."""
        ticks = 0
        while True:
            ticks += 1
            for browser in self.browsers:
                self.sequence += 1
                browser.put('status', protocol.pack_json('status', self.sequence, time.time(),
                                                         self.status_for(browser)))
            self.ping_id += 1
            if self.tell_rover({'t': 'ping', 'id': self.ping_id}):
                self.pings[self.ping_id] = time.monotonic()
                for old in [number for number in self.pings if number < self.ping_id - 20]:
                    del self.pings[old]
            if ticks % 2 == 0:
                self.send_wanted(again=True)
            self.tend_video()
            if ticks % 20 == 0:
                self.log_summary()
            await asyncio.sleep(0.5)

    def log_summary(self):
        """Every ten seconds: one line that says what this program is doing."""
        now = time.monotonic()
        if self.writer is not None:
            link = 'rover %s connected, round trip %s, telemetry %.0f kbit/s' % (
                self.options.rover, '%.0f ms' % self.rtt_ms if self.rtt_ms is not None else 'not measured yet',
                self.rate.read(now)[1] / 1e3)
        else:
            link = 'NO LINK TO THE ROVER (%s)' % self.link_text
        video = ['%s %.1f pictures/s%s' % (r.stream, r.rate.read(now)[0], ' (%s)' % r.text if r.text else '')
                 for r in self.receivers.values() if r.program is not None]
        log.info('%s | video: %s | browsers: %d' % (link, '; '.join(video) or 'none looked at', len(self.browsers)))

    def close(self):
        for receiver in self.receivers.values():
            if receiver.program is not None:
                receiver.program.stop()
                receiver.program = None

    # =================================================================================================
    # downloads: fetched from the rover's file port (rover_files.py) and handed to the browser
    # =================================================================================================

    def fetch(self, path, query):
        """Open a download on the rover. Runs in a worker thread. (open response, None) or (None, why not)."""
        url = 'http://%s:%d/api/%s%s' % (self.options.rover, self.options.rover_port + 1, path,
                                         '?' + query if query else '')
        try:
            return urllib.request.urlopen(url, timeout=10.0), None
        except urllib.error.HTTPError as exc:
            return None, (exc.code, exc.read().decode('utf-8', 'replace'))
        except (OSError, urllib.error.URLError) as exc:
            return None, (502, 'the rover\'s files cannot be reached (%s): %s\n' % (url, exc))


class Fresh(StaticFiles):
    """Static files the browser asks about every time, so a new build of the page is seen at once."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers['Cache-Control'] = 'no-cache'
        return response


def application(base, web_root):
    """The web application around a Base."""
    app = FastAPI(title='rover_dashboard', docs_url=None, redoc_url=None, openapi_url=None)

    @app.on_event('startup')
    async def start():
        base.loop = asyncio.get_event_loop()
        asyncio.ensure_future(base.rover_link())
        asyncio.ensure_future(base.every_half())

    @app.on_event('shutdown')
    async def stop():
        base.close()

    @app.websocket('/ws')
    async def socket_route(websocket: WebSocket):
        await base.serve_browser(websocket)

    @app.get('/api/{path:path}')
    async def download(path: str, request: Request):
        loop = asyncio.get_event_loop()
        response, problem = await loop.run_in_executor(None, base.fetch, path, request.url.query)
        if response is None:
            return PlainTextResponse(problem[1], status_code=problem[0])

        async def pieces():
            try:
                while True:
                    data = await loop.run_in_executor(None, response.read, 1 << 16)
                    if not data:
                        return
                    yield data
            finally:
                response.close()
        headers = {name: response.headers[name] for name in ('Content-Disposition', 'Content-Length', 'Cache-Control')
                   if response.headers.get(name)}
        return StreamingResponse(pieces(), media_type=response.headers.get('Content-Type', 'application/octet-stream'),
                                 headers=headers)

    if os.path.isfile(os.path.join(web_root, 'index.html')):
        app.mount('/', Fresh(directory=web_root, html=True), name='frontend')
    else:
        @app.get('/')
        async def not_built():
            return PlainTextResponse('The base station runs, but the page is not built: no index.html in %s.\n'
                                     'See the README of rover_dashboard.\n' % web_root, status_code=503)
    return app


class Server(uvicorn.Server):
    """uvicorn, except for what a second Ctrl-C does while it stops. uvicorn would stop at once, skip the clean
    stop and print a traceback; a launch without a terminal sends two. Here the clean stop goes on, and only a
    third Ctrl-C stops at once."""
    stops = 0

    def handle_exit(self, sig, frame):
        self.stops += 1
        self.should_exit = True
        if self.stops >= 3:
            self.force_exit = True


def parse(arguments):
    parser = argparse.ArgumentParser(description='The base station\'s half of the dashboard.')
    parser.add_argument('--rover', default='192.168.50.147', help='address of the rover (default %(default)s)')
    parser.add_argument('--rover-port', type=int, default=5500, help='the rover\'s link port (its link.port)')
    parser.add_argument('--host', default='0.0.0.0', help='address the web page is served on')
    parser.add_argument('--port', type=int, default=8080, help='port of the web page')
    parser.add_argument('--video-port', type=int, default=5600,
                        help='first of the %d UDP ports the rover\'s video is received on' % len(protocol.VIDEO))
    parser.add_argument('--jpeg-quality', type=int, default=85, help='quality of the pictures handed to the browser')
    parser.add_argument('--web-root', default='', help='folder of the built page (default: the package\'s web/)')
    parser.add_argument('--title', default='VYOMI', help='name at the top of the page until the rover says its own')
    return parser.parse_args(arguments)


def main(arguments=None):
    arguments = sys.argv[1:] if arguments is None else arguments
    if '--ros-args' in arguments:               # started by ros2 launch: what follows is not for this program
        arguments = arguments[:arguments.index('--ros-args')]
    options = parse(arguments)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(name)s] %(levelname)s: %(message)s',
                        datefmt='%H:%M:%S')
    if not gst.GST_LAUNCH:
        log.error('NO VIDEO: gst-launch-1.0 is not installed. ' + gst.INSTALL)
    web_root = os.path.expanduser(options.web_root) if options.web_root else packaged('web')
    base = Base(options)
    app = application(base, web_root)
    log.info('the base station\'s half of the dashboard, version %s. Rover: %s:%d. Video on UDP ports %d to %d.'
             % (VERSION, options.rover, options.rover_port, options.video_port,
                options.video_port + len(protocol.VIDEO) - 1))
    log.info('OPEN  http://127.0.0.1:%d  in a browser on this computer (page from %s)' % (options.port, web_root))
    # wsproto carries the WebSocket: uvicorn would take the `websockets` package if it finds one, and the one of
    # Ubuntu 22.04 (9.1) does not work with its Python 3.10
    server = Server(uvicorn.Config(app, host=options.host, port=options.port, ws='wsproto', log_level='warning',
                                   access_log=False))
    try:
        server.run()
    finally:
        base.close()


if __name__ == '__main__':
    main()
