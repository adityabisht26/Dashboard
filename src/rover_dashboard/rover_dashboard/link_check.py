"""What arrives from the rover, without a browser and without ROS: for finding out which part does not work.

    python3 -m rover_dashboard.link_check --rover 192.168.50.147
    python3 -m rover_dashboard.link_check --rover 192.168.50.147 --streams all --video drive_video --seconds 15

Run it on the base station, with base_server stopped if --video is used (both would listen on the same UDP
port). It does what base_server does, step by step, and says after each step whether it worked:

    1  connect to the rover's link port (TCP 5500)
    2  the rover's greeting and its status: mode, cameras, which ROS topics have messages on the rover
    3  ask for streams and count what arrives of each, and the round trip of a ping
    4  with --video: receive a camera's H.264 on its UDP port and count the pictures decoded

Exit status 0: the rover answered and its status arrived (and, with --video, pictures were decoded). 1: a step
failed. 2: no connection.
"""
import argparse
import json
import select
import socket
import sys
import time

from rover_dashboard import gst, protocol

DEFAULT_STREAMS = 'diagnostics,poses,drive,gps,mapping,cameras'


def main(arguments=None):
    parser = argparse.ArgumentParser(description='What arrives from the rover, step by step.')
    parser.add_argument('--rover', default='192.168.50.147', help='address of the rover (default %(default)s)')
    parser.add_argument('--port', type=int, default=5500, help='the rover\'s link port')
    parser.add_argument('--seconds', type=float, default=8.0, help='how long to listen')
    parser.add_argument('--streams', default=DEFAULT_STREAMS,
                        help='streams to ask for, with commas, or "all" (default %(default)s)')
    parser.add_argument('--video', default='', help='video streams to receive, e.g. drive_video or drive_video,cam3')
    parser.add_argument('--video-port', type=int, default=5600, help='first of the UDP ports for the video')
    options = parser.parse_args(arguments)
    streams = [name for name in (protocol.SWITCHABLE if options.streams == 'all' else options.streams.split(','))
               if name and name not in protocol.VIDEO]
    videos = [name for name in options.video.split(',') if name]
    unknown = [name for name in streams + videos if name not in protocol.STREAMS]
    if unknown or any(name not in protocol.VIDEO for name in videos):
        print('unknown stream(s): %s\nstreams: %s\nvideo: %s' % (', '.join(unknown or videos), ', '.join(
            name for name in protocol.SWITCHABLE if name not in protocol.VIDEO), ', '.join(protocol.VIDEO)))
        return 1

    print('1  connecting to the rover %s, TCP port %d ...' % (options.rover, options.port))
    began = time.monotonic()
    try:
        sock = socket.create_connection((options.rover, options.port), timeout=3.0)
    except OSError as exc:
        print('   FAILED: %s' % protocol.why_not_connected(exc, options.rover, options.port))
        return 2
    print('   OK, connected in %.0f ms' % ((time.monotonic() - began) * 1000.0))

    ports = {name: options.video_port + protocol.VIDEO.index(name) for name in videos}
    rates = {name: gst.Rate(options.seconds) for name in videos}
    programs = {}
    for name in videos:
        programs[name] = gst.GstProgram(name, gst.receiver_pipeline(ports[name]),
                                        lambda jpeg, name=name: rates[name].add(len(jpeg)))
        print('   video %s: listening on UDP port %d:  %s' % (name, ports[name], programs[name].command))

    want = protocol.request_line({'t': 'want', 'streams': streams + videos, 'video': ports})
    reader, counts, sizes, pings, trips = protocol.FrameReader(), {}, {}, {}, []
    hello = status = None
    next_want = next_ping = 0.0
    ping_id = 0
    end = time.monotonic() + options.seconds
    try:
        while time.monotonic() < end:
            now = time.monotonic()
            if now >= next_want:
                sock.sendall(want)
                next_want = now + 1.0
            if now >= next_ping:
                ping_id += 1
                pings[ping_id] = now
                sock.sendall(protocol.request_line({'t': 'ping', 'id': ping_id}))
                next_ping = now + 0.5
            if not select.select([sock], [], [], 0.1)[0]:
                continue
            data = sock.recv(1 << 16)
            if not data:
                print('   the rover closed the connection')
                break
            for frame in reader.feed(data):
                name = protocol.stream_of(frame)
                counts[name] = counts.get(name, 0) + 1
                sizes[name] = sizes.get(name, 0) + len(frame)
                if name == 'hello':
                    hello = protocol.unpack(frame)['payload']
                elif name == 'status':
                    status = protocol.unpack(frame)['payload']
                elif name == 'pong':
                    sent = pings.pop(protocol.unpack(frame)['payload'].get('id'), None)
                    if sent is not None:
                        trips.append((time.monotonic() - sent) * 1000.0)
    except OSError as exc:
        print('   the link broke: %s' % exc)
    finally:
        sock.close()
        for program in programs.values():
            program.stop()

    ok = True
    print('2  the rover\'s greeting and status')
    if hello is None or status is None:
        print('   FAILED: %s arrived. Is this port the rover_node of this version?' % (
            'no greeting and no status' if hello is None and status is None else
            'no greeting' if hello is None else 'no status'))
        return 1
    rover = status.get('rover', {})
    print('   OK: "%s" version %s on %s, up %s s, mode %s%s' % (
        hello.get('title'), hello.get('version'), rover.get('host'), rover.get('uptime_s'), status.get('mode'),
        ' (READ-ONLY)' if status.get('read_only') else ''))
    for name, camera in (status.get('video') or {}).items():
        print('   camera %-11s %-9s %s %s %s' % (name, camera.get('state'), camera.get('source') or '-',
                                                 camera.get('name') or '', camera.get('text') or ''))
    health = status.get('health') or {}
    rows = health.get('topics') or []
    alive = [row for row in rows if row.get('state') in ('connected', 'warning')]
    print('   ROS topics on the rover with messages: %d of %d' % (len(alive), len(rows)))
    for row in rows:
        print('     %-12s %-38s %s' % (row.get('state'), row.get('topic'), row.get('text')))
    if health.get('unheard'):
        print('   THE ROVER SAYS: %s' % health['unheard'])

    print('3  what arrived in %.0f s' % options.seconds)
    for name in ['status'] + streams:
        count = counts.get(name, 0)
        print('   %-15s %5d frames  %5.1f /s  %7.1f kbit/s%s' % (
            name, count, count / options.seconds, sizes.get(name, 0) * 8 / 1000.0 / options.seconds,
            '' if count else '   (nothing: the rover has nothing for this stream)'))
    total = sum(sizes.values()) * 8 / 1000.0 / options.seconds
    print('   telemetry in all: %.0f kbit/s' % total)
    if trips:
        print('   round trip of a ping: %.1f ms on average, %.1f ms at most (%d answered of %d)' % (
            sum(trips) / len(trips), max(trips), len(trips), ping_id))
    else:
        print('   FAILED: no ping was answered')
        ok = False

    if videos:
        print('4  video')
        cameras = status.get('video') or {}
        for name in videos:
            fps, bps = rates[name].read()
            pictures = len(rates[name].events)
            if pictures:
                print('   %-11s OK: %d pictures decoded, %.1f /s' % (name, pictures, pictures / options.seconds))
                continue
            ok = False
            camera = cameras.get(name, {})
            if camera.get('state') != 'on':
                print('   %-11s FAILED: no picture. On the rover the camera is "%s": %s' % (
                    name, camera.get('state'), camera.get('text') or 'no reason given'))
            else:
                print('   %-11s FAILED: the rover sends to %s, but nothing was decoded here from UDP port %d. A '
                      'firewall on this computer (sudo ufw allow %d/udp)? %s' % (
                          name, camera.get('to'), ports[name], ports[name], programs[name].error()))
            if camera.get('command'):
                print('               the rover runs:  %s' % camera['command'])
    print('RESULT: %s' % ('everything asked for works' if ok else 'something FAILED, see above'))
    return 0 if ok else 1


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except json.JSONDecodeError as exc:
        sys.exit('a frame from the rover could not be read: %s' % exc)
