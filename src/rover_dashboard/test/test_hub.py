"""What a browser is sent and what is taken from it, against a stand-in for the ROS half and a stand-in for
the WebSocket. No web server is needed: these tests run on any computer."""
import asyncio
import concurrent.futures
import json
import logging
import os
import time
import types


from rover_dashboard import command_gate, hub, protocol, ros_side, streams


class StandInRos:
    """What the web half uses of the ROS half, without ROS."""

    def __init__(self, gate, **changed):
        self.gate = gate
        self.settings = {name: entry[0] for name, entry in ros_side.TABLE.items()}
        self.settings.update(changed)
        self.sources = {'health': streams.Source(), 'numbers': streams.Source(), 'big': streams.Source()}
        self.sources['health'].put({'components': {}, 'topics': [], 'remote': {}}, 0.0, time.monotonic())
        self.wanted, self.own, self.remote, self.link_report = [], [], [], None
        self.remote_answer = ''
        self.driven, self.released, self.science = [], [], []
        self.drive_answer, self.release_answer, self.science_answer = '', False, ('', {})
        self.pictures = {}

    def feeds(self):
        def numbers():
            _, item, stamp, _ = self.sources['numbers'].latest
            return None if item is None else (stamp, None, item)

        def big():
            _, item, stamp, _ = self.sources['big'].latest
            return None if item is None else (stamp, {'w': 1, 'h': 1}, item)
        feeds = {name: ((streams.Source(),), lambda: None) for name in protocol.SWITCHABLE if name != 'photo'}
        feeds['cloud'] = ((streams.Source(),), lambda: None)
        feeds['diagnostics'] = ((self.sources['numbers'],), numbers)
        feeds['rgb'] = ((self.sources['big'],), big)
        return feeds

    def call(self, function, *arguments):
        future = concurrent.futures.Future()
        future.set_result(function(*arguments))
        return future

    def set_own(self, name, value):
        self.own.append((name, value))
        self.settings[name] = value
        return ''

    def set_mode(self, mode, source):
        self.gate.set(mode, source)
        return ''

    def set_remote(self, node, parameter, value, done):
        self.remote.append((node, parameter, value))
        done(self.remote_answer)

    def want(self, stream):
        self.wanted.append(stream)

    def drive_request(self, who, kind, wanted):
        self.driven.append((who, kind, wanted))
        return self.drive_answer

    def release_browser(self, who, why):
        self.released.append((who, why))
        return self.release_answer

    def manipulator_request(self, who, wanted):
        self.arm_asked = getattr(self, 'arm_asked', []) + [(who, wanted)]
        return getattr(self, 'arm_answer', '')

    def release_manipulator(self, who, why):
        return getattr(self, 'arm_release_answer', False)

    def science_request(self, wanted):
        self.science.append(wanted)
        return self.science_answer

    def photographs(self):
        return 'run_a', dict(self.pictures)

    def get_logger(self):
        return logging.getLogger('test')


class Socket:
    """A browser's end of the WebSocket."""

    def __init__(self):
        self.inbox, self.sent, self.closed = asyncio.Queue(), [], False
        self.client = types.SimpleNamespace(host='10.0.0.2', port=5000)

    async def accept(self):
        pass

    async def receive(self):
        return await self.inbox.get()

    async def send_bytes(self, data):
        self.sent.append(protocol.unpack(data))

    async def close(self):
        self.closed = True

    def frames(self, stream):
        return [frame for frame in self.sent if frame['stream'] == stream]

    async def until(self, found, wait_s=3.0):
        end = time.monotonic() + wait_s
        while time.monotonic() < end:
            result = found()
            if result:
                return result
            await asyncio.sleep(0.005)
        raise AssertionError('nothing came in %.0f s' % wait_s)

    async def ask(self, **request):
        """Send a request and wait for its answer."""
        await self.inbox.put({'type': 'websocket.receive', 'text': json.dumps(request)})
        stream = 'pong' if request['t'] == 'ping' else 'reply'
        return (await self.until(lambda: [f for f in self.frames(stream)
                                          if f['payload'].get('id') == request['id']]))[0]['payload']

    async def say(self, **message):
        await self.inbox.put(dict(message, type='websocket.receive'))

    async def status(self):
        count = len(self.frames('status'))
        return (await self.until(lambda: self.frames('status')[count:]))[-1]['payload']


