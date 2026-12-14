"""The robot arm of the ARM page (manipulator.py): what it takes, what it sends, and when it stops by itself.
No ROS, and a clock the tests move."""
import pytest

from rover_dashboard import command_gate, manipulator, protocol

JOINTS = ['base', 'shoulder', 'elbow']


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def arm(clock=None, **more):
    return manipulator.Arm(JOINTS, clock=clock or Clock(), **dict({'ramp_s': 0.0, 'level': 5}, **more))


def run(made, clock, seconds, dt=0.05):
    """What the arm sends over `seconds`, a step every dt."""
    sent = []
    for _ in range(int(round(seconds / dt))):
        clock.now += dt
        sent.append(made.step(dt))
    return sent


def test_the_joints_are_named_in_order_and_a_bad_list_is_refused():
    assert manipulator.parse_joints(['base', ' shoulder ', '', 'wrist_roll']) == ['base', 'shoulder', 'wrist_roll']
    assert manipulator.parse_joints(['']) == [] and manipulator.parse_joints(None) == []
    for bad in (['base', 'base'], ['2nd'], ['elbow joint'], ['j%d' % n for n in range(13)]):
        with pytest.raises(ValueError):
            manipulator.parse_joints(bad)


def test_an_arm_that_is_not_set_up_takes_nothing_and_sends_nothing():
    made = manipulator.Arm([], command_topic='/arm/joint_jog')
    assert not made.available and 'arm.joints' in made.reason
    assert made.jog('a', [(0, 1)]) == made.reason and made.enable('a', True) == made.reason
    assert made.speed('a', 3) == made.reason
    assert made.step(0.05) is None and made.release('a', 'closed') is False
    told = made.telemetry()
    assert told['available'] is False and told['command_topic'] == '/arm/joint_jog' and told['max_joints'] == 12
    off = manipulator.Arm(JOINTS, enabled=False)
    assert not off.available and 'arm.enabled' in off.reason and off.step(0.05) is None


def test_nothing_moves_before_enable():
    clock = Clock()
    made = arm(clock)
    assert 'ENABLE' in made.jog('a', [(0, 1)])
    assert run(made, clock, 0.2) == [None] * 4
    assert made.enable('a', True) == ''
    assert made.jog('a', [(0, 1)]) == ''
    clock.now += 0.05
    assert made.step(0.05) == [1.0, 0.0, 0.0]


def test_a_joint_moves_while_it_is_held_and_stops_when_it_is_let_go():
    clock = Clock()
    made = arm(clock, level=2)
    made.enable('a', True)
    sent = []
    for _ in range(4):                      # the browser repeats what it holds
        made.jog('a', [(1, -1), (2, 1)])
        sent += run(made, clock, 0.1)
    assert all(step == [0.0, -0.4, 0.4] for step in sent)
    made.jog('a', [])
    after = run(made, clock, 0.5)
    assert after[:manipulator.FINAL_STOPS] == [[0.0, 0.0, 0.0]] * manipulator.FINAL_STOPS
    assert after[manipulator.FINAL_STOPS:] == [None] * (len(after) - manipulator.FINAL_STOPS)
    assert made.telemetry()['publishing'] is False


def test_a_joint_comes_up_to_speed_over_the_ramp_and_stops_at_once():
    clock = Clock()
    made = arm(clock, ramp_s=0.2)
    made.enable('a', True)
    made.jog('a', [(0, 1)])
    shares = [step[0] for step in run(made, clock, 0.3)]
    assert shares[0] == pytest.approx(0.25) and shares[3] == pytest.approx(1.0) and shares[-1] == 1.0
    assert shares == sorted(shares)
    made.jog('a', [(0, -1)])                # the other way: it stops first
    clock.now += 0.05
    assert made.step(0.05)[0] == pytest.approx(-0.25)
    made.jog('a', [])
    clock.now += 0.05
    assert made.step(0.05) == [0.0, 0.0, 0.0]


def test_the_dead_man_stops_the_joints_when_the_reports_stop():
    clock = Clock()
    made = arm(clock, hold_s=0.5)
    made.enable('a', True)
    made.jog('a', [(0, 1)])
    sent = run(made, clock, 1.0)
    moving = [step for step in sent if step and step[0]]
    assert 9 <= len(moving) <= 11           # half a second of motion, then stopped by itself
    assert sent[-1] is None and 'stopped' in made.telemetry()['notice']
    assert made.telemetry()['enabled'] is True      # still enabled: the next report moves it again


def test_one_browser_moves_the_arm_at_a_time():
    clock = Clock()
    made = arm(clock)
    made.enable('a', True)
    made.jog('a', [(0, 1)])
    assert 'another browser moves the arm (a)' in made.jog('b', [(1, 1)])
    assert 'another browser' in made.enable('b', True) and 'another browser' in made.speed('b', 1)
    assert made.telemetry()['operator'] == 'a'
    made.jog('a', [])
    assert made.jog('b', [(1, 1)]) == ''
    assert made.telemetry()['operator'] == 'b' and made.telemetry()['owner'] == 'b'


