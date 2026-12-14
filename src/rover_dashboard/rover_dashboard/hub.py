"""What the browsers are sent and what is taken from them: the part of the web half that needs no web server.

Per browser there are two tasks. One reads its requests: each is written to the audit trail, checked against
the mission mode and its limits, and only then acted on. The other sends: every 20 ms it looks which
streams have something new, asks the budget, and sends the newest item. Frames are built once per item,
whoever asks, in worker threads, so that neither a picture being encoded nor a slow disk holds up the rest.

A browser is anything with `accept`, `receive`, `send_bytes`, `close` and `client`, as a WebSocket of
Starlette has them.
"""
import asyncio
import collections
import os
import time

from rover_dashboard import cameras, command_gate, protocol, recon_files, ros_side, streams

VERSION = '0.1.0'
TICK_S = 0.02
CLOUD_WAIT_S = 5.0              # a point cloud that was asked for is given up after this long
CLOUD_EVERY_S = 2.0             # a browser may ask for one this often
CHUNK = 16384                   # bytes of a download sent in one piece
GONE = ('WebSocketDisconnect', 'ConnectionClosed', 'ConnectionClosedOK', 'ConnectionClosedError')
SILENT_S = 10.0                 # a browser pings twice a second: one not heard for this long is let go


class Connection:
    """One browser."""

    def __init__(self, websocket, sender, on_at_start):
        self.websocket, self.sender = websocket, sender
        self.outlets = {name: streams.Outlet(name in on_at_start) for name in protocol.SWITCHABLE}
        self.outlets['status'] = streams.Outlet(True)
        self.outlets['cloud'] = streams.Outlet(False)
        self.link = streams.Link()
        self.urgent = collections.deque(maxlen=64)      # answers: they go before any stream
        self.wake = asyncio.Event()
        self.photos = {}                                # (run, object id): version of the photograph sent
        self.photo = None                               # the one being sent
        self.cloud_until, self.cloud_asked = 0.0, -1e9
        self.replies = 0
        self.heard = 0.0                                # when the browser last sent anything
        self.drive_last = None                          # (keys, answer) of its last key report
        self.drive_repeats = 0                          # reports the same as that one since it was written down
        self.jog_last, self.jog_repeats = None, 0       # the same for what it holds of the robot arm