def session(scenario, tmp_path, mode='RECON', reports=False, **changed):
    """Run scenario(socket, made) against a hub with one browser connected; returns what was made.
    With reports the browser tells five times a second what has arrived, as a real one does twice."""
    gate = command_gate.Gate(mode)
    ros = StandInRos(gate, **dict({'recon.root': str(tmp_path / 'recon'), 'rate.status': 25.0}, **changed))
    audit = command_gate.Audit(str(tmp_path / 'audit'))
    made = {'gate': gate, 'ros': ros, 'audit': audit, 'hub': hub.Hub(ros, gate, audit)}

    async def run():
        socket = Socket()
        serving = asyncio.ensure_future(made['hub'].serve(socket))
        housekeeping = asyncio.ensure_future(made['hub'].keep_house())      # the web server starts it
        try:
            await socket.until(lambda: socket.frames('status'))
            made['connection'] = next(iter(made['hub'].connections))

            async def report():
                number = 100000
                while reports:
                    number += 1
                    await socket.say(text=json.dumps({'t': 'ping', 'id': number, 'rx': made['connection'].link.sent}))
                    await asyncio.sleep(0.2)
            reporting = asyncio.ensure_future(report())
            await scenario(socket, made)
        finally:
            reporting.cancel()
            housekeeping.cancel()
            await socket.inbox.put({'type': 'websocket.disconnect'})
            await asyncio.wait_for(serving, 3.0)
        made['socket'] = socket
    asyncio.run(run())
    audit.close()
    made['trail'] = []
    folder = str(tmp_path / 'audit')
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        made['trail'] += [json.loads(line) for line in open(os.path.join(folder, name))]
    return made


def test_a_browser_is_greeted_and_then_sent_the_overview(tmp_path):
    async def scenario(socket, made):
        first = socket.sent[0]
        assert first['stream'] == 'hello' and first['payload']['title'] == 'VYOMI'
        assert first['payload']['streams']['map_grid'] == [protocol.NUMBER['map_grid'], protocol.KIND_PNG]
        assert 'scan' not in first['payload']['streams'] and 'fused' not in first['payload']['streams']
        assert 'jpeg.quality' in first['payload']['settings'] and 'port' not in first['payload']['settings']
        assert first['payload']['modes'] == ['TELEOP', 'RECON', 'AUTONOMOUS']
        status = await socket.status()
        assert status['mode'] == 'RECON' and status['read_only'] is False
        assert status['link']['budget_bps'] == 2000000.0 and status['link']['clients'] == 1
        assert status['link']['streams']['rgb']['on'] is False
        assert status['link']['streams']['costmap']['on'] is True and status['link']['streams']['mapping']['on']
        assert status['health'] == {'components': {}, 'topics': [], 'remote': {}}
    made = session(scenario, tmp_path)
    assert made['socket'].closed and not made['hub'].connections
    assert [line['type'] for line in made['trail']] == ['connect', 'disconnect']


def test_a_ping_is_answered_and_reports_what_arrived(tmp_path):
    async def scenario(socket, made):
        answer = await socket.ask(t='ping', id=41, rx=10)
        assert answer['ok'] is True and abs(answer['time'] - time.time()) < 5.0
        assert made['connection'].link.arrived == 10
    session(scenario, tmp_path)