def test_disable_is_taken_from_any_browser_and_stops():
    clock = Clock()
    made = arm(clock)
    made.enable('a', True)
    made.jog('a', [(0, 1)])
    run(made, clock, 0.1)
    assert made.enable('b', False) == ''
    clock.now += 0.05
    assert made.step(0.05) == [0.0, 0.0, 0.0] and made.telemetry()['enabled'] is False


def test_the_arm_cannot_be_enabled_with_a_joint_key_down():
    clock = Clock()
    made = arm(clock)
    made.enable('a', True)
    made.jog('a', [(0, 1)])
    made.on = False                         # as after a halt
    assert 'let go' in made.enable('a', True)


def test_when_the_browser_that_moved_it_goes_away_the_arm_is_stopped_and_disabled():
    clock = Clock()
    made = arm(clock)
    made.enable('a', True)
    made.jog('a', [(2, 1)])
    run(made, clock, 0.1)
    assert made.release('b', 'closed') is False and made.telemetry()['enabled'] is True
    assert made.release('a', 'connection closed') is True
    told = made.telemetry()
    assert told['enabled'] is False and told['owner'] == '' and 'went away' in told['notice']
    clock.now += 0.05
    assert made.step(0.05) == [0.0, 0.0, 0.0]
    assert made.release('a', 'again') is False


def test_autonomous_stops_and_disables_the_arm_here():
    clock = Clock()
    made = arm(clock)
    made.enable('a', True)
    made.jog('a', [(0, 1)])
    assert run(made, clock, 0.1)[-1] == [1.0, 0.0, 0.0]
    made.halt('AUTONOMOUS: moving the arm from the dashboard ended')
    clock.now += 0.05
    assert made.step(0.05) == [0.0, 0.0, 0.0]
    assert made.telemetry()['enabled'] is False and 'AUTONOMOUS' in made.telemetry()['notice']
    assert 'ENABLE' in made.jog('a', [(0, 1)])


def test_a_joint_the_arm_does_not_have_is_refused():
    made = arm()
    made.enable('a', True)
    assert 'no joint number 4' in made.jog('a', [(3, 1)])
    assert made.telemetry()['operator'] == ''


def test_the_speed_level_is_a_share_of_full_speed():
    clock = Clock()
    made = arm(clock, level=1)
    made.enable('a', True)
    made.jog('a', [(0, 1)])
    clock.now += 0.05
    assert made.step(0.05)[0] == pytest.approx(0.2)
    assert made.speed('a', 4) == ''
    made.jog('a', [(0, 1)])
    clock.now += 0.05
    assert made.step(0.05)[0] == pytest.approx(0.8)
    assert made.telemetry()['level'] == 4 and made.telemetry()['levels'] == 5


def test_positions_are_shown_while_the_arm_reports_them():
    clock = Clock()
    made = arm(clock, state_topic='/arm/joint_states')
    assert made.telemetry()['state'] == 'none' and made.telemetry()['joints'][0] == ['base', 0.0, 0, None]
    made.on_state(['shoulder', 'base', 'other'], [0.5, -1.25, 9.0])
    told = made.telemetry()
    assert told['state'] == 'reported'
    assert [row[3] for row in told['joints']] == [-1.25, 0.5, None]
    clock.now += 2.0
    assert made.telemetry()['state'] == 'none' and made.telemetry()['joints'][0][3] is None


def test_the_gate_takes_only_well_formed_arm_requests():
    ok = command_gate.checked('manipulator', {'action': 'jog', 'held': [[2, -1], [0, 1]]}, {}, {})
    assert ok == {'action': 'jog', 'held': [(0, 1), (2, -1)]}
    assert command_gate.checked('manipulator', {'action': 'jog', 'held': []}, {}, {}) == {'action': 'jog', 'held': []}
    assert command_gate.checked('manipulator', {'action': 'enable', 'on': False}, {}, {}) == {
        'action': 'enable', 'on': False}
    assert command_gate.checked('manipulator', {'action': 'speed', 'level': 5}, {}, {}) == {
        'action': 'speed', 'level': 5}
    for bad in ({'action': 'jog'}, {'action': 'jog', 'held': [[0, 2]]}, {'action': 'jog', 'held': [[0, 1], [0, -1]]},
                {'action': 'jog', 'held': [[12, 1]]}, {'action': 'jog', 'held': [[True, 1]]},
                {'action': 'jog', 'held': [[0.5, 1]]}, {'action': 'jog', 'held': [[0, 1, 1]]},
                {'action': 'jog', 'held': [[n, 1] for n in range(13)]}, {'action': 'enable'},
                {'action': 'enable', 'on': 1}, {'action': 'speed', 'level': 0}, {'action': 'speed', 'level': 2.5},
                {'action': 'home'}, {}):
        with pytest.raises(protocol.BadRequest):
            command_gate.checked('manipulator', bad, {}, {})


def test_autonomous_refuses_the_arm_and_the_word_arm_still_means_the_teensy():
    gate = command_gate.Gate('AUTONOMOUS')
    assert 'AUTONOMOUS' in gate.refusal('manipulator')
    assert command_gate.Gate('TELEOP').refusal('manipulator') == ''
    assert 'manipulator' in protocol.REQUESTS and 'arm' in protocol.REQUESTS
    assert protocol.STREAMS['manipulator'][0] == 31 and 'manipulator' in protocol.SWITCHABLE
