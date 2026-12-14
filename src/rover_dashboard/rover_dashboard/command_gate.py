"""The mission mode, the lock that goes with it, and the audit trail.

Modes: TELEOP, RECON, AUTONOMOUS. In AUTONOMOUS the backend acts on one kind of request only, the ping that
measures the link. Everything else is refused, because everything else changes something on the rover: a
parameter, a threshold, what the rover sends, the mode itself, and above all the drive (keys, arming, speed:
the rulebook, 3.3.2, allows video and telemetry in autonomous mode, and no command). So AUTONOMOUS cannot be
left from the browser: it is left on the rover (the mode topic of the mission software, or the node's `mode`
parameter).

Every request is written to the audit trail with the time, the sender, and what was decided, before it is
acted on. The writing is done by a thread of its own: a slow disk delays the file, not the backend.

No ROS imports.
"""
import json
import os
import queue
import threading
import time

from rover_dashboard import cameras, drive, manipulator, protocol, science

MODES = ('TELEOP', 'RECON', 'AUTONOMOUS')
READ_ONLY = 'AUTONOMOUS'
HARMLESS = ('ping',)            # requests that change nothing on the rover


class Gate:
    def __init__(self, mode='TELEOP', source='start'):
        self.mode, self.source, self.since = mode, source, time.time()

    @property
    def read_only(self):
        return self.mode == READ_ONLY

    def set(self, mode, source):
        """Set the mode from the rover's side (or from an accepted request). False if nothing changed."""
        if mode not in MODES:
            raise ValueError('mode "%s": one of %s' % (mode, ', '.join(MODES)))
        if mode == self.mode:
            return False
        self.mode, self.source, self.since = mode, source, time.time()
        return True

    def refusal(self, kind):
        """'' if a request of this kind may be acted on now, otherwise why not."""
        if self.read_only and kind not in HARMLESS:
            return 'read-only: the rover is in AUTONOMOUS mode'
        return ''