def test_only_the_newest_item_of_a_stream_is_sent(tmp_path):
    async def scenario(socket, made):
        source = made['ros'].sources['numbers']
        source.put({'n': 1}, 1.0, 0.0)
        await socket.until(lambda: socket.frames('diagnostics'))
        for number in range(2, 30):                     # 28 more arrive within the stream's half second
            source.put({'n': number}, float(number), 0.0)
        later = (await socket.until(lambda: socket.frames('diagnostics')[1:]))[0]
        assert later['payload'] == {'n': 29} and later['sequence'] == 29 and later['stamp'] == 29.0
        outlet = made['connection'].outlets['diagnostics']
        assert outlet.skipped == 27 and outlet.frames == 2
    session(scenario, tmp_path, **{'rate.diagnostics': 2.0})


def test_requests_are_acted_on_outside_autonomous(tmp_path):
    async def scenario(socket, made):
        assert await socket.ask(t='setting', id=1, name='jpeg.quality', value=70) == {
            't': 'setting', 'id': 1, 'ok': True, 'reason': ''}
        assert made['ros'].own == [('jpeg.quality', 70)]
        assert (await socket.ask(t='streams', id=2, set={'rgb': True, 'costmap': False}))['ok'] is True
        now = (await socket.status())['link']['streams']
        assert now['rgb']['on'] is True and now['costmap']['on'] is False
        assert 'rgb' in made['ros'].wanted               # the picture is asked of the ROS half only now
        assert (await socket.ask(t='parameter', id=3, name='detector.confidence', value=0.6))['ok'] is True
        assert made['ros'].remote == [('rover_object_detection', 'confidence', 0.6)]
        assert (await socket.ask(t='mode', id=4, mode='TELEOP'))['ok'] is True and made['gate'].mode == 'TELEOP'
    made = session(scenario, tmp_path)
    assert [(line['type'], line['decision']) for line in made['trail']] == [
        ('connect', 'noted'), ('setting', 'accepted'), ('streams', 'accepted'), ('parameter', 'accepted'),
        ('mode', 'accepted'), ('disconnect', 'noted')]


def test_requests_outside_their_limits_are_refused_and_change_nothing(tmp_path):
    async def scenario(socket, made):
        answer = await socket.ask(t='setting', id=1, name='jpeg.quality', value=500)
        assert answer['ok'] is False and 'outside 10 .. 95' in answer['reason']
        assert (await socket.ask(t='setting', id=2, name='port', value=80))['ok'] is False
        assert (await socket.ask(t='parameter', id=3, name='detector.model_path', value=1))['ok'] is False
        await socket.say(text='this is not JSON')
        assert (await socket.until(lambda: [f for f in socket.frames('reply')
                                            if f['payload']['reason'] == 'not JSON']))
        await socket.say(bytes=b'\x00\x01')
        assert (await socket.until(lambda: [f for f in socket.frames('reply')
                                            if 'text frames' in f['payload']['reason']]))
        made['ros'].remote_answer = 'confidence: 0.9 is outside what the model was tested with'
        answer = await socket.ask(t='parameter', id=4, name='detector.confidence', value=0.9)
        assert answer['ok'] is False and 'tested with' in answer['reason']     # the node itself said no
    made = session(scenario, tmp_path)
    assert made['ros'].own == [] and made['hub'].rejected == 5
    assert [line['decision'] for line in made['trail']].count('rejected') == 5


WRITES = [dict(t='setting', name='jpeg.quality', value=70), dict(t='setting', name='budget_bps', value=1e6),
          dict(t='streams', set={'rgb': True}), dict(t='parameter', name='detector.confidence', value=0.6),
          dict(t='mode', mode='TELEOP'), dict(t='cloud'), dict(t='drive', keys=['forward']),
          dict(t='arm', on=True), dict(t='arm', on=False), dict(t='speed', level=2),
          dict(t='science', action='site', name='rim')]


