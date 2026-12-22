"""What travels between the rover, the base station and the browser.

Three hops, two formats:

    rover (rover_node.py)  --TCP-->  base station (base_server.py)  --WebSocket-->  browser

FRAMES go towards the browser: one item of one stream each (a JSON document, a JPEG, a PNG, points).

    byte  0      version (1)
    byte  1      stream number, see STREAMS
    byte  2      kind of the payload, one of the KIND_ constants
    byte  3      not used (0)
    bytes 4-7    sequence number of the item within its stream, uint32, little endian
    bytes 8-15   time stamp of the data in seconds, float64 (0 = none)
    bytes 16-17  length of the description that follows, uint16
    ...          description: JSON object, UTF-8 (what a decoder needs: sizes, scale, frame)
    ...          payload

On the WebSocket a frame is one binary message. On the TCP link each frame has its length in front of it
(4 bytes, big endian): see send_frame() and FrameReader.

REQUESTS go towards the rover: one JSON object each, with its type in "t". On the WebSocket a request is one
text message; on the TCP link it is one line.

The video does not travel in frames: it is H.264 in RTP over UDP, straight from GStreamer on the rover to
GStreamer on the base station (gst.py). The base station turns it into JPEG frames for the browser.

No ROS imports.
"""
import errno
import json
import socket
import struct

VERSION = 1
HEADER = struct.Struct('<BBBBIdH')
LENGTH = struct.Struct('>I')
MAX_FRAME = 32 << 20            # bytes; a longer frame on the link means the two ends lost step

KIND_JSON = 0           # payload: one JSON document, UTF-8
KIND_JPEG = 1           # payload: a JPEG picture
KIND_PNG = 2            # payload: a PNG picture; for grids one byte per cell, see encoders.grid_png
KIND_POINTS = 4         # payload: int16 little endian x, y, z in units of the description's scale_m
# (kind 3 and the stream numbers 7 and 10 belonged to the lidar, retired on 2026-12-10; they stay unused so
# that an older page cannot mistake a new stream for them)

# name: (number, kind)
STREAMS = {
    'hello': (0, KIND_JSON),            # once per connection: what the other end is and offers
    'pong': (1, KIND_JSON),             # answer to a ping
    'reply': (2, KIND_JSON),            # answer to any other request: accepted or rejected, and why
    'status': (3, KIND_JSON),           # overview: components, topics, link, mode, settings, video
    'diagnostics': (4, KIND_JSON),      # /diagnostics of every node, the rover's computer
    'poses': (5, KIND_JSON),            # where the rover is in the fixed frames, where the camera sits
    'objects': (6, KIND_JSON),          # object map, delivery markers, current sightings
    'obstacles': (8, KIND_JSON),        # the depth camera's obstacles (raised, drops) and the no-go cells
    'costmap': (9, KIND_JSON),          # local costmap, run-length coded
    'terrain_grid': (11, KIND_PNG),     # terrain grid of the depth camera
    'photo': (12, KIND_JPEG),           # small copy of the best photograph of one mission object
    'detections': (13, KIND_JPEG),      # colour picture with the detections drawn in
    'rgb': (14, KIND_JPEG),             # colour picture of the D455, small
    'depth': (15, KIND_JPEG),           # depth picture in false colours
    'cloud': (16, KIND_POINTS),         # one thinned-out point cloud, on request
    'drive': (17, KIND_JSON),           # driving: what the Teensy reports, what the keys ask, armed or not
    'drive_video': (18, KIND_JPEG),     # VIDEO: the drive camera
    'gps': (19, KIND_JSON),             # GNSS fix, track and targets, for the map
    'science': (20, KIND_JSON),         # ABEx: the science kit's readings and the expedition's records
    'd455_video': (21, KIND_JPEG),      # VIDEO: the D455's colour camera
    'cam3': (22, KIND_JPEG),            # VIDEO: further USB cameras
    'cam4': (23, KIND_JPEG),
    'cam5': (24, KIND_JPEG),
    'cam6': (25, KIND_JPEG),
    'cameras': (26, KIND_JSON),         # CAMERA page: the cameras, their recordings and photos on the rover
    'mapping': (27, KIND_JSON),         # MAPPING page: odometry, the map's path, what is known of the maps
    'map_grid': (28, KIND_PNG),         # the occupancy grid of the map (RTAB-Map)
    'global_costmap': (29, KIND_PNG),   # global costmap
    'map_cloud': (30, KIND_POINTS),     # the 3D map (RTAB-Map's cloud), thinned out
    'manipulator': (31, KIND_JSON),     # ARM page: the robot arm's joints, enabled or not, who moves it
}
NUMBER = {name: entry[0] for name, entry in STREAMS.items()}
NAME = {entry[0]: name for name, entry in STREAMS.items()}

# The video streams. On the rover each is one GStreamer program that sends H.264 over UDP; on the base
# station one GStreamer program per stream receives it and hands JPEG pictures to the browsers.
VIDEO = ('drive_video', 'd455_video', 'cam3', 'cam4', 'cam5', 'cam6')

