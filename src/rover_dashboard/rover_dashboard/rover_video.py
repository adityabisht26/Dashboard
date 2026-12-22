"""The rover's cameras: one GStreamer program per camera that is looked at (gst.py has the pipelines).

rover_node.py calls tick(node) twice a second from the ROS thread. For each camera it decides whether its
program has to run, with which settings and to where, and starts, stops or restarts it. What a camera is doing
is in plain attributes of its Camera, which go to the page as they are (DIAGNOSTICS, VIDEO).

`node` is the RoverNode: node.cameras {stream: Camera}, node.links the base stations, node.cfg the settings,
node.recorder the recordings and photos, node.keep_on {stream: time until which it stays on}.
"""
import threading
import time

import cv2
from sensor_msgs.msg import CompressedImage, Image

from rover_dashboard import config, encoders, gst
from rover_dashboard.values import NEWEST

KEEP_ON_S = 10.0                # a camera asked for a photo stays on this long
WORKED_S = 5.0                  # a program that ran this long had a pipeline that works on this computer
NOWHERE = ('127.0.0.1', 9)      # where a camera's video goes while it is only recorded


class Camera:
    """One video stream: where its pictures come from, and the GStreamer program that sends them while the
    base station looks at it. All of it is plain attributes, shown on the DIAGNOSTICS page as they are."""

    def __init__(self, stream, source, name):
        self.stream = stream
        self.source = source                    # '/dev/video0', 'raw:/dev/video0', 'test', 'topic:/name' or ''
        self.name = name                        # the camera's own name
        self.program = None                     # gst.GstProgram while it runs
        self.encoder = ''                       # the encoder of that program
        self.failed = {}                        # encoder: why it did not work here
        self.target = None                      # (host, port) the video goes to
        self.settings = None                    # (height, pictures per second, kbit/s) it was started with
        self.retry_at = 0.0                     # not started again before this time
        self.state = 'off' if source else 'no camera'
        self.text = '' if source else 'no camera for this tile'
        self.jpeg = None                        # (number, JPEG bytes, time) of its newest picture
        self.size = None                        # (width, height) of its pictures
        self.rate = gst.Rate()                  # pictures per second the camera gives
        # for a source that is a ROS topic
        self.subscription = None
        self.raw = None                         # the newest message not yet handed to the feeder thread
        self.wake = threading.Event()

    def report(self):
        fps = self.rate.read()[0]
        return {'state': self.state, 'text': self.text, 'source': self.source, 'name': self.name,
                'encoder': self.encoder if self.program else '', 'camera_fps': round(fps, 1),
                'camera_size': list(self.size) if self.size else None,
                'height': self.settings[0] if self.settings else None,
                'fps': self.settings[1] if self.settings else None,
                'kbps': self.settings[2] if self.settings else None,
                'to': '%s:%d' % self.target if self.target and self.target != NOWHERE else '',
                'command': self.program.command if self.program else '',
                'tried': dict(self.failed)}


def settings_of(node, stream):
    """(height, pictures per second, kbit/s) a camera's video is sent with."""
    cfg = node.cfg
    if stream == 'drive_video':
        return int(cfg['drive_video.height']), int(cfg['rate.drive_video']), int(cfg['drive_video.kbps'])
    return int(cfg['cameras.height']), int(cfg['cameras.fps']), int(cfg['cameras.kbps'])


def target_of(node, stream, now):
    """(host, port) the video of a camera goes to: the base station that wants it (the one that connected
    last). NOWHERE while it is only recorded or photographed. None when nobody needs it."""
    for link in reversed(list(node.links)):
        if link.wants(stream, now) and stream in link.video_ports:
            return link.host, link.video_ports[stream]
    if stream in node.recorder.recording() or node.keep_on.get(stream, 0.0) > now:
        return NOWHERE
    return None


def tick(node):
    """Twice a second, in the ROS thread: every camera's program is started, stopped or started again as what
    is wanted of it has changed, and what it is doing is written into its Camera."""
    now = time.monotonic()
    for camera in node.cameras.values():
        if not camera.source:
            continue
        target, settings = target_of(node, camera.stream, now), settings_of(node, camera.stream)
        topic = camera.source[6:] if camera.source.startswith('topic:') else ''
        if topic:                       # its pictures come from a ROS topic: read while it is needed
            if target is not None and camera.subscription is None:
                kind = CompressedImage if topic.endswith('/compressed') else Image
                camera.subscription = node.create_subscription(
                    kind, topic, lambda m, camera=camera: on_message(camera, m), NEWEST)
            elif target is None and camera.subscription is not None:
                node.destroy_subscription(camera.subscription)
                camera.subscription = None
        program = camera.program
        if target is None:              # nobody looks at it, nothing records it
            stop(node, camera, 'off', '')
        elif program is not None:
            if (target, settings) != (camera.target, camera.settings):
                stop(node, camera, 'starting', 'started again: where it goes or how it is sent changed')
            elif not program.running:
                error = program.error()
                worked = program.age() > WORKED_S
                if not worked:          # it ended at once: this encoder does not work here, the next one is tried
                    camera.failed[camera.encoder] = error
                node.log.error('video %s: gst-launch-1.0 with the encoder "%s" ended%s: %s' % (
                    camera.stream, camera.encoder, '' if worked else ' at once', error))
                stop(node, camera, 'failed', error)
                camera.retry_at = now + (2.0 if worked else 0.0)
            elif not topic and program.pictures == 0 and program.age() > WORKED_S:
                node.log.error('video %s: the camera %s gives no picture' % (camera.stream, camera.source))
                stop(node, camera, 'failed', 'the camera gives no picture')
                camera.retry_at = now + 2.0
            elif program.pictures > 0 or topic:
                camera.state = 'on'
                camera.text = '%s, %d x %d from the camera at %.0f pictures/s, sent at %dp %d kbit/s' % (
                    camera.encoder, camera.size[0], camera.size[1], camera.rate.read(now)[0], settings[0],
                    settings[2]) if camera.size else camera.encoder
        if camera.program is None and target is not None and now >= camera.retry_at:
            start(node, camera, target, settings, topic, now)