def test_autonomous_rejects_every_write_and_still_answers_the_ping(tmp_path):
    async def scenario(socket, made):
        status = await socket.status()
        assert status['mode'] == 'AUTONOMOUS' and status['read_only'] is True
        made['before'] = dict(made['ros'].settings)
        for number, write in enumerate(WRITES):
            answer = await socket.ask(id=number, **write)
            assert answer['ok'] is False and 'AUTONOMOUS' in answer['reason'], write
            assert answer['id'] == number and answer['t'] == write['t']
        assert (await socket.ask(t='ping', id=99, rx=0))['ok'] is True
        assert (await socket.status())['link']['streams']['rgb']['on'] is False
    made = session(scenario, tmp_path, mode='AUTONOMOUS')
    assert made['ros'].settings == made['before'] and made['ros'].own == [] and made['ros'].remote == []
    assert made['ros'].driven == [] and made['ros'].science == []       # not a key, not an arming, no record
    assert made['gate'].mode == 'AUTONOMOUS' and 'rgb' not in made['ros'].wanted
    rejected = [line for line in made['trail'] if line['decision'] == 'rejected']
    assert len(rejected) == len(WRITES) and all('AUTONOMOUS' in line['reason'] for line in rejected)
    assert [json.loads(line['message']) for line in rejected] == [dict(w, id=n) for n, w in enumerate(WRITES)]
    assert [line['type'] for line in made['trail'] if line['decision'] == 'accepted'] == ['ping']


def test_a_browser_can_enter_autonomous_but_not_leave_it(tmp_path):
    async def scenario(socket, made):
        assert (await socket.ask(t='mode', id=1, mode='AUTONOMOUS'))['ok'] is True
        assert (await socket.ask(t='mode', id=2, mode='RECON'))['ok'] is False
        assert made['gate'].mode == 'AUTONOMOUS'
        made['gate'].set('TELEOP', 'parameter')         # on the rover
        assert (await socket.ask(t='mode', id=3, mode='RECON'))['ok'] is True
    session(scenario, tmp_path)


def test_pictures_stay_inside_the_budget_and_the_overview_keeps_coming(tmp_path):
    """Pictures of 30 kB are made 50 times a second; the stream may send 30 a second (7 Mbit/s); the budget
    is 800 kbit/s. What goes out must fit the budget, and the status must not starve."""
    async def scenario(socket, made):
        assert (await socket.ask(t='streams', id=1, set={'rgb': True}))['ok'] is True
        source, picture = made['ros'].sources['big'], bytes(30000)
        started = time.monotonic()
        while time.monotonic() - started < 3.0:
            source.put(picture, time.time(), time.monotonic())
            await asyncio.sleep(0.02)
        made['seconds'] = time.monotonic() - started
    made = session(scenario, tmp_path, reports=True,
                   **{'budget_bps': 800000.0, 'rate.rgb': 30.0, 'rate.status': 2.0})
    socket, outlet = made['socket'], made['connection'].outlets['rgb']
    pictures = socket.frames('rgb')
    sent_bits = 8 * sum(len(frame['payload']) for frame in pictures)
    assert sent_bits / made['seconds'] <= 800000.0 * 1.25      # the bucket starts full: half a second extra
    assert 6 <= len(pictures) <= 14                             # about 3.3 a second of 30 000 bytes fit
    assert outlet.dropped_budget > 20 and outlet.skipped > 20   # the rest was never sent, and is counted
    assert len(socket.frames('status')) >= 5                    # 2 a second for 3 seconds, budget or not
    sequences = [frame['sequence'] for frame in pictures]
    assert sequences == sorted(sequences) and len(set(sequences)) == len(sequences)


