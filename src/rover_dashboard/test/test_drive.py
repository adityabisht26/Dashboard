"""Driving from a browser (drive.py) against rover_control's own vehicle model, with a clock the test turns.
No ROS, no Teensy: the Teensy's and the bridge's lines are written here as teensy_link.py reads them. Skipped
where rover_control is not installed (source the workspace of Rover_Motor_Driver before running)."""
import pytest

from rover_dashboard import drive

try:
    from rover_control import vehicle
    from rover_control.dashboard import model
    from rover_control.drive_limits import DriveLimits
except ImportError:         # not importorskip: at module level it skips the whole run on this machine
    vehicle = model = DriveLimits = None

pytestmark = pytest.mark.skipif(vehicle is None, reason='rover_control is not installed: source '
                                '~/Rover_Motor_Driver/ros2_ws/install/setup.bash before this workspace')

A, B = '10.0.0.2:5000', '10.0.0.3:6000'


class Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


def made(**changed):
    clock = Clock()
    return drive.Drive(clock=clock, **changed), clock


def teensy(state='ARMED', left=0.0, right=0.0, target_left=0.0, target_right=0.0, age_ms=-1):
    """A "T" line of the Teensy (firmware 2.1)."""
    return 'T %s 0.000 0.000 %.1f %.1f 65000 7 %.1f %.1f %d' % (state, left, right, target_left, target_right,
                                                                age_ms)


def run(made_drive, clock, seconds, keys=None, who=A, dt=1.0 / 30.0, lines=()):
    """Step the drive like the ROS side does; the browser repeats its keys 10 times a second."""
    published, arms = [], []
    steps = int(round(seconds / dt))
    for number in range(steps):
        clock.now += dt
        if keys is not None and number % 3 == 0:
            assert made_drive.keys(who, keys) == ''
        for line in lines:
            made_drive.on_status(line)
        twist, armed = made_drive.step(dt)
        published.append(twist)
        arms += armed
    return published, arms


def test_the_levels_and_keys_are_rover_controls():
    assert drive.LEVELS == model.LEVELS
    assert set(drive.KEYS) == {'forward', 'reverse', 'left', 'right', 'boost'}


def test_without_rover_control_nothing_is_driven_and_the_page_is_told_why(monkeypatch):
    monkeypatch.setattr(drive, 'rover_control', lambda: (None, 'rover_control is not installed (test)'))
    lame, _ = made()
    assert not lame.available and 'not installed' in lame.keys(A, ['forward'])
    assert lame.arm(A, True) == lame.reason and lame.speed(A, 3) == lame.reason
    assert lame.step(0.1) == (None, []) and lame.release(A, 'gone') is False
    assert lame.telemetry() == {'available': False, 'reason': 'rover_control is not installed (test)'}


def test_the_keys_drive_the_rover_exactly_as_rover_controls_vehicle_model():
    """No bridge and no Teensy (as in the simulation): the arming is kept here, as drive_node.py does."""
    rover, clock = made()
    assert rover.arm(A, True) == '' and rover.armed()
    published, _ = run(rover, clock, 1.0, keys=['forward', 'left'])
    reference = vehicle.Vehicle(DriveLimits.load(), top=1.0, curve=0.65, accel=0.6, coast=0.5, brake=1.6)
    expected = [reference.update(vehicle.Controls.from_keys({'forward', 'left'}), 1.0 / 30.0) for _ in range(30)]
    assert published == expected
    assert published[-1][0] > 0.2 and published[-1][1] > 0.0


def test_disarmed_the_keys_send_nothing_but_stand_still():
    rover, clock = made()
    published, _ = run(rover, clock, 0.5, keys=['forward'])
    assert set(published) == {(0.0, 0.0)}


def test_a_link_that_stalls_stops_the_rover_at_once_then_it_falls_quiet():
    rover, clock = made(hold_s=0.5)
    rover.arm(A, True)
    run(rover, clock, 1.0, keys=['forward'])
    assert rover.command[0] > 0.3
    published, _ = run(rover, clock, 1.0)                  # the browser falls silent
    moving = [p for p in published if p is not None and p != (0.0, 0.0)]
    stops = [p for p in published if p == (0.0, 0.0)]
    assert 0 < len(moving) <= 0.5 * 30 + 1                 # driving on for hold_s at most, then at once ...
    assert len(stops) == drive.FINAL_STOPS and published[len(moving)] == (0.0, 0.0)     # ... a stop
    assert published[-1] is None
    assert rover.command == (0.0, 0.0) and 'no keys from the browser' in rover.telemetry()['notice']
    assert rover.held == set()


def test_letting_go_rolls_out_as_rover_controls_dashboard_does_then_falls_quiet():
    rover, clock = made()
    rover.arm(A, True)
    run(rover, clock, 1.0, keys=['forward'])
    speed = rover.command[0]
    published, _ = run(rover, clock, 0.3, keys=[])
    assert 0.0 < published[-1][0] < speed                  # coasting at 0.5 m/s^2, not stopped at once
    published, _ = run(rover, clock, 3.0, keys=[])
    assert published[-1] is None and rover.command == (0.0, 0.0)


