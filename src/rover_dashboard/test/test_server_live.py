"""The web server as it ships: uvicorn, FastAPI and wsproto on a real port of this computer, a stand-in for
the ROS half behind it, and the check tool's own WebSocket client in front. The tests of test_server.py go
through Starlette's test client and never open a socket; these do. Needs FastAPI (skipped without it)."""
import asyncio
import json
import socket
import threading
import time
import urllib.error
import urllib.request

import pytest

from rover_dashboard import command_gate, dashboard_check, protocol

try:
    from rover_dashboard import server
    from test_server import StandIn
except ImportError:
    server = StandIn = None

pytestmark = pytest.mark.skipif(server is None, reason='FastAPI is not installed')


@pytest.fixture
def live(tmp_path):
    """A running web server: (address, what was made). mode and web root can be given before it starts."""
    running = {}

    def start(mode='RECON', web_root=None):
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
        gate = command_gate.Gate(mode)
        ros = StandIn(gate, **{'recon.root': str(tmp_path / 'recon'), 'rate.status': 20.0})
        audit = command_gate.Audit(str(tmp_path / 'audit'))
        hub = server.Hub(ros, gate, audit)
        web = server.web_server(server.application(hub, web_root or str(tmp_path / 'no_frontend')), '127.0.0.1', port)
        hub.stopping = lambda: web.should_exit
        thread = threading.Thread(target=web.run, daemon=True)
        thread.start()
        end = time.monotonic() + 10.0
        while not web.started and time.monotonic() < end:
            time.sleep(0.02)
        assert web.started, 'the web server did not start'
        running.update(web=web, thread=thread, audit=audit, gate=gate, ros=ros, hub=hub)
        return '127.0.0.1:%d' % port, running
    yield start
    if running:
        running['web'].should_exit = True
        running['thread'].join(10.0)
        running['audit'].close()


def run(coroutine):
    return asyncio.new_event_loop().run_until_complete(asyncio.wait_for(coroutine, 20.0))


def test_a_websocket_opens_and_brings_the_greeting_the_overview_and_an_answer(live):
    address, made = live()

    async def talk():
        async with dashboard_check.Socket('ws://%s/ws' % address) as browser:
            first = protocol.unpack(await browser.recv())
            assert first['stream'] == 'hello' and first['payload']['protocol'] == protocol.VERSION
            await browser.send(json.dumps({'t': 'ping', 'id': 7, 'rx': 100}))
            seen = {}
            while not {'status', 'pong'} <= set(seen):
                frame = protocol.unpack(await browser.recv())
                seen[frame['stream']] = frame['payload']
            return seen
    seen = run(talk())
    assert seen['pong']['id'] == 7 and seen['pong']['ok'] is True
    assert seen['status']['mode'] == 'RECON' and seen['status']['link']['clients'] == 1


def test_a_large_binary_frame_arrives_whole(live):
    """A picture is tens of kilobytes: more than one TCP segment and a 64-bit length field is not needed, a
    16-bit one is. Sent as the diagnostics stream of the stand-in, which passes on what it is given."""
    address, made = live()
    made['ros'].settings['rate.diagnostics'] = 30.0
    payload = {'filling': 'x' * 70000}

    async def talk():
        async with dashboard_check.Socket('ws://%s/ws' % address) as browser:
            made['ros'].sources['numbers'].put(payload, 12.5, time.monotonic())
            while True:
                frame = protocol.unpack(await browser.recv())
                if frame['stream'] == 'diagnostics':
                    return frame
    frame = run(talk())
    assert frame['payload'] == payload and frame['stamp'] == 12.5


def test_the_check_tool_passes_against_the_real_server_and_sees_the_lock(live):
    address, made = live()
    hello, status, received, rtts, answers, measured = run(
        dashboard_check.listen('ws://%s/ws' % address, 1.0, True, []))
    lines, passed = dashboard_check.judge(measured, received, status['link']['budget_bps'], rtts, answers, 'no',
                                          status)
    assert passed, '\n'.join(lines)
    assert len(rtts) >= 1 and max(rtts) < 1.0 and 'status' in received
    made['gate'].set('AUTONOMOUS', 'test')
    hello, status, received, rtts, answers, measured = run(
        dashboard_check.listen('ws://%s/ws' % address, 0.5, True, []))
    lines, passed = dashboard_check.judge(measured, received, status['link']['budget_bps'], rtts, answers, 'yes',
                                          status)
    assert passed, '\n'.join(lines)
    assert answers and all(answer['ok'] is False for _, answer in answers)
    assert made['ros'].own == [('jpeg.quality', 50), ('budget_bps', 2000000.0)]     # only what RECON allowed


def test_pages_and_downloads_are_served_over_http(live, tmp_path):
    web_root = tmp_path / 'web'
    (web_root / 'assets').mkdir(parents=True)
    (web_root / 'index.html').write_text('<html>the page</html>')
    (web_root / 'assets' / 'app.js').write_text('the program')
    address, made = live(web_root=str(web_root))
    with urllib.request.urlopen('http://%s/' % address, timeout=5) as answer:
        assert answer.status == 200 and b'the page' in answer.read()
        assert answer.headers['cache-control'] == 'no-cache'
    with urllib.request.urlopen('http://%s/assets/app.js' % address, timeout=5) as answer:
        assert answer.read() == b'the program'
    with urllib.request.urlopen('http://%s/api/recon/runs' % address, timeout=5) as answer:
        assert json.loads(answer.read()) == {'current': '', 'runs': []}
    with pytest.raises(urllib.error.HTTPError) as refused:
        urllib.request.urlopen('http://%s/api/recon/export.zip?run=..' % address, timeout=5)
    assert refused.value.code == 404


def test_a_browser_that_goes_away_without_a_goodbye_is_forgotten(live, monkeypatch):
    """The connection simply ends: this web server does not report it, the hub's own watch does."""
    from rover_dashboard import hub
    monkeypatch.setattr(hub, 'SILENT_S', 1.0)
    address, made = live()

    async def come_and_go():
        async with dashboard_check.Socket('ws://%s/ws' % address) as browser:
            await browser.recv()
            assert len(made['hub'].connections) == 1
    run(come_and_go())
    end = time.monotonic() + 5.0
    while made['hub'].connections and time.monotonic() < end:
        time.sleep(0.05)
    assert not made['hub'].connections