def test_a_link_that_does_not_report_arrivals_is_not_flooded(tmp_path):
    """The browser stops reporting what arrived (a link that stalls): one second later only the overview is
    sent, and the pictures start again when the browser reports."""
    async def scenario(socket, made):
        assert (await socket.ask(t='streams', id=1, set={'rgb': True}))['ok'] is True
        source, picture = made['ros'].sources['big'], bytes(20000)

        async def feed(seconds):
            started = time.monotonic()
            while time.monotonic() - started < seconds:
                source.put(picture, time.time(), time.monotonic())
                await asyncio.sleep(0.02)
        await feed(0.6)
        assert len(socket.frames('rgb')) >= 5                   # they come while nothing has waited long
        await feed(1.0)                                         # by now the first frame has waited over 1 s
        stalled = len(socket.frames('rgb'))
        await feed(1.0)
        assert len(socket.frames('rgb')) == stalled             # nothing more is piled on
        assert made['connection'].outlets['rgb'].dropped_link > 0
        status_before = len(socket.frames('status'))
        await feed(0.5)
        assert len(socket.frames('status')) > status_before     # the overview still comes
        assert socket.frames('status')[-1]['payload']['link']['waiting_s'] > 1.0
        await socket.ask(t='ping', id=5, rx=made['connection'].link.sent)
        await feed(0.5)
        assert len(socket.frames('rgb')) > stalled              # and the pictures come back
    session(scenario, tmp_path, **{'budget_bps': 8e6, 'link.backlog_s': 1.0, 'rate.rgb': 30.0})


def test_a_point_cloud_is_given_up_when_no_depth_image_comes(tmp_path, monkeypatch):
    monkeypatch.setattr(hub, 'CLOUD_WAIT_S', 0.3)

    async def scenario(socket, made):
        assert (await socket.ask(t='cloud', id=1))['ok'] is True
        assert 'cloud' in made['ros'].wanted
        again = await socket.ask(t='cloud', id=2)
        assert again['ok'] is False and 'every' in again['reason']
        gave_up = await socket.until(lambda: [f for f in socket.frames('reply') if f['payload']['t'] == 'cloud'
                                              and 'no depth image' in f['payload']['reason']])
        assert gave_up and made['connection'].outlets['cloud'].enabled is False
    session(scenario, tmp_path)


def test_the_small_photograph_of_an_object_is_sent_once_per_version(tmp_path):
    import cv2
    import numpy as np
    folder = tmp_path / 'recon' / 'run_a' / 'images'
    folder.mkdir(parents=True)
    path = str(folder / 'object_001_hammer.jpg')
    cv2.imwrite(path, (np.random.default_rng(5).random((360, 640, 3)) * 255).astype(np.uint8))

    async def scenario(socket, made):
        made['ros'].pictures = {1: path, 2: '/etc/hostname', 3: str(folder / 'missing.jpg')}
        photo = (await socket.until(lambda: socket.frames('photo'), 4.0))[0]
        assert photo['description']['id'] == 1 and photo['description']['run'] == 'run_a'
        assert photo['description']['w'] == 320 and photo['payload'][:2] == b'\xff\xd8'
        await asyncio.sleep(1.3)
        assert len(socket.frames('photo')) == 1         # not again, and nothing from outside the recon folder
        os.utime(path, (time.time() + 10, time.time() + 10))    # the object map wrote a better photograph
        assert len(await socket.until(lambda: socket.frames('photo')[1:], 4.0)) == 1
    session(scenario, tmp_path, reports=True)


def test_one_bad_message_does_not_stop_a_stream(tmp_path):
    async def scenario(socket, made):
        source = made['ros'].sources['numbers']
        source.put({'x': float('nan')}, 1.0, 0.0)       # cannot be sent as JSON
        await asyncio.sleep(0.2)
        assert socket.frames('diagnostics') == []
        source.put({'x': 1.0}, 2.0, 0.0)
        assert (await socket.until(lambda: socket.frames('diagnostics')))[0]['payload'] == {'x': 1.0}
    session(scenario, tmp_path, **{'rate.diagnostics': 30.0})


def test_a_browser_that_falls_silent_is_let_go(tmp_path, monkeypatch):
    """The web server does not always say that a connection has ended. A browser pings twice a second."""
    monkeypatch.setattr(hub, 'SILENT_S', 0.6)

    async def scenario(socket, made):
        for number in range(5):                         # while it is heard it stays, however long
            assert (await socket.ask(t='ping', id=number, rx=0))['ok'] is True
            await asyncio.sleep(0.2)
        assert len(made['hub'].connections) == 1
        frames = len(socket.sent)
        await asyncio.sleep(1.2)                        # silence
        assert len(made['hub'].connections) == 0 and socket.closed
        frames = len(socket.sent)
        await asyncio.sleep(0.3)
        assert len(socket.sent) == frames               # and nothing more is sent to it
    made = session(scenario, tmp_path)
    gone = [line for line in made['trail'] if line['type'] == 'disconnect']
    assert len(gone) == 1 and 'nothing heard' in gone[0]['reason']