class Hub:
    """What all connections share."""

    def __init__(self, ros, gate, audit, clock=time.monotonic):
        self.ros, self.gate, self.audit, self.clock = ros, gate, audit, clock
        self.settings = ros.settings
        self.budget = streams.Budget(self.settings['budget_bps'])
        self.feeds = ros.feeds()
        self.cache, self.locks = {}, {}
        self.connections = set()
        self.total = streams.Meter()
        self.accepted = self.rejected = 0
        self.thumbnails = recon_files.Thumbnails(self.settings['photo.side'])
        self.photo_run, self.photo_index = '', {}       # object id: (version, path)
        self.last_report = {}
        self.build_problem = {}
        self.stopping = lambda: False
        ros.link_report = lambda: self.last_report
        self.setting_limits = {name: ros_side.TABLE[name][1:3] for name in ros_side.BROWSER_SETTINGS}
        self.remote_limits = {name: (self.settings[entry[0]], entry[1], entry[2], entry[3])
                              for name, entry in ros_side.REMOTE.items()}

    # ---- frames ----------------------------------------------------------------------------------------

    def sequence(self, name):
        return sum(source.sequence for source in self.feeds[name][0])

    def build(self, name, sequence):
        """The frame of the newest item of a stream, or None when there is nothing to send. Worker thread."""
        try:
            built = self.feeds[name][1]()
            if built is None:
                return None
            stamp, description, payload = built
            self.build_problem.pop(name, None)
            if protocol.STREAMS[name][1] == protocol.KIND_JSON:
                return protocol.pack_json(name, sequence, stamp, payload)
            return protocol.pack(name, sequence, stamp, description, payload)
        except Exception as exc:        # noqa: B902 one bad message must not stop the stream
            if self.build_problem.get(name) != str(exc):
                self.build_problem[name] = str(exc)
                self.ros.get_logger().error('stream "%s" cannot be built: %s' % (name, exc))
            return None

    async def frame(self, name):
        """(sequence, frame or None) of the newest item, built at most once."""
        sequence = self.sequence(name)
        cached = self.cache.get(name)
        if cached is not None and cached[0] == sequence:
            return cached
        lock = self.locks.setdefault(name, asyncio.Lock())
        async with lock:
            cached = self.cache.get(name)
            if cached is None or cached[0] != sequence:
                built = await asyncio.get_event_loop().run_in_executor(None, self.build, name, sequence)
                cached = self.cache[name] = (sequence, built)
        return cached

    def status(self, connection, now):
        s = self.settings
        _, health_document, _, arrived = self.ros.sources['health'].latest
        outlets = {}
        for name, outlet in connection.outlets.items():
            bps, fps = outlet.meter.rates(now)
            outlets[name] = {'on': outlet.enabled, 'bps': round(bps), 'fps': round(fps, 1),
                             'held_budget': outlet.dropped_budget, 'held_link': outlet.dropped_link,
                             'cap': s['rate.' + name] if 'rate.' + name in ros_side.TABLE else None}
        return {
            'time': round(time.time(), 3), 'mode': self.gate.mode, 'mode_source': self.gate.source,
            'mode_since': round(self.gate.since, 1), 'read_only': self.gate.read_only,
            'health': health_document if now - arrived < 3.0 else None,
            'link': {'budget_bps': s['budget_bps'], 'bps': round(self.total.rates(now)[0]),
                     'clients': len(self.connections), 'backlog': connection.link.backlog(),
                     'waiting_s': round(connection.link.waiting_s(now), 2), 'wait_limit_s': s['link.backlog_s'],
                     'streams': outlets},
            'settings': {name: s[name] for name in ros_side.BROWSER_SETTINGS},
            'audit': {'written': self.audit.written, 'lost': self.audit.lost, 'problem': self.audit.problem},
        }

    def hello(self):
        return {
            'title': self.settings['title'], 'version': VERSION, 'protocol': protocol.VERSION,
            'streams': {name: [entry[0], entry[1]] for name, entry in protocol.STREAMS.items()},
            'switchable': list(protocol.SWITCHABLE), 'modes': list(command_gate.MODES),
            'settings': {name: list(limits) for name, limits in self.setting_limits.items()},
            'remote': {name: [entry[2], entry[3], entry[4]] for name, entry in ros_side.REMOTE.items()},
            'frames': {key: self.settings[key] for key in ('base_frame', 'odom_frame', 'map_frame',
                                                           'camera_frame')},
            'topics': {'drive_video': self.settings['drive_video_topic'], 'gps': self.settings['gps_topic'],
                       'cmd_vel': self.settings['drive.cmd_vel_topic']},
            'cameras': [{'stream': stream, 'label': cameras.LABEL[stream],
                         'topic': self.settings['colour_topic' if stream == 'd455_video'
                                                else ros_side.ON_DEMAND[stream][1]]}
                        for stream in cameras.STREAMS],
        }

    # ---- photographs -----------------------------------------------------------------------------------

    def refresh_photographs(self):
        """Which objects have a photograph, and which version of it. Worker thread."""
        run, paths = self.ros.photographs()
        root = self.settings['recon.root']
        index = {}
        for number, path in paths.items():
            version = self.thumbnails.version(root, path)
            if version is not None:
                index[number] = (version, path)
        self.photo_run, self.photo_index = run, index

    def photo_waiting(self, connection):
        for number, (version, path) in self.photo_index.items():
            if connection.photos.get((self.photo_run, number)) != version:
                return self.photo_run, number, path
        return None

    async def photo_frame(self, connection, sequence):
        waiting = self.photo_waiting(connection)
        if waiting is None:
            return None
        run, number, path = waiting
        made = await asyncio.get_event_loop().run_in_executor(None, self.thumbnails.get,
                                                              self.settings['recon.root'], path)
        if made is None:
            connection.photos[(run, number)] = self.photo_index.get(number, (None,))[0]
            return None
        version, data, description = made
        connection.photo = ((run, number), version)
        return protocol.pack('photo', sequence, version, dict(description, id=number, run=run), data)

    # ---- one browser -----------------------------------------------------------------------------------

    def answer(self, connection, kind, request, reason='', **more):
        """Queue the answer to a request: accepted, or rejected with the reason."""
        self.answer_with(connection, kind, request, reason, more)

    def answer_with(self, connection, kind, request, reason, more):
        """answer() with what more it says as a dict, which may hold any key: t, id, ok and reason are the
        answer's own and are never taken from it."""
        connection.replies += 1
        document = dict(more, t=kind, id=request.get('id') if isinstance(request, dict) else None, ok=not reason,
                        reason=reason)
        stream = 'pong' if kind == 'ping' and not reason else 'reply'
        connection.urgent.append(protocol.pack_json(stream, connection.replies, time.time(), document))
        connection.wake.set()

    def reject(self, connection, kind, text, request, reason):
        self.rejected += 1
        self.audit.record(connection.sender, kind, text, 'rejected', reason)
        self.answer(connection, kind, request, reason)

    def drive_keys(self, connection, text, request, wanted):
        """The keys a browser holds: it repeats them 10 times a second while any is down. A report that is the
        same as the one before, with the same answer, is counted instead of written down and answered: the
        audit trail gets one entry per change, with the number of repeats of the one before."""
        reason = self.ros.drive_request(connection.sender, 'drive', wanted)
        if reason:
            self.rejected += 1
        else:
            self.accepted += 1
        now = (tuple(wanted['keys']), reason)
        if now == connection.drive_last:
            connection.drive_repeats += 1
            return
        more = {'repeats': connection.drive_repeats} if connection.drive_repeats else {}
        self.audit.record(connection.sender, 'drive', text, 'rejected' if reason else 'accepted', reason, **more)
        connection.drive_last, connection.drive_repeats = now, 0
        self.answer(connection, 'drive', request, reason)

    def manipulator(self, connection, text, request, wanted):
        """A request of the ARM page. What a browser holds of the arm comes 10 times a second, as the drive
        keys do, and is written down and answered once per change; ENABLE, DISABLE and the speed every time."""
        reason = self.ros.manipulator_request(connection.sender, wanted)
        if reason:
            self.rejected += 1
        else:
            self.accepted += 1
        decision = 'rejected' if reason else 'accepted'
        if wanted['action'] != 'jog':
            self.audit.record(connection.sender, 'manipulator', text, decision, reason)
            self.answer(connection, 'manipulator', request, reason)
            return
        now = (tuple(wanted['held']), reason)
        if now == connection.jog_last:
            connection.jog_repeats += 1
            return
        more = {'repeats': connection.jog_repeats} if connection.jog_repeats else {}
        self.audit.record(connection.sender, 'manipulator', text, decision, reason, **more)
        connection.jog_last, connection.jog_repeats = now, 0
        self.answer(connection, 'manipulator', request, reason)

    async def handle(self, connection, text):
        """One request of a browser: audit trail, mode lock, limits, and only then the deed."""
        try:
            kind, request = protocol.parse_request(text)
        except protocol.BadRequest as exc:
            self.reject(connection, 'unreadable', text, None, str(exc))
            return
        refusal = self.gate.refusal(kind)
        if refusal:
            self.reject(connection, kind, text, request, refusal)
            return
        try:
            wanted = command_gate.checked(kind, request, self.setting_limits, self.remote_limits)
        except protocol.BadRequest as exc:
            self.reject(connection, kind, text, request, str(exc))
            return
        if kind == 'drive':
            self.drive_keys(connection, text, request, wanted)
            return
        if kind == 'manipulator':
            self.manipulator(connection, text, request, wanted)
            return
        if kind in ('arm', 'speed'):
            reason = self.ros.drive_request(connection.sender, kind, wanted)
            if reason:
                self.reject(connection, kind, text, request, reason)
            else:
                self.accepted += 1
                self.audit.record(connection.sender, kind, text, 'accepted')
                self.answer(connection, kind, request)
            return
        self.accepted += 1
        self.audit.record(connection.sender, kind, text, 'accepted')
        now = self.clock()
        if kind == 'ping':
            connection.link.on_report(wanted['rx'])
            self.answer(connection, kind, request, time=round(time.time(), 3))
        elif kind == 'streams':
            for name, on in wanted['set'].items():
                outlet = connection.outlets[name]
                if on and not outlet.enabled:
                    outlet.sent_at = None
                    if name == 'photo':
                        connection.photos.clear()
                outlet.enabled = on
            self.answer(connection, kind, request)
        elif kind == 'setting':
            reason = await asyncio.wrap_future(self.ros.call(self.ros.set_own, wanted['name'], wanted['value']))
            self.answer(connection, kind, request, reason)
        elif kind == 'mode':
            await asyncio.wrap_future(self.ros.call(self.ros.set_mode, wanted['mode'],
                                                    'browser %s' % connection.sender))
            self.answer(connection, kind, request)
        elif kind == 'parameter':
            loop = asyncio.get_event_loop()
            result = loop.create_future()

            def done(reason):
                loop.call_soon_threadsafe(lambda: result.done() or result.set_result(reason))
            self.ros.call(self.ros.set_remote, wanted['node'], wanted['parameter'], wanted['value'], done)
            try:
                reason = await asyncio.wait_for(result, 3.0)
            except asyncio.TimeoutError:
                reason = 'node %s did not answer in 3 s' % wanted['node']
            self.answer(connection, kind, request, reason)
        elif kind == 'cloud':
            if now - connection.cloud_asked < CLOUD_EVERY_S:
                self.answer(connection, kind, request, 'one point cloud every %.0f s' % CLOUD_EVERY_S)
                return
            outlet = connection.outlets['cloud']
            outlet.enabled, outlet.sent_sequence, outlet.sent_at = True, self.sequence('cloud'), None
            connection.cloud_asked, connection.cloud_until = now, now + CLOUD_WAIT_S
            self.ros.want('cloud')
            self.answer(connection, kind, request)
        elif kind == 'science':
            reason, more = await asyncio.get_event_loop().run_in_executor(None, self.ros.science_request, wanted)
            if reason:
                self.audit.record(connection.sender, kind, text, 'noted', 'not done: ' + reason)
            self.answer_with(connection, kind, request, reason, more)
        elif kind == 'camera':
            reason, more = await asyncio.get_event_loop().run_in_executor(None, self.ros.camera_request, wanted)
            if reason:
                self.audit.record(connection.sender, kind, text, 'noted', 'not done: ' + reason)
            self.answer_with(connection, kind, request, reason, more)

    async def receive(self, connection):
        while True:
            message = await connection.websocket.receive()
            connection.heard = self.clock()
            if message['type'] == 'websocket.disconnect':
                return
            if message.get('text') is None:
                self.reject(connection, 'unreadable', '', None, 'only text frames are taken')
            else:
                await self.handle(connection, message['text'])

    async def transmit(self, connection, name, sequence, frame, now):
        await connection.websocket.send_bytes(frame)
        size = len(frame)
        connection.link.on_sent(size, now)
        self.total.add(size, now)
        if name is not None:
            rate = self.settings['rate.' + name] if name in ros_side.RATES else 0.0
            connection.outlets[name].sent(sequence, size, now, rate)

    async def send(self, connection):
        s, outlets = self.settings, connection.outlets

        def held(name, sequence, size, charge):
            return streams.admit(name, sequence, size, outlets, protocol.GROUP, self.budget, connection.link,
                                 s['link.backlog_s'], self.clock(), charge)

        while not self.stopping():
            while connection.urgent:
                frame = connection.urgent.popleft()
                self.budget.spend(len(frame), self.clock())
                await self.transmit(connection, None, 0, frame, self.clock())
            now = self.clock()
            self.budget.set_rate(s['budget_bps'])
            cloud = outlets['cloud']
            if cloud.enabled and now > connection.cloud_until:
                cloud.enabled = False
                self.answer(connection, 'cloud', {}, 'no depth image arrived in %.0f s' % CLOUD_WAIT_S)
            for name in ros_side.WANTED_BY:
                if outlets[name].enabled:
                    self.ros.want(name)
            sequences = {name: self.sequence(name) for name in self.feeds if outlets[name].enabled}
            sequences['status'] = outlets['status'].sent_sequence + 1
            if outlets['photo'].enabled:
                sequences['photo'] = outlets['photo'].sent_sequence + (1 if self.photo_waiting(connection) else 0)
            rates = {name: s['rate.' + name] for name in ros_side.RATES}
            rates['cloud'] = 1000.0
            chosen = streams.choose(outlets, sequences, rates, protocol.GROUP, now)
            for place, name in enumerate(chosen):
                if connection.urgent:
                    break
                sequence, outlet = sequences[name], outlets[name]
                reason = held(name, sequence, outlet.last_size, False)  # before anything is encoded
                if reason == 'budget':                                  # the rest waits behind it
                    streams.wait_behind(chosen[place + 1:], sequences, outlets, protocol.GROUP)
                    break
                if reason:
                    continue
                if name == 'status':
                    frame = protocol.pack_json(name, sequence, time.time(), self.status(connection, now))
                elif name == 'photo':
                    frame = await self.photo_frame(connection, sequence)
                else:
                    sequence, frame = await self.frame(name)
                if frame is None:
                    if name != 'photo':
                        outlet.sent_sequence = sequence         # nothing to send for this item
                    continue
                reason = held(name, sequence, len(frame), True)
                if reason == 'budget':
                    streams.wait_behind(chosen[place + 1:], sequences, outlets, protocol.GROUP)
                    break
                if reason:
                    continue
                await self.transmit(connection, name, sequence, frame, self.clock())
                if name == 'photo' and connection.photo is not None:
                    connection.photos[connection.photo[0]] = connection.photo[1]
                elif name == 'cloud':
                    outlet.enabled = False
            try:
                await asyncio.wait_for(connection.wake.wait(), TICK_S)
            except asyncio.TimeoutError:
                pass
            connection.wake.clear()

    async def watch(self, connection):
        """Ends when the browser has not been heard for SILENT_S. A connection that simply ends (a closed
        lid, a lost link) is not always reported by the web server, and what is sent to it is sent to nobody
        while it still counts against the budget."""
        while self.clock() - connection.heard < SILENT_S and not self.stopping():
            await asyncio.sleep(min(0.5, SILENT_S / 4.0))

    async def serve(self, websocket):
        await websocket.accept()
        client = websocket.client
        sender = '%s:%s' % (client.host, client.port) if client else 'unknown'
        connection = Connection(websocket, sender, self.settings['streams.on_at_start'] or [])
        connection.heard = self.clock()
        self.connections.add(connection)
        self.audit.record(sender, 'connect', '', 'noted')
        connection.urgent.append(protocol.pack_json('hello', 1, time.time(), dict(self.hello(), you=sender)))
        tasks = [asyncio.ensure_future(self.receive(connection)), asyncio.ensure_future(self.send(connection)),
                 asyncio.ensure_future(self.watch(connection))]
        why = ''
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            if tasks[2] in done and not self.stopping():
                why = 'nothing heard from the browser for %.0f s' % SILENT_S
            for task in done:
                error = task.exception()
                gone = isinstance(error, (ConnectionError, RuntimeError)) or type(error).__name__ in GONE
                if error is not None and not gone:
                    self.ros.get_logger().error('connection to %s ended: %r' % (sender, error))
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.connections.discard(connection)
            stopped = self.ros.release_browser(sender, why or 'connection closed')
            more = {'drive_repeats': connection.drive_repeats} if connection.drive_repeats else {}
            if stopped:
                more['drive'] = 'it drove or armed last: the rover was stopped and disarmed'
            if connection.jog_repeats:
                more['jog_repeats'] = connection.jog_repeats
            if self.ros.release_manipulator(sender, why or 'connection closed'):
                more['manipulator'] = 'it moved or enabled the robot arm last: the arm was stopped and disabled'
            self.audit.record(sender, 'disconnect', '', 'noted', why, **more)
            try:
                await websocket.close()
            except Exception:           # noqa: B902 it is closed already when the browser went first
                pass

    async def keep_house(self):
        """Once a second: what the node reports about the link, and the list of photographs."""
        loop = asyncio.get_event_loop()
        while not self.stopping():
            now = self.clock()
            outlets = [o for c in self.connections for o in c.outlets.values()]
            self.last_report = {
                'clients': len(self.connections), 'bps': self.total.rates(now)[0],
                'dropped_budget': sum(o.dropped_budget for o in outlets),
                'dropped_link': sum(o.dropped_link for o in outlets),
                'accepted': self.accepted, 'rejected': self.rejected, 'audit_written': self.audit.written,
                'audit_lost': self.audit.lost, 'audit_problem': self.audit.problem}
            if self.connections:
                await loop.run_in_executor(None, self.refresh_photographs)
            await asyncio.sleep(1.0)

    # ---- downloads -------------------------------------------------------------------------------------

    def runs(self):
        """The runs in the recon folder, newest first. Worker thread."""
        root = os.path.expanduser(self.settings['recon.root'])
        found = []
        if os.path.isdir(root):
            for name in os.listdir(root):
                try:
                    found.append({'run': name, 'written': os.path.getmtime(os.path.join(root, name, 'objects.json'))})
                except OSError:
                    continue
        found.sort(key=lambda entry: -entry['written'])
        return found

    def run_asked_for(self, run):
        """The run a download is about: the one named, else the one the object map is on, else the newest."""
        if run:
            return run
        current = self.ros.photographs()[0]
        if current:
            return current
        found = self.runs()
        return found[0]['run'] if found else ''

    async def paced(self, source):
        """A file in pieces, no faster than the share of the budget a download may use."""
        loop = asyncio.get_event_loop()
        try:
            while True:
                data = await loop.run_in_executor(None, source.read, CHUNK)
                if not data:
                    return
                self.budget.spend(len(data), self.clock())
                self.total.add(len(data), self.clock())
                yield data
                await asyncio.sleep(len(data) * 8.0 / (self.settings['export.share'] * self.settings['budget_bps']))
        finally:
            source.close()