def start(node, camera, target, settings, topic, now):
    height, fps, kbps = settings
    encoder = next((name for name in node.encoders if name not in camera.failed), None)
    if encoder is None:                 # every encoder failed: say so, and try them all again in a while
        camera.state = 'failed'
        camera.text = 'no H.264 pipeline works for this camera: ' + '; '.join(
            '%s: %s' % entry for entry in camera.failed.items()) if camera.failed else \
            'GStreamer has no H.264 encoder here: ' + gst.INSTALL
        camera.failed = {}
        camera.retry_at = now + 10.0
        return
    key_s = node.cfg['video.keyframe_s']
    if topic:
        if camera.size is None:         # the size of its pictures is not known before the first one
            camera.state, camera.text = 'waiting', 'no picture yet on the topic %s' % topic
            return
        words = gst.stdin_pipeline(camera.size[0], camera.size[1], fps, encoder, height, kbps, key_s, *target)
        take = None                     # its pictures are here already: feed_topic() has them
    else:
        width, height_asked, camera_fps = config.camera_mode(node.cfg, camera.stream)
        words = gst.camera_pipeline(camera.source, width, height_asked, camera_fps, encoder, height, fps, kbps,
                                    key_s, *target)

        def take(data):                 # every JPEG picture the camera makes, from the program's thread
            on_jpeg(node, camera, data)
    try:
        camera.program = gst.GstProgram(camera.stream, words, take, stdin=bool(topic), log=node.log)
    except OSError as exc:
        camera.state, camera.text, camera.retry_at = 'failed', str(exc), now + 10.0
        return
    camera.encoder, camera.target, camera.settings = encoder, target, settings
    camera.state, camera.text = 'starting', encoder


def stop(node, camera, state, text):
    if camera.program is not None:
        if not node.running:            # the node is closing: ROS takes no more log lines
            camera.program.log = None
        camera.program.stop()
        camera.program = None
    camera.state, camera.text = state, text


def on_jpeg(node, camera, data):
    """A JPEG picture of a camera, as the camera made it. Thread of its GStreamer program."""
    now = time.monotonic()
    if camera.size is None:
        camera.size = encoders.jpeg_size(data)
    camera.jpeg = ((camera.jpeg[0] if camera.jpeg else 0) + 1, data, now)
    camera.rate.add(len(data), now)
    node.recorder.on_jpeg(camera.stream, data, now)


def on_message(camera, message):
    """A picture of a camera whose source is a ROS topic. ROS thread: only put aside for its feeder thread."""
    camera.raw = message
    camera.wake.set()


def feed_topic(node, camera):
    """Thread of a camera whose pictures come from a ROS topic: makes a JPEG of the newest (a compressed
    topic's pictures are JPEG already) and writes it to its GStreamer program. A picture that arrives while
    one is being written is skipped: only the newest waits."""
    while node.running:
        camera.wake.wait(0.5)
        camera.wake.clear()
        message, camera.raw = camera.raw, None
        if message is None:
            continue
        try:
            if isinstance(message, CompressedImage):
                data = bytes(message.data)
            else:
                image = encoders.picture(message.height, message.width, message.encoding, message.step,
                                         message.data)
                done, encoded = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY,
                                                             int(node.cfg['camera.topic_quality'])])
                data = encoded.tobytes() if done else b''
            size = encoders.jpeg_size(data)
            if size is None:
                raise ValueError('not a JPEG picture')
        except ValueError as exc:
            if camera.text != str(exc):
                node.log.error('video %s: a picture of %s cannot be used: %s' % (camera.stream, camera.source,
                                                                                 exc))
            camera.state, camera.text = 'failed', str(exc)
            continue
        if size != camera.size and camera.program is not None:      # the topic changed its picture size
            camera.settings = None                                  # tick() starts the program again
        camera.size = size
        on_jpeg(node, camera, data)
        program = camera.program
        if program is not None and program.running:
            program.write(data)


def sources(node):
    """What the CAMERA page says of each tile's camera."""
    known = {}
    for stream, camera in node.cameras.items():
        fps = camera.rate.read()[0]
        known[stream] = {'name': camera.name, 'device': camera.source, 'text': '%s%s' % (
            camera.state.upper(), ': ' + camera.text if camera.text else ''),
            'level': 2 if camera.state == 'failed' else 0,
            'topic': camera.source[6:] if camera.source.startswith('topic:') else '',
            'hz': round(fps, 1) if camera.state == 'on' else None}
    return known


def newest_jpeg(node, stream):
    """(JPEG bytes, age in s) of the newest picture of a camera, or (None, None). The camera is switched
    on for a while, so that a photo asked for again finds a picture."""
    node.keep_on[stream] = time.monotonic() + KEEP_ON_S
    newest = node.cameras[stream].jpeg
    if newest is None:
        return None, None
    return newest[1], time.monotonic() - newest[2]