def number(value, low, high, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value:
        raise protocol.BadRequest('%s: %r is not a number' % (name, value))
    if not low <= value <= high:
        raise protocol.BadRequest('%s: %g is outside %g .. %g' % (name, value, low, high))
    return value


def checked(kind, request, settings, remote):
    """The request reduced to what is acted on, or BadRequest.

    settings: {name: (low, high)} of the backend's own settings a browser may change.
    remote:   {name: (node, parameter, low, high)} of the parameters of other nodes it may change.
    """
    if kind == 'ping':
        return {'id': request.get('id') if isinstance(request.get('id'), int) else 0, 'rx': request.get('rx')}
    if kind == 'streams':
        wanted = request.get('set')
        if not isinstance(wanted, dict) or not wanted:
            raise protocol.BadRequest('streams: no "set"')
        for name, on in wanted.items():
            if name not in protocol.SWITCHABLE:
                raise protocol.BadRequest('streams: "%s" cannot be switched' % str(name)[:40])
            if not isinstance(on, bool):
                raise protocol.BadRequest('streams: %s is neither true nor false' % name)
        return {'set': dict(wanted)}
    if kind == 'setting':
        name = request.get('name')
        if name not in settings:
            raise protocol.BadRequest('setting: "%s" cannot be set from the browser' % str(name)[:60])
        low, high = settings[name]
        return {'name': name, 'value': number(request.get('value'), low, high, name)}
    if kind == 'parameter':
        name = request.get('name')
        if name not in remote:
            raise protocol.BadRequest('parameter: "%s" cannot be set from the browser' % str(name)[:60])
        node, parameter, low, high = remote[name]
        return {'name': name, 'node': node, 'parameter': parameter,
                'value': float(number(request.get('value'), low, high, name))}
    if kind == 'mode':
        if request.get('mode') not in MODES:
            raise protocol.BadRequest('mode: one of %s' % ', '.join(MODES))
        return {'mode': request['mode']}
    if kind == 'cloud':
        return {}
    if kind == 'drive':
        keys = request.get('keys')
        if not isinstance(keys, list) or len(keys) > len(drive.KEYS) or any(key not in drive.KEYS for key in keys):
            raise protocol.BadRequest('drive: "keys" is a list of %s' % ', '.join(drive.KEYS))
        return {'keys': sorted(set(keys))}
    if kind == 'arm':
        if not isinstance(request.get('on'), bool):
            raise protocol.BadRequest('arm: "on" is true or false')
        return {'on': request['on']}
    if kind == 'speed':
        level = request.get('level')
        if isinstance(level, bool) or not isinstance(level, int) or not 1 <= level <= drive.LEVELS:
            raise protocol.BadRequest('speed: "level" is a whole number from 1 to %d' % drive.LEVELS)
        return {'level': level}
    if kind == 'science':
        return science_request(request)
    if kind == 'camera':
        return camera_request(request)
    if kind == 'manipulator':
        return manipulator_request(request)
    raise protocol.BadRequest('unknown request type')


def manipulator_request(request):
    """A request of the ARM page (the robot arm): {action: jog, held: [[joint index, -1 or 1], ...]},
    {action: enable, on} or {action: speed, level}."""
    action = request.get('action')
    if action == 'jog':
        held = request.get('held')
        if not isinstance(held, list) or len(held) > manipulator.MAX_JOINTS:
            raise protocol.BadRequest('manipulator: "held" is a list of at most %d [joint, direction] pairs'
                                      % manipulator.MAX_JOINTS)
        pairs = {}
        for pair in held:
            whole = isinstance(pair, list) and len(pair) == 2 and not any(
                isinstance(value, bool) or not isinstance(value, int) for value in pair)
            if not whole or not 0 <= pair[0] < manipulator.MAX_JOINTS or pair[1] not in (-1, 1) or pair[0] in pairs:
                raise protocol.BadRequest('manipulator: "held" holds [joint 0 .. %d, -1 or 1], each joint once'
                                          % (manipulator.MAX_JOINTS - 1))
            pairs[pair[0]] = pair[1]
        return {'action': 'jog', 'held': sorted(pairs.items())}
    if action == 'enable':
        if not isinstance(request.get('on'), bool):
            raise protocol.BadRequest('manipulator: "on" is true (enable) or false (disable)')
        return {'action': 'enable', 'on': request['on']}
    if action == 'speed':
        level = request.get('level')
        if isinstance(level, bool) or not isinstance(level, int) or not 1 <= level <= manipulator.LEVELS:
            raise protocol.BadRequest('manipulator: "level" is a whole number from 1 to %d' % manipulator.LEVELS)
        return {'action': 'speed', 'level': level}
    raise protocol.BadRequest('manipulator: "action" is jog, enable or speed')


def camera_request(request):
    """A request of the CAMERA page: {action: photo, stream} or {action: record, stream, on}."""
    action, stream = request.get('action'), request.get('stream')
    if action not in ('photo', 'record'):
        raise protocol.BadRequest('camera: "action" is photo or record')
    if stream not in cameras.STREAMS:
        raise protocol.BadRequest('camera: "stream" is one of %s' % ', '.join(cameras.STREAMS))
    wanted = {'action': action, 'stream': stream}
    if action == 'record':
        if not isinstance(request.get('on'), bool):
            raise protocol.BadRequest('camera: "on" is true (start recording) or false (stop)')
        wanted['on'] = request['on']
    return wanted


def short_text(request, name, longest, kind):
    value = request.get(name, '')
    if not isinstance(value, str) or len(value) > longest:
        raise protocol.BadRequest('%s: "%s" is a text of at most %d characters' % (kind, name, longest))
    return value.strip()


def science_request(request):
    """An ABEx request: {action, site, ...} as science.Science takes it."""
    action = request.get('action')
    if action not in science.ACTIONS:
        raise protocol.BadRequest('science: "action" is one of %s' % ', '.join(science.ACTIONS))
    wanted = {'action': action}
    if action in ('locate', 'reading', 'photo', 'panorama', 'note'):
        site = request.get('site')
        if isinstance(site, bool) or not isinstance(site, int) or not 1 <= site <= 999:
            raise protocol.BadRequest('science: "site" is the number of a site')
        wanted['site'] = site
    if action == 'site':
        wanted['name'] = short_text(request, 'name', 60, 'science')
    elif action == 'note':
        wanted['text'] = short_text(request, 'text', 1000, 'science')
    elif action == 'panorama':
        if not isinstance(request.get('run'), bool):
            raise protocol.BadRequest('science: "run" is true (start) or false (stop and stitch)')
        wanted['run'] = request['run']
        heading = request.get('heading')
        if heading is not None:
            heading = number(heading, 0.0, 360.0, 'science: heading')
        wanted['heading'] = heading
    return wanted


class Audit:
    """The audit trail: one JSON object per line in <folder>/audit_<date>.jsonl."""

    def __init__(self, folder):
        self.folder = os.path.abspath(os.path.expanduser(folder)) if folder else ''
        self.queue = queue.Queue(maxsize=10000)
        self.lost, self.written, self.problem = 0, 0, ''
        self.thread = None
        if self.folder:
            self.thread = threading.Thread(target=self._write, name='audit', daemon=True)
            self.thread.start()

    def record(self, sender, kind, text, decision, reason='', **more):
        """Note one inbound message. decision: 'accepted', 'rejected' or 'noted'. `more`: further fields, such
        as how often the message before was repeated."""
        now = time.time()
        entry = {'time': time.strftime('%Y-%m-%dT%H:%M:%S', time.localtime(now)) + '.%03d' % (now % 1 * 1000),
                 'epoch': round(now, 3), 'from': sender, 'type': kind, 'decision': decision}
        if reason:
            entry['reason'] = reason
        entry.update(more)
        if text:
            entry['message'] = text[:protocol.MAX_REQUEST]
        if self.thread is None:
            return entry
        try:
            self.queue.put_nowait(entry)
        except queue.Full:
            self.lost += 1
        return entry

    def _write(self):
        while True:
            entry = self.queue.get()
            if entry is None:
                return
            try:
                os.makedirs(self.folder, exist_ok=True)
                name = 'audit_%s.jsonl' % entry['time'][:10].replace('-', '')
                with open(os.path.join(self.folder, name), 'a') as out:
                    out.write(json.dumps(entry, separators=(',', ':')) + '\n')
                self.written += 1
                self.problem = ''
            except OSError as exc:
                self.lost += 1
                self.problem = str(exc)

    def close(self, wait_s=2.0):
        if self.thread is not None:
            self.queue.put(None)
            self.thread.join(wait_s)
