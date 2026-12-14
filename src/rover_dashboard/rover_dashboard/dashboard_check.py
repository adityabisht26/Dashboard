"""Measures the dashboard's link from where a browser would sit, and tries the mode lock.

It connects to the backend like a browser, listens for a while and reports what arrived per stream, the
total against the budget, and the round-trip time. With --writes it sends one request of every kind that
would change something on the rover, each asking for the value that is already set, and reports whether the
backend took it: in AUTONOMOUS it must take none.

    ros2 run rover_dashboard dashboard_check --url ws://<rover-ip>:8080/ws --seconds 20
    ros2 run rover_dashboard dashboard_check --writes --expect-read-only yes

It needs Python 3 and nothing else (no ROS, no package), so this one file can be copied to the base station
and run there with `python3 dashboard_check.py`. Exit status: 0 all checks passed, 1 a check failed, 2 the
backend could not be reached.
"""
import argparse
import asyncio
import base64
import hashlib
import json
import os
import struct
import sys
import time
import urllib.parse

HEADER = struct.Struct('<BBBBIdH')      # as in rover_dashboard/protocol.py
KIND_JSON = 0
TOLERANCE = 1.10                        # the budget may be passed by this much over the time measured


class Socket:
    """A WebSocket client in the few lines this tool needs: text out, whole binary messages in. It asks for
    no compression, so what it counts is what the backend's budget counts."""

    GUID = b'258EAFA5-E914-47DA-95CA-C5AB0DC85B11'

    def __init__(self, url):
        self.url = urllib.parse.urlsplit(url)
        if self.url.scheme != 'ws' or not self.url.hostname:
            raise ValueError('"%s" is not a ws:// address' % url)

    async def __aenter__(self):
        port = self.url.port or 80
        self.reader, self.writer = await asyncio.wait_for(asyncio.open_connection(self.url.hostname, port), 10.0)
        key = base64.b64encode(os.urandom(16))
        self.writer.write(b'GET %s HTTP/1.1\r\nHost: %s:%d\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                          b'Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n'
                          % ((self.url.path or '/').encode(), self.url.hostname.encode(), port, key))
        head = (await asyncio.wait_for(self.reader.readuntil(b'\r\n\r\n'), 10.0)).decode('latin-1')
        lines = head.split('\r\n')
        headers = {k.strip().lower(): v.strip() for k, v in (line.split(':', 1) for line in lines[1:] if ':' in line)}
        expected = base64.b64encode(hashlib.sha1(key + self.GUID).digest()).decode()
        if ' 101 ' not in lines[0] + ' ' or headers.get('sec-websocket-accept') != expected:
            raise ConnectionError('no WebSocket there, the answer was "%s"' % lines[0])
        self.messages = asyncio.Queue()
        self.reading = asyncio.ensure_future(self._read())
        return self

    async def __aexit__(self, *_):
        self.reading.cancel()
        self.writer.close()

    def _frame(self, opcode, data):
        key, size = os.urandom(4), len(data)        # a client masks what it sends
        if size < 126:
            head = bytes([0x80 | opcode, 0x80 | size])
        elif size < 65536:
            head = bytes([0x80 | opcode, 0x80 | 126]) + size.to_bytes(2, 'big')
        else:
            head = bytes([0x80 | opcode, 0x80 | 127]) + size.to_bytes(8, 'big')
        return head + key + bytes(b ^ key[i % 4] for i, b in enumerate(data))

    async def send(self, text):
        self.writer.write(self._frame(0x1, text.encode()))
        await self.writer.drain()

    async def _read(self):
        parts, problem = [], 'closed by the backend'
        try:
            while True:
                first, second = await self.reader.readexactly(2)
                size = second & 0x7f
                if size == 126:
                    size = int.from_bytes(await self.reader.readexactly(2), 'big')
                elif size == 127:
                    size = int.from_bytes(await self.reader.readexactly(8), 'big')
                key = await self.reader.readexactly(4) if second & 0x80 else b''
                data = await self.reader.readexactly(size)
                if key:
                    data = bytes(b ^ key[i % 4] for i, b in enumerate(data))
                opcode = first & 0x0f
                if first & 0x70:
                    problem = 'the backend sent a frame with an extension that was not asked for'
                    break
                if opcode == 0x8:
                    break
                if opcode == 0x9:                   # ping: answer it
                    self.writer.write(self._frame(0xA, data))
                elif opcode in (0x0, 0x1, 0x2):
                    parts.append(data)
                    if first & 0x80:
                        await self.messages.put(b''.join(parts))
                        parts = []
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            problem = 'the connection broke'
        await self.messages.put(ConnectionError(problem))

    async def recv(self):
        """The next whole message. A wait that is given up loses nothing."""
        message = await self.messages.get()
        if isinstance(message, Exception):
            await self.messages.put(message)
            raise message
        return message


