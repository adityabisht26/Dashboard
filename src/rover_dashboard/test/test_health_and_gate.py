"""Connected / Warning / Error / Disconnected, the mission mode lock, and the audit trail."""
import json
import os
import time

import pytest

from rover_dashboard import command_gate, health, protocol

SETTINGS = {'budget_bps': (50000.0, 1e8), 'jpeg.quality': (10, 95)}
REMOTE = {'detector.confidence': ('rover_object_detection', 'confidence', 0.05, 0.95)}


def test_a_watch_measures_rate_and_age():
    watch = health.Watch(10.0)
    assert watch.rate(0.0) == 0.0 and watch.age(0.0) is None
    for step in range(50):
        watch.on_message(step * 0.1, 0.02)
    assert watch.rate(4.95) == pytest.approx(10.0, abs=0.6)
    assert watch.age(5.4) == pytest.approx(0.5)
    assert watch.total == 50 and watch.latency_s == 0.02
    assert watch.rate(100.0) == 0.0


def test_a_watch_does_not_understate_the_rate_in_its_first_second():
    watch = health.Watch(10.0)
    for step in range(6):
        watch.on_message(step * 0.1)
    assert 9.0 < watch.rate(0.55) < 13.0


@pytest.mark.parametrize('total, age, rate, expected, publishers, state', [
    (0, None, 0.0, 10.0, 0, health.DISCONNECTED),       # nobody publishes
    (0, None, 0.0, 10.0, 1, health.ERROR),              # a publisher, but nothing comes (closed gate, QoS)
    (500, 0.05, 10.0, 10.0, 1, health.CONNECTED),
    (500, 0.05, 7.9, 10.0, 1, health.WARNING),          # below 80 % of the expected rate
    (500, 1.5, 10.0, 10.0, 1, health.ERROR),            # stale
    (500, 6.0, 0.0, 10.0, 1, health.DISCONNECTED),      # lost
    (500, 2.5, 1.0, 1.0, 1, health.CONNECTED),          # a slow topic is not stale after one second ...
    (500, 3.5, 1.0, 1.0, 1, health.ERROR),              # ... but after three of its periods
    (3, 40.0, 0.0, 0.0, 1, health.CONNECTED),           # sent on change: no rate is asked of it
    (0, None, 0.0, 0.0, 1, health.CONNECTED),
    (3, 40.0, 0.0, 0.0, 0, health.DISCONNECTED),
])
def test_the_state_of_a_topic(total, age, rate, expected, publishers, state):
    assert health.topic_state(total, age, rate, expected, publishers)[0] == state


def test_the_state_of_a_node_follows_its_diagnostics():
    assert health.node_state(0, 0.5, 'fine') == (health.CONNECTED, 'fine')
    assert health.node_state(1, 0.5, 'slow')[0] == health.WARNING
    assert health.node_state(2, 0.5, 'gate closed') == (health.ERROR, 'gate closed')
    assert health.node_state(3, 0.5, 'stale')[0] == health.ERROR
    assert health.node_state(0, 9.0, 'fine')[0] == health.DISCONNECTED


def test_a_component_is_as_bad_as_its_worst_part():
    parts = [('odometry', health.CONNECTED, '10.0 Hz'), ('rover_depth_camera', health.WARNING, 'tilted'),
             ('terrain_obstacles', health.CONNECTED, '10.0 Hz')]
    assert health.worst(parts) == (health.WARNING, 'rover_depth_camera: tilted')
    assert health.worst(parts[:1]) == (health.CONNECTED, '10.0 Hz')
    assert health.worst([])[0] == health.DISCONNECTED


def test_a_backend_that_hears_none_of_the_nodes_that_are_there_notices_it():
    # no other node is there: nothing to hear, so nothing is wrong with the hearing
    assert not health.unheard(None, -1e9, 100.0, 10.0)
    # nodes appeared 4 s ago: they are given time
    assert not health.unheard(96.0, -1e9, 100.0, 10.0)
    # there for 11 s and never heard
    assert health.unheard(89.0, -1e9, 100.0, 10.0)
    # heard 3 s ago
    assert not health.unheard(20.0, 97.0, 100.0, 10.0)
    # heard once, then nothing for 12 s although they are still there
    assert health.unheard(20.0, 88.0, 100.0, 10.0)
    # they went and came back 2 s ago: the old silence does not count
    assert not health.unheard(98.0, 50.0, 100.0, 10.0)


def test_autonomous_refuses_everything_but_the_ping():
    gate = command_gate.Gate('RECON')
    assert not gate.read_only
    assert all(gate.refusal(kind) == '' for kind in protocol.REQUESTS)
    assert gate.set('AUTONOMOUS', 'test') and gate.read_only
    assert gate.refusal('ping') == ''
    for kind in protocol.REQUESTS:
        if kind != 'ping':
            assert 'AUTONOMOUS' in gate.refusal(kind), kind
    assert not gate.set('AUTONOMOUS', 'again')
    with pytest.raises(ValueError):
        gate.set('PARTY', 'test')


def test_every_request_type_is_either_harmless_or_locked():
    """A new request type is locked in AUTONOMOUS unless it is put on the list of harmless ones."""
    gate = command_gate.Gate('AUTONOMOUS')
    assert [kind for kind in protocol.REQUESTS if not gate.refusal(kind)] == list(command_gate.HARMLESS)


def checked(kind, **request):
    return command_gate.checked(kind, dict(request, t=kind), SETTINGS, REMOTE)