def test_key_reports_are_written_down_and_answered_once_per_change(tmp_path):
    """A browser repeats the keys it holds 10 times a second: the trail gets the changes, with the number of
    repeats, and the browser an answer only when the answer changes."""
    async def scenario(socket, made):
        for number in range(5):
            await socket.say(text=json.dumps({'t': 'drive', 'id': 100 + number, 'keys': ['forward']}))
        await socket.say(text=json.dumps({'t': 'drive', 'id': 200, 'keys': []}))
        await socket.until(lambda: len(made['ros'].driven) == 6)
        made['ros'].drive_answer = 'another browser drives (10.0.0.9:4000)'
        await socket.say(text=json.dumps({'t': 'drive', 'id': 300, 'keys': ['left']}))
        await socket.say(text=json.dumps({'t': 'drive', 'id': 301, 'keys': ['left']}))
        await socket.until(lambda: len(made['ros'].driven) == 8)
        answers = await socket.until(lambda: [f['payload'] for f in socket.frames('reply')
                                              if f['payload']['t'] == 'drive'][2:] or None)
        made['answers'] = [f['payload'] for f in socket.frames('reply') if f['payload']['t'] == 'drive']
        assert answers
    made = session(scenario, tmp_path)
    assert [entry[2] for entry in made['ros'].driven][:2] == [{'keys': ['forward']}] * 2
    assert [(a['id'], a['ok']) for a in made['answers']] == [(100, True), (200, True), (300, False)]
    assert 'another browser' in made['answers'][2]['reason']
    drives = [line for line in made['trail'] if line['type'] == 'drive']
    assert [(json.loads(line['message'])['keys'], line['decision'], line.get('repeats')) for line in drives] == [
        (['forward'], 'accepted', None), ([], 'accepted', 4), (['left'], 'rejected', None)]
    assert [line for line in made['trail'] if line['type'] == 'disconnect'][0]['drive_repeats'] == 1
    assert made['hub'].accepted == 6 and made['hub'].rejected == 2


def test_arming_and_speed_go_to_the_drive_and_its_answer_comes_back(tmp_path):
    async def scenario(socket, made):
        assert (await socket.ask(t='arm', id=1, on=True))['ok'] is True
        made['ros'].drive_answer = 'the Teensy does not answer: cannot arm'
        answer = await socket.ask(t='arm', id=2, on=True)
        assert answer['ok'] is False and 'does not answer' in answer['reason']
        made['ros'].drive_answer = ''
        assert (await socket.ask(t='speed', id=3, level=2))['ok'] is True
    made = session(scenario, tmp_path)
    assert [(kind, wanted) for _, kind, wanted in made['ros'].driven] == [
        ('arm', {'on': True}), ('arm', {'on': True}), ('speed', {'level': 2})]
    assert [(line['type'], line['decision']) for line in made['trail'] if line['type'] in ('arm', 'speed')] == [
        ('arm', 'accepted'), ('arm', 'rejected'), ('speed', 'accepted')]


def test_a_browser_that_goes_away_releases_the_drive_and_the_trail_says_so(tmp_path):
    async def scenario(socket, made):
        made['ros'].release_answer = True
        hello = socket.frames('hello')[0]['payload']
        assert hello['you'] == '10.0.0.2:5000' and hello['topics']['drive_video'] == '/webcam/image_raw/compressed'
    made = session(scenario, tmp_path)
    assert made['ros'].released == [('10.0.0.2:5000', 'connection closed')]
    gone = [line for line in made['trail'] if line['type'] == 'disconnect'][0]
    assert 'stopped and disarmed' in gone['drive']