def unpack(frame, names):
    version, number, kind, _, sequence, stamp, length = HEADER.unpack_from(frame)
    if version != 1:
        raise ValueError('frame of version %d' % version)
    start = HEADER.size + length
    return {'stream': 'hello' if number == 0 else names.get(number, str(number)), 'kind': kind,
            'sequence': sequence, 'stamp': stamp, 'size': len(frame),
            'payload': json.loads(frame[start:]) if kind == KIND_JSON else frame[start:]}


# Kinds of request this tool never sends, because none of them can ask for what is already so: a key report
# or an arming acts on the motors, a speed level on the next drive, an ABEx request writes records, a camera
# request a recording or a photo. The unit tests show that AUTONOMOUS refuses them (test_health_and_gate.py,
# test_hub.py, test_cameras.py).
NOT_PROBED = ('drive', 'arm', 'speed', 'science', 'camera', 'manipulator')     # manipulator: the robot arm


def writes(hello, status):
    """One request of every kind that changes something, each asking for what is already so (but NOT_PROBED)."""
    requests = [{'t': 'setting', 'name': 'jpeg.quality', 'value': status['settings']['jpeg.quality']},
                {'t': 'setting', 'name': 'budget_bps', 'value': status['link']['budget_bps']},
                {'t': 'streams', 'set': {'terrain_grid': status['link']['streams']['terrain_grid']['on']}},
                {'t': 'mode', 'mode': status['mode']}, {'t': 'cloud'}]
    remote = (status.get('health') or {}).get('remote') or {}
    for name in hello.get('remote', {}):
        if remote.get(name) is not None:
            requests.append({'t': 'parameter', 'name': name, 'value': remote[name]})
    return requests


def judge(seconds, received, budget_bps, rtts, answers, expect_read_only, status):
    """The lines of the report and whether every check passed."""
    lines, passed = [], True
    total = sum(size for size, _ in received.values())
    lines.append('%-14s %9s %8s' % ('stream', 'kbit/s', 'frames/s'))
    for name in sorted(received, key=lambda n: -received[n][0]):
        size, count = received[name]
        lines.append('%-14s %9.1f %8.1f' % (name, size * 8 / seconds / 1e3, count / seconds))
    rate = total * 8 / seconds
    fits = rate <= budget_bps * TOLERANCE
    passed &= fits
    lines.append('%s  arrived %.0f kbit/s, budget %.0f kbit/s'
                 % ('PASS' if fits else 'FAIL', rate / 1e3, budget_bps / 1e3))
    if rtts:
        lines.append('      round trip: %.0f ms mean, %.0f ms least, %.0f ms most over %d pings'
                     % (1e3 * sum(rtts) / len(rtts), 1e3 * min(rtts), 1e3 * max(rtts), len(rtts)))
    else:
        passed = False
        lines.append('FAIL  no ping was answered')
    lines.append('      mode %s (set by %s), read-only %s'
                 % (status['mode'], status['mode_source'], str(status['read_only']).lower()))
    for request, answer in answers:
        what = '%s %s' % (request['t'], request.get('name') or request.get('mode') or '')
        if answer is None:
            good, text = False, 'no answer'
        else:
            text = 'accepted' if answer['ok'] else 'rejected: ' + answer['reason']
            good = expect_read_only == 'any' or (answer['ok'] != (expect_read_only == 'yes'))
            if request['t'] == 'cloud' and expect_read_only == 'no':
                good = True             # a cloud may be refused for its own reasons (no camera)
        passed &= good
        lines.append('%s  %-34s %s' % ('PASS' if good else 'FAIL', what.strip(), text))
    if expect_read_only != 'any' and status['read_only'] != (expect_read_only == 'yes'):
        passed = False
        lines.append('FAIL  read-only is %s, expected %s' % (str(status['read_only']).lower(), expect_read_only))
    return lines, passed