def test_requests_are_reduced_to_what_is_acted_on():
    assert checked('ping', id=4, rx=1000, extra='x') == {'id': 4, 'rx': 1000}
    assert checked('streams', set={'rgb': True, 'depth': False}) == {'set': {'rgb': True, 'depth': False}}
    assert checked('setting', name='jpeg.quality', value=70) == {'name': 'jpeg.quality', 'value': 70}
    assert checked('parameter', name='detector.confidence', value=0.5) == {
        'name': 'detector.confidence', 'node': 'rover_object_detection', 'parameter': 'confidence', 'value': 0.5}
    assert checked('mode', mode='RECON') == {'mode': 'RECON'}
    assert checked('cloud') == {}
    assert checked('drive', keys=['left', 'forward', 'left']) == {'keys': ['forward', 'left']}
    assert checked('drive', keys=[]) == {'keys': []}
    assert checked('arm', on=False) == {'on': False}
    assert checked('speed', level=3) == {'level': 3}
    assert checked('science', action='site', name='  crater rim ') == {'action': 'site', 'name': 'crater rim'}
    assert checked('science', action='panorama', site=2, run=True, heading=90) == {
        'action': 'panorama', 'site': 2, 'run': True, 'heading': 90}
    assert checked('science', action='panorama', site=2, run=False) == {
        'action': 'panorama', 'site': 2, 'run': False, 'heading': None}
    assert checked('science', action='note', site=1, text='dry, reddish') == {
        'action': 'note', 'site': 1, 'text': 'dry, reddish'}
    assert checked('science', action='expedition') == {'action': 'expedition'}


@pytest.mark.parametrize('kind, request_, problem', [
    ('streams', {}, 'no "set"'), ('streams', {'set': {'status': False}}, 'cannot be switched'),
    ('streams', {'set': {'rgb': 'yes'}}, 'neither true nor false'),
    ('setting', {'name': 'port', 'value': 80}, 'cannot be set from the browser'),
    ('setting', {'name': 'jpeg.quality', 'value': 5}, 'outside 10 .. 95'),
    ('setting', {'name': 'jpeg.quality', 'value': 'high'}, 'not a number'),
    ('setting', {'name': 'jpeg.quality', 'value': True}, 'not a number'),
    ('setting', {'name': 'budget_bps', 'value': float('nan')}, 'not a number'),
    ('parameter', {'name': 'detector.model_path', 'value': 1.0}, 'cannot be set from the browser'),
    ('parameter', {'name': 'detector.confidence', 'value': 0.99}, 'outside 0.05 .. 0.95'),
    ('mode', {'mode': 'MANUAL'}, 'one of TELEOP'),
    ('drive', {'keys': 'w'}, 'is a list of'), ('drive', {'keys': ['jump']}, 'is a list of'),
    ('drive', {'keys': ['forward'] * 6}, 'is a list of'),
    ('arm', {'on': 1}, 'true or false'), ('arm', {}, 'true or false'),
    ('speed', {'level': 0}, 'from 1 to 5'), ('speed', {'level': 6}, 'from 1 to 5'),
    ('speed', {'level': 2.5}, 'from 1 to 5'), ('speed', {'level': True}, 'from 1 to 5'),
    ('science', {'action': 'delete'}, 'is one of'), ('science', {'action': 'photo'}, 'number of a site'),
    ('science', {'action': 'photo', 'site': True}, 'number of a site'),
    ('science', {'action': 'site', 'name': 'x' * 61}, 'at most 60'),
    ('science', {'action': 'note', 'site': 1, 'text': 7}, 'at most 1000'),
    ('science', {'action': 'panorama', 'site': 1}, 'true \\(start\\)'),
    ('science', {'action': 'panorama', 'site': 1, 'run': True, 'heading': 400}, 'outside 0 .. 360'),
])
def test_requests_outside_their_limits_are_refused(kind, request_, problem):
    with pytest.raises(protocol.BadRequest, match=problem):
        command_gate.checked(kind, dict(request_, t=kind), SETTINGS, REMOTE)


def test_the_audit_trail_keeps_every_message_with_its_time_and_decision(tmp_path):
    audit = command_gate.Audit(str(tmp_path / 'trail'))
    before = time.time()
    audit.record('10.0.0.2:5000', 'setting', '{"t":"setting","name":"jpeg.quality","value":70}', 'accepted')
    audit.record('10.0.0.2:5000', 'mode', '{"t":"mode","mode":"TELEOP"}', 'rejected',
                 'read-only: the rover is in AUTONOMOUS mode')
    audit.close()
    files = os.listdir(tmp_path / 'trail')
    assert len(files) == 1 and files[0].startswith('audit_') and files[0].endswith('.jsonl')
    lines = [json.loads(line) for line in open(tmp_path / 'trail' / files[0])]
    assert [line['decision'] for line in lines] == ['accepted', 'rejected']
    assert lines[0]['from'] == '10.0.0.2:5000' and lines[0]['type'] == 'setting'
    assert json.loads(lines[0]['message'])['value'] == 70 and 'reason' not in lines[0]
    assert 'AUTONOMOUS' in lines[1]['reason']
    # the epoch is rounded to the millisecond: it can be up to half of one later than a clock read after it
    assert before - 1 <= lines[0]['epoch'] <= time.time() + 0.001 and lines[0]['time'][:4] == time.strftime('%Y')
    assert audit.written == 2 and audit.lost == 0


def test_an_audit_trail_that_cannot_be_written_says_so_and_does_not_stop_the_backend(tmp_path):
    blocker = tmp_path / 'file'
    blocker.write_text('in the way')
    audit = command_gate.Audit(str(blocker / 'trail'))
    audit.record('x', 'ping', '{}', 'accepted')
    audit.close()
    assert audit.written == 0 and audit.lost == 1 and audit.problem


def test_without_a_folder_nothing_is_written():
    audit = command_gate.Audit('')
    assert audit.record('x', 'ping', '{}', 'accepted')['decision'] == 'accepted'
    audit.close()