def test_one_browser_drives_at_a_time():
    rover, clock = made(hold_s=0.5)
    rover.arm(A, True)
    run(rover, clock, 0.3, keys=['forward'], who=A)
    assert rover.keys(B, ['reverse']) == 'another browser drives (%s)' % A
    assert rover.speed(B, 1).startswith('another browser drives') and rover.arm(B, True).startswith('another')
    assert rover.arm(B, False) == ''                       # but anyone may disarm
    assert rover.keys(A, []) == ''                         # A lets go: B may drive
    assert rover.keys(B, ['reverse']) == '' and rover.telemetry()['driver'] == B
    clock.now += 0.6                                       # B falls silent: A may take over
    assert rover.keys(A, ['forward']) == ''


def test_with_the_bridge_the_teensys_word_counts():
    rover, clock = made()
    rover.on_status('B OK 10.0 3.5 /dev/pts/3')
    assert rover.arm(A, True) == 'the Teensy does not answer: cannot arm'
    rover.on_status(teensy('DISARMED'))
    assert rover.arm(A, True) == '' and not rover.armed()  # asked for; armed when the Teensy says so
    _, arms = run(rover, clock, 0.1)
    assert arms == [True]
    rover.on_status(teensy('ARMED'))
    assert rover.armed()
    rover.keys(A, ['forward'])
    assert rover.arm(A, True) == 'let go of the drive keys to arm'
    assert 'let go' in rover.telemetry()['notice']
    rover.on_status('E arm refused: drive keys held')
    assert 'Teensy: let go' in rover.telemetry()['notice']


def test_the_read_outs_are_those_of_rover_controls_dashboard():
    rover, clock = made()
    rover.on_status('B OK 9.5 4.2 /dev/ttyACM0')
    rover.on_status(teensy('RUN', left=35.0, right=-12.0, target_left=40.0, target_right=-10.0, age_ms=50))
    assert rover.speed(A, 2) == ''
    t = rover.telemetry()
    assert t['available'] and t['link'] == 'CONNECTED' and t['port'] == '/dev/ttyACM0'
    assert t['round_trip_ms'] == 4.2 and t['state'] == 'RUN' and t['armed'] is True
    assert t['wheels'][0] == ['L1', 0.35, 0.4, 'FORWARD'] and t['wheels'][3] == ['R2', -0.12, -0.1, 'REVERSE']
    assert t['speed_percent'] == 40 and t['speed_level'] == 2 and t['levels'] == 5
    assert t['command'] == 'NONE - STOP' and t['command_age_s'] == 0.05
    clock.now += 2.0
    t = rover.telemetry()
    assert t['link'] == 'LINK LOST' and t['wheels'][0][1] is None and t['armed'] is False


def test_a_teensy_on_ethernet_is_not_called_usb():
    rover, clock = made()
    rover.on_status('B CLOSED 0.0 -1.0 192.168.50.136:8888')    # VYOMI's bridge on 2026-12-22, the Teensy silent
    t = rover.telemetry()
    assert (t['link'], t['transport'], t['port']) == ('NOT CONNECTED', 'ETHERNET DOWN', '192.168.50.136:8888')
    rover.on_status('B OK 10.0 2.0 192.168.50.136:8888')
    rover.on_status(teensy('DISARMED'))
    t = rover.telemetry()
    assert (t['link'], t['transport']) == ('CONNECTED', 'ETHERNET UP')
    usb, clock = made()
    usb.on_status('B CLOSED 0.0 -1.0 /dev/ttyACM0')
    assert usb.telemetry()['transport'] == 'USB SERIAL DOWN'
    usb.on_status('B CLOSED 0.0 -1.0 /dev/serial/by-path/pci-0000:00:14.0-usb-0:1:1.0')
    assert usb.telemetry()['transport'] == 'USB SERIAL DOWN'


def test_the_browser_that_drove_going_away_stops_and_disarms():
    rover, clock = made()
    rover.arm(A, True)
    run(rover, clock, 1.0, keys=['forward'], who=A)
    assert rover.release(B, 'closed') is False and rover.armed()      # another browser: nothing changes
    assert rover.release(A, 'nothing heard from the browser for 10 s') is True
    _, arms = run(rover, clock, 0.1)
    assert arms == [False] and not rover.armed() and rover.command == (0.0, 0.0)
    assert 'went away' in rover.telemetry()['notice'] and rover.telemetry()['owner'] == ''


def test_autonomous_ends_a_drive_and_keeps_the_arming():
    rover, clock = made()
    rover.arm(A, True)
    run(rover, clock, 1.0, keys=['forward'])
    rover.halt('AUTONOMOUS: driving from the dashboard ended')
    published, arms = run(rover, clock, 0.5)
    assert arms == [] and rover.armed() and set(published[:drive.FINAL_STOPS]) == {(0.0, 0.0)}
    assert published[-1] is None and 'AUTONOMOUS' in rover.telemetry()['notice']


def test_nobody_driving_publishes_nothing():
    rover, clock = made()
    published, arms = run(rover, clock, 1.0)
    assert set(published) == {None} and arms == []
