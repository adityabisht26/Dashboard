"""The rover's settings: config/rover.yaml, with the lines of a file of your own laid over it.

A setting is a name and a value, e.g. cfg['drive_video.kbps']. The file that comes with the package holds
every name with its default and its meaning; there is no second list of defaults in the code.

SETTINGS are the few a browser may change while the rover runs, with their limits.

No ROS imports.
"""
import os

import yaml

from rover_dashboard import command_gate, depth_picture, gps, manipulator, protocol, science
from rover_dashboard.files import packaged

# what a browser may change while the rover runs: name: (lowest, highest)
SETTINGS = {
    'drive_video.height': (120, 1080), 'drive_video.kbps': (100, 20000), 'rate.drive_video': (1, 60),
    'cameras.height': (120, 1080), 'cameras.kbps': (100, 20000), 'cameras.fps': (1, 60),
    'jpeg.height': (120, 1080), 'jpeg.quality': (10, 95),
    'depth.decimation': (1, 8), 'depth.speckle_px': (0, 500),
}
# the streams that travel with the telemetry, in the order they are sent: small and urgent first
TELEMETRY = ('status', 'drive', 'manipulator', 'poses', 'obstacles', 'objects', 'mapping', 'gps', 'science',
             'cameras', 'diagnostics', 'costmap', 'terrain_grid', 'photo', 'detections', 'rgb', 'depth',
             'map_grid', 'global_costmap', 'map_cloud')
SETTINGS.update({'rate.' + stream: (0.1, 30.0) for stream in TELEMETRY})
# the settings that change the video of a camera: its GStreamer program is started again with the new value
VIDEO_SETTINGS = ('drive_video.height', 'drive_video.kbps', 'rate.drive_video', 'cameras.height', 'cameras.kbps',
                  'cameras.fps')


def load(path=''):
    """The settings as one dict: the package's rover.yaml, and over it the file at `path` if one is given."""
    with open(packaged('config', 'rover.yaml')) as source:
        cfg = yaml.safe_load(source)
    if path:
        with open(os.path.expanduser(path)) as source:
            own = yaml.safe_load(source) or {}
        if not isinstance(own, dict):
            raise ValueError('%s: not a list of "name: value" lines' % path)
        unknown = sorted(name for name in own if name not in cfg and not camera_override(name))
        if unknown:
            raise ValueError('%s: unknown setting(s) %s' % (path, ', '.join(unknown)))
        cfg.update(own)
    problems = check(cfg)
    if problems:
        raise ValueError('settings: ' + '; '.join(problems))
    return cfg


def camera_override(name):
    """camera.<stream>.size and camera.<stream>.fps: one camera's own picture size and rate."""
    part = name.split('.')
    return len(part) == 3 and part[0] == 'camera' and part[1] in protocol.VIDEO and part[2] in ('size', 'fps')


def size_of(text):
    """(width, height) of '1280x720'."""
    try:
        width, height = (int(part) for part in str(text).lower().split('x'))
    except ValueError:
        raise ValueError('"%s" is not a picture size like 1280x720' % text)
    if not (16 <= width <= 7680 and 16 <= height <= 4320):
        raise ValueError('"%s" is not a picture size a camera makes' % text)
    return width, height


def camera_mode(cfg, stream):
    """(width, height, pictures per second) the USB camera of a stream is asked for."""
    width, height = size_of(cfg.get('camera.%s.size' % stream, cfg['camera.size']))
    return width, height, int(cfg.get('camera.%s.fps' % stream, cfg['camera.fps']))


def check(cfg):
    """Why these settings cannot be used: one sentence per fault, empty when all is well."""
    problems = []
    if cfg['mode'] not in command_gate.MODES:
        problems.append('mode: "%s" is not one of %s' % (cfg['mode'], ', '.join(command_gate.MODES)))
    for name, (low, high) in SETTINGS.items():
        value = cfg.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
            problems.append('%s: %r is not a number from %g to %g' % (name, value, low, high))
    for stream in protocol.VIDEO:
        source = str(cfg['camera.' + stream])
        if not (source in ('auto', 'test', 'off') or source.startswith(('/dev/', 'raw:/dev/', 'topic:/'))):
            problems.append('camera.%s: "%s" is not auto, /dev/..., raw:/dev/..., topic:/..., test or off'
                            % (stream, source))
        try:
            camera_mode(cfg, stream)
        except ValueError as exc:
            problems.append('camera size of %s: %s' % (stream, exc))
    port = str(cfg['gps.port'])
    if not (port == 'auto' or port.startswith('/dev/') or len(port) > len('airos://') and port.startswith('airos://')):
        problems.append('gps.port: "%s" is neither auto, a path under /dev/ nor airos://<address of the radio>' % port)
    if not 0.2 <= cfg['gps.airos_period_s'] <= 60.0:
        problems.append('gps.airos_period_s: %r is not a number from 0.2 to 60' % cfg['gps.airos_period_s'])
    if cfg['gps.baud'] not in (0, 4800, 9600, 19200, 38400, 57600, 115200, 230400, 460800):
        problems.append('gps.baud: %r is not 0 (try the usual ones) or a serial speed from 4800 to 460800'
                        % cfg['gps.baud'])
    if cfg['depth.max_m'] <= cfg['depth.min_m']:
        problems.append('depth.max_m must be larger than depth.min_m')
    for name, allowed in (('depth.hole_filling', depth_picture.HOLE_FILLS), ('depth.scale', depth_picture.SCALES),
                          ('depth.colour_map', tuple(depth_picture.COLOUR_MAPS))):
        if cfg[name] not in allowed:
            problems.append('%s: "%s" is not one of %s' % (name, cfg[name], ', '.join(allowed)))
    for parse, name in ((science.parse_channels, 'science.channels'), (gps.parse_targets, 'map.targets'),
                        (manipulator.parse_joints, 'arm.joints')):
        try:
            parse(cfg[name] or [])
        except ValueError as exc:
            problems.append(str(exc))
    return problems


def set_value(cfg, name, value):
    """Change one of SETTINGS in cfg. Returns '' or why the value is refused."""
    if name not in SETTINGS:
        return '"%s" cannot be set from the browser' % name
    low, high = SETTINGS[name]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        return '%s: %r is not a number from %g to %g' % (name, value, low, high)
    cfg[name] = int(round(value)) if isinstance(cfg[name], int) else float(value)
    return ''