def test_what_is_held_of_the_robot_arm_is_written_down_once_per_change(tmp_path):
    """As the drive keys: the ARM page repeats what it holds 10 times a second; the trail gets the changes.
    ENABLE and the speed level are written down and answered every time."""
    async def scenario(socket, made):
        assert (await socket.ask(t='manipulator', id=1, action='enable', on=True))['ok'] is True
        for number in range(4):
            await socket.say(text=json.dumps({'t': 'manipulator', 'id': 100 + number, 'action': 'jog',
                                              'held': [[1, 1]]}))
        await socket.say(text=json.dumps({'t': 'manipulator', 'id': 200, 'action': 'jog', 'held': []}))
        await socket.until(lambda: len(made['ros'].arm_asked) == 6)
        made['ros'].arm_answer = 'another browser moves the arm (10.0.0.9:4000)'
        answer = await socket.ask(t='manipulator', id=300, action='speed', level=4)
        assert answer['ok'] is False and 'another browser' in answer['reason']
        made['ros'].arm_release_answer = True
    made = session(scenario, tmp_path)
    assert [wanted for _, wanted in made['ros'].arm_asked] == [
        {'action': 'enable', 'on': True}] + [{'action': 'jog', 'held': [(1, 1)]}] * 4 + [
        {'action': 'jog', 'held': []}, {'action': 'speed', 'level': 4}]
    lines = [line for line in made['trail'] if line['type'] == 'manipulator']
    assert [(json.loads(line['message'])['action'], line['decision'], line.get('repeats')) for line in lines] == [
        ('enable', 'accepted', None), ('jog', 'accepted', None), ('jog', 'accepted', 3), ('speed', 'rejected', None)]
    answers = [f['payload'] for f in made['socket'].frames('reply') if f['payload']['t'] == 'manipulator']
    assert [(a['id'], a['ok']) for a in answers] == [(1, True), (100, True), (200, True), (300, False)]
    gone = [line for line in made['trail'] if line['type'] == 'disconnect'][0]
    assert 'stopped and disabled' in gone['manipulator'] and 'drive' not in gone


def test_autonomous_takes_no_request_for_the_robot_arm(tmp_path):
    async def scenario(socket, made):
        for number, request in enumerate(({'action': 'enable', 'on': True}, {'action': 'jog', 'held': [[0, 1]]},
                                          {'action': 'speed', 'level': 1})):
            answer = await socket.ask(t='manipulator', id=number + 1, **request)
            assert answer['ok'] is False and 'AUTONOMOUS' in answer['reason']
    made = session(scenario, tmp_path, mode='AUTONOMOUS')
    assert not hasattr(made['ros'], 'arm_asked')


def test_an_abex_request_is_done_in_a_worker_and_answered_with_what_was_made(tmp_path):
    async def scenario(socket, made):
        made['ros'].science_answer = ('', {'site': 3, 'position': 'GNSS fix'})
        answer = await socket.ask(t='science', id=1, action='site', name='crater rim')
        assert answer['ok'] is True and answer['site'] == 3
        made['ros'].science_answer = ('no picture from the drive camera in the last second', {})
        answer = await socket.ask(t='science', id=2, action='photo', site=3)
        assert answer['ok'] is False and 'drive camera' in answer['reason']
    made = session(scenario, tmp_path)
    assert made['ros'].science == [{'action': 'site', 'name': 'crater rim'}, {'action': 'photo', 'site': 3}]
    science = [line for line in made['trail'] if line['type'] == 'science']
    assert [line['decision'] for line in science] == ['accepted', 'accepted', 'noted']
    assert 'not done' in science[2]['reason']


def test_the_drive_camera_is_asked_for_only_while_a_browser_shows_it(tmp_path):
    async def scenario(socket, made):
        assert 'drive_video' not in made['ros'].wanted
        assert (await socket.ask(t='streams', id=1, set={'drive_video': True, 'drive': True}))['ok'] is True
        await socket.until(lambda: 'drive_video' in made['ros'].wanted)
    session(scenario, tmp_path)