async def listen(url, seconds, try_writes, switch_on):
    names, hello, status, received, rtts, answers = {}, None, None, {}, [], []
    sent, arrived, waiting = {}, 0, {}
    async with Socket(url) as socket:
        async def ask(request, number):
            waiting[number] = None
            await socket.send(json.dumps(dict(request, id=number)))

        started, next_ping, number = None, 0.0, 1000
        asked, deadline = False, None
        while True:
            now = time.monotonic()
            if started is not None and now >= next_ping:
                number += 1
                sent[number] = now
                await socket.send(json.dumps({'t': 'ping', 'id': number, 'rx': arrived}))
                next_ping = now + 0.5
            if started is not None and now - started >= seconds and not try_writes:
                break
            if started is not None and now - started >= seconds and try_writes and not asked:
                asked = True
                to_send = writes(hello, status)
                for index, request in enumerate(to_send):
                    await ask(request, index)
                deadline = now + 5.0
            if asked and (all(v is not None for v in waiting.values()) or now > deadline):
                answers = [(request, waiting.get(index)) for index, request in enumerate(to_send)]
                break
            try:
                frame = unpack(await asyncio.wait_for(socket.recv(), 0.1), names)
            except asyncio.TimeoutError:
                continue
            arrived += frame['size']
            if frame['stream'] == 'hello':
                hello = frame['payload']
                names = {entry[0]: name for name, entry in hello['streams'].items()}
                if switch_on:
                    await socket.send(json.dumps({'t': 'streams', 'id': 1, 'set': {name: True for name in switch_on}}))
                continue
            if frame['stream'] == 'status':
                status = frame['payload']
                started = started if started is not None else time.monotonic()
            if frame['stream'] == 'pong' and frame['payload']['id'] in sent:
                rtts.append(time.monotonic() - sent.pop(frame['payload']['id']))
            if frame['stream'] == 'reply' and frame['payload']['id'] in waiting:
                waiting[frame['payload']['id']] = frame['payload']
            if started is not None and not asked:
                size, count = received.get(frame['stream'], (0, 0))
                received[frame['stream']] = (size + frame['size'], count + 1)
        measured = min(time.monotonic() - started, seconds) if not try_writes else seconds
    return hello, status, received, rtts, answers, measured


def main():
    parser = argparse.ArgumentParser(description='Measure the dashboard link and try the mode lock.')
    parser.add_argument('--url', default='ws://127.0.0.1:8080/ws')
    parser.add_argument('--seconds', type=float, default=10.0, help='how long to listen')
    parser.add_argument('--streams', default='', help='streams to switch on first, e.g. rgb,depth '
                                                      '(a write: refused in AUTONOMOUS)')
    parser.add_argument('--writes', action='store_true', help='send one harmless request of every writing kind')
    parser.add_argument('--expect-read-only', choices=('yes', 'no', 'any'), default='any')
    arguments, _ = parser.parse_known_args()
    switch_on = [name for name in arguments.streams.split(',') if name]
    try:
        hello, status, received, rtts, answers, measured = asyncio.get_event_loop().run_until_complete(
            listen(arguments.url, arguments.seconds, arguments.writes, switch_on))
    except Exception as exc:        # noqa: B902 whatever stops the connection is the result
        print('FAIL  %s: %s' % (arguments.url, exc))
        sys.exit(2)
    print('%s, backend %s, listened %.0f s' % (arguments.url, hello.get('version'), measured))
    lines, passed = judge(measured, received, status['link']['budget_bps'], rtts, answers,
                          arguments.expect_read_only, status)
    print('\n'.join(lines))
    sys.exit(0 if passed else 1)


if __name__ == '__main__':
    main()