# Streams a browser can switch on and off for itself.
SWITCHABLE = ('diagnostics', 'poses', 'objects', 'obstacles', 'costmap', 'terrain_grid', 'photo', 'detections',
              'rgb', 'depth', 'drive', 'drive_video', 'gps', 'science', 'd455_video', 'cam3', 'cam4', 'cam5', 'cam6',
              'cameras', 'mapping', 'map_grid', 'global_costmap', 'map_cloud', 'manipulator')

# What a browser may ask. "arm" arms the Teensy (the wheel motors); the robot arm's requests are "manipulator".
REQUESTS = ('ping', 'streams', 'setting', 'parameter', 'mode', 'cloud', 'drive', 'arm', 'speed', 'science',
            'camera', 'manipulator')
# What only the base station says to the rover: which streams it wants, and that a browser has gone.
LINK_REQUESTS = ('want', 'gone')
MAX_REQUEST = 4096              # characters; a longer request is refused unread


class BadRequest(Exception):
    pass


# ---- frames ----------------------------------------------------------------------------------------------

def pack(stream, sequence, stamp, description=None, payload=b''):
    """One frame of the stream with that name."""
    number, kind = STREAMS[stream]
    text = json.dumps(description, separators=(',', ':')).encode() if description else b''
    return HEADER.pack(VERSION, number, kind, 0, sequence & 0xffffffff, float(stamp), len(text)) + text + payload


def pack_json(stream, sequence, stamp, document):
    return pack(stream, sequence, stamp, None, json.dumps(document, separators=(',', ':'),
                                                          allow_nan=False).encode())


def stream_of(frame):
    """The name of the stream a frame belongs to, read from its header only."""
    return NAME.get(frame[1], 'stream %d' % frame[1])


def unpack(frame):
    """A frame taken apart again."""
    version, number, kind, _, sequence, stamp, length = HEADER.unpack_from(frame)
    if version != VERSION:
        raise ValueError('frame of version %d, this is version %d' % (version, VERSION))
    start = HEADER.size
    description = json.loads(frame[start:start + length]) if length else {}
    payload = bytes(frame[start + length:])
    return {'stream': NAME.get(number, str(number)), 'kind': kind, 'sequence': sequence, 'stamp': stamp,
            'description': description, 'payload': json.loads(payload) if kind == KIND_JSON else payload}


# ---- the TCP link between rover and base station -----------------------------------------------------------

def send_frame(sock, frame):
    """Write one frame to the link. Blocks while the link is slower than what is sent."""
    sock.sendall(LENGTH.pack(len(frame)) + frame)


class FrameReader:
    """Cuts the bytes that arrive on the link back into frames: feed(bytes) returns the frames that are whole."""

    def __init__(self):
        self.pending = b''

    def feed(self, data):
        self.pending += data
        frames = []
        while len(self.pending) >= LENGTH.size:
            size = LENGTH.unpack_from(self.pending)[0]
            if size > MAX_FRAME or size < HEADER.size:
                raise ValueError('a frame of %d bytes: this is not the rover link, or the two ends lost step' % size)
            if len(self.pending) < LENGTH.size + size:
                break
            frames.append(self.pending[LENGTH.size:LENGTH.size + size])
            self.pending = self.pending[LENGTH.size + size:]
        return frames


def request_line(request):
    """A request as one line for the link."""
    return (json.dumps(request, separators=(',', ':')) + '\n').encode()


def why_not_connected(exc, host, port):
    """A failed connection to the rover in words that say what to look at."""
    number = getattr(exc, 'errno', None)
    if isinstance(exc, ConnectionRefusedError):
        return ('the rover (%s) answers, but nothing listens on port %d: start the rover\'s half there '
                '(ros2 launch rover_dashboard rover.launch.py)' % (host, port))
    unreachable = (errno.EHOSTUNREACH, errno.ENETUNREACH, errno.ETIMEDOUT)
    if isinstance(exc, TimeoutError) or type(exc).__name__ == 'TimeoutError' or number in unreachable:
        return ('no answer from %s: is the rover switched on, the antenna link up, the address right? '
                'Try:  ping %s' % (host, host))
    if isinstance(exc, socket.gaierror):
        return 'the name "%s" is not known: give the rover\'s address with --rover' % host
    return '%s: %s' % (type(exc).__name__, exc)


# ---- requests --------------------------------------------------------------------------------------------

def parse_request(text, allowed=REQUESTS):
    """(type, request) of one request. BadRequest says why it cannot be used."""
    if len(text) > MAX_REQUEST:
        raise BadRequest('longer than %d characters' % MAX_REQUEST)
    try:
        request = json.loads(text)
    except ValueError:
        raise BadRequest('not JSON')
    if not isinstance(request, dict) or not isinstance(request.get('t'), str):
        raise BadRequest('no request type')
    if request['t'] not in allowed:
        raise BadRequest('unknown request type "%s"' % request['t'][:40])
    return request['t'], request


def readable_part(text):
    """What can be read of a request that parse_request() refused: its JSON object if it is one, else {}. The
    answer can then still carry the request's id, and go to the browser that asked."""
    try:
        request = json.loads(text[:MAX_REQUEST])
    except ValueError:
        return {}
    return request if isinstance(request, dict) else {}


def clean(value, digits=3):
    """The number as JSON can carry it: rounded, and None in place of NaN and infinity."""
    value = float(value)
    return round(value, digits) if value == value and abs(value) != float('inf') else None
