"""What crosses the radio link: the frames the backend sends to the browser and the requests it takes back.

Backend to browser: binary WebSocket frames, one item of one stream each.

    byte  0      version (1)
    byte  1      stream number, see STREAMS
    byte  2      kind of the payload, one of the KIND_ constants
    byte  3      not used (0)
    bytes 4-7    sequence number of the item within its stream, uint32, little endian
    bytes 8-15   time stamp of the data in seconds, float64 (ROS time of the measurement; 0 = none)
    bytes 16-17  length of the description that follows, uint16
    ...          description: JSON object, UTF-8 (what a decoder needs: sizes, scale, frame)
    ...          payload

Browser to backend: one JSON object per text frame, with the type of the request in "t". Every one is
written to the audit trail before anything else is done with it.

No ROS imports.
"""
import json
import struct

VERSION = 1
HEADER = struct.Struct('<BBBBIdH')

KIND_JSON = 0           # payload: one JSON document, UTF-8
KIND_JPEG = 1           # payload: a JPEG picture
KIND_PNG = 2            # payload: a PNG picture; for grids one byte per cell, see encoders.grid_png
KIND_POINTS = 4         # payload: int16 little endian x, y, z in units of the description's scale_m
# (3 carried the lidar's ranges, and the numbers 7 and 10 the fused obstacles and the scan: retired with the
# lidar on 2026-12-10, and not given to anything else, so that an older page cannot mistake a new stream)

# name: (number, kind, group). The group orders the streams when the budget is short: 0 goes first.
STREAMS = {
    'hello': (0, KIND_JSON, 0),             # once per connection: what the backend is and offers
    'pong': (1, KIND_JSON, 0),              # answer to a ping
    'reply': (2, KIND_JSON, 0),             # answer to any other request: accepted or rejected, and why
    'status': (3, KIND_JSON, 0),            # overview: components, topics, link, mode, settings
    'diagnostics': (4, KIND_JSON, 1),       # /diagnostics of every node, transforms, computer
    'poses': (5, KIND_JSON, 1),             # where the rover is in the fixed frames, where the camera sits
    'objects': (6, KIND_JSON, 1),           # object map, delivery markers, current sightings
    'obstacles': (8, KIND_JSON, 1),         # the depth camera's obstacles (raised, drops) and the no-go cells
    'costmap': (9, KIND_JSON, 2),           # local costmap, run-length coded
    'terrain_grid': (11, KIND_PNG, 2),      # terrain grid of the depth camera
    'photo': (12, KIND_JPEG, 2),            # small copy of the best photograph of one mission object
    'detections': (13, KIND_JPEG, 3),       # colour picture with the detections drawn in
    'rgb': (14, KIND_JPEG, 3),              # colour picture
    'depth': (15, KIND_JPEG, 3),            # depth picture in false colours
    'cloud': (16, KIND_POINTS, 3),          # one thinned-out point cloud, on request
    'drive': (17, KIND_JSON, 0),            # driving: what the Teensy reports, what the keys ask, armed or not
    'drive_video': (18, KIND_JPEG, 3),      # the drive camera, its own JPEG pictures when they fit
    'gps': (19, KIND_JSON, 1),              # GNSS fix, track and targets, for the map
    'science': (20, KIND_JSON, 1),          # ABEx: the science kit's readings and the expedition's records
    'd455_video': (21, KIND_JPEG, 3),       # CAMERA page: the D455's colour camera at its own size
    'cam3': (22, KIND_JPEG, 3),             # CAMERA page: further USB cameras, their own JPEG pictures
    'cam4': (23, KIND_JPEG, 3),
    'cam5': (24, KIND_JPEG, 3),
    'cam6': (25, KIND_JPEG, 3),
    'cameras': (26, KIND_JSON, 1),          # CAMERA page: the cameras, their recordings and photos on the rover
    'mapping': (27, KIND_JSON, 1),          # MAPPING page: odometry, the map's path, what is known of the maps
    'map_grid': (28, KIND_PNG, 2),          # the occupancy grid of the map (RTAB-Map)
    'global_costmap': (29, KIND_PNG, 2),    # global costmap
    'map_cloud': (30, KIND_POINTS, 3),      # the 3D map (RTAB-Map's cloud), thinned out
    'manipulator': (31, KIND_JSON, 0),      # ARM page: the robot arm's joints, enabled or not, who moves it
}
NUMBER = {name: entry[0] for name, entry in STREAMS.items()}
NAME = {entry[0]: name for name, entry in STREAMS.items()}
GROUP = {name: entry[2] for name, entry in STREAMS.items()}

# Streams a browser can switch on and off for its own connection.
SWITCHABLE = ('diagnostics', 'poses', 'objects', 'obstacles', 'costmap', 'terrain_grid', 'photo', 'detections',
              'rgb', 'depth', 'drive', 'drive_video', 'gps', 'science', 'd455_video', 'cam3', 'cam4', 'cam5', 'cam6',
              'cameras', 'mapping', 'map_grid', 'global_costmap', 'map_cloud', 'manipulator')

# "arm" arms the Teensy (the wheel motors); the robot arm's requests are "manipulator"
REQUESTS = ('ping', 'streams', 'setting', 'parameter', 'mode', 'cloud', 'drive', 'arm', 'speed', 'science',
            'camera', 'manipulator')
MAX_REQUEST = 4096              # characters; a longer request is refused unread


class BadRequest(Exception):
    pass


def pack(stream, sequence, stamp, description=None, payload=b''):
    """One frame of the stream with that name."""
    number, kind, _ = STREAMS[stream]
    text = json.dumps(description, separators=(',', ':')).encode() if description else b''
    return HEADER.pack(VERSION, number, kind, 0, sequence & 0xffffffff, float(stamp), len(text)) + text + payload


def pack_json(stream, sequence, stamp, document):
    return pack(stream, sequence, stamp, None, json.dumps(document, separators=(',', ':'),
                                                          allow_nan=False).encode())


def unpack(frame):
    """A frame taken apart again: for tests and for clients written in Python."""
    version, number, kind, _, sequence, stamp, length = HEADER.unpack_from(frame)
    if version != VERSION:
        raise ValueError('frame of version %d, this is version %d' % (version, VERSION))
    start = HEADER.size
    description = json.loads(frame[start:start + length]) if length else {}
    payload = bytes(frame[start + length:])
    return {'stream': NAME.get(number, str(number)), 'kind': kind, 'sequence': sequence, 'stamp': stamp,
            'description': description, 'payload': json.loads(payload) if kind == KIND_JSON else payload}


def parse_request(text):
    """(type, request) of one text frame from the browser. BadRequest says why it cannot be used."""
    if len(text) > MAX_REQUEST:
        raise BadRequest('longer than %d characters' % MAX_REQUEST)
    try:
        request = json.loads(text)
    except ValueError:
        raise BadRequest('not JSON')
    if not isinstance(request, dict) or not isinstance(request.get('t'), str):
        raise BadRequest('no request type')
    if request['t'] not in REQUESTS:
        raise BadRequest('unknown request type "%s"' % request['t'][:40])
    return request['t'], request


def clean(value, digits=3):
    """The number as JSON can carry it: rounded, and None in place of NaN and infinity."""
    value = float(value)
    return round(value, digits) if value == value and abs(value) != float('inf') else None
