"""Driving the rover from the dashboard (TRAVERSAL and ABEX pages), the way rover_control's dashboard drives it.

The keys a browser holds become geometry_msgs/Twist on cmd_vel through rover_control's own vehicle model
(vehicle.py with drive_limits.py): the same speeds, ramps and turn limits as the team's Qt dashboard
(`ros2 run rover_control dashboard`, drive_node.py). Arming goes out on teensy/arm and the Teensy's status
lines come back on teensy/status (teensy_link.py); rover_control's dashboard/model.py turns them into the
read-outs. Keys: W A S D or the arrows drive, Shift gives full power, R arms or disarms, Space disarms, Q / E
and 1 .. 5 set the speed level, as there.

A browser at the end of a radio link is not a keyboard on the rover. What is added for that:

    one driver      one browser drives at a time: keys from another are refused while the driver's are fresh
    dead man        a browser repeats the keys it holds 10 times a second. When none have come for hold_s,
                    the rover is stopped at once instead of rolling out: a stalled link stops the rover
    going away      when the browser that drove or armed last goes away (closed, or not heard for 10 s), the
                    rover is stopped and disarmed, as closing rover_control's dashboard does
    quiet           cmd_vel is published only while the rover is driven or still moving, then FINAL_STOPS
                    stops, then nothing: when nobody drives here, another program may
    AUTONOMOUS      no key, arming or speed request is taken (command_gate refuses them); entering the mode
                    stops a drive that is under way and keeps the arming as it is

No ROS here: the ROS side publishes what step() returns and hands in the lines of teensy/status. rover_control
is imported if it is installed; without it nothing can be driven and `reason` says why.
"""
import threading
import time

KEYS = ('forward', 'reverse', 'left', 'right', 'boost')
LEVELS = 5              # speed levels, as rover_control.dashboard.model.LEVELS: level n = n / 5 of full speed
FINAL_STOPS = 5         # stop commands after the last motion (drive_node.py sends 5 on exit)
BRIDGE_ALIVE_S = 1.5    # the bridge reports 5 times a second; drive_node.py takes it as gone after this long


def rover_control():
    """((teensy_link, vehicle, drive_limits, model), '') of rover_control, or (None, why not)."""
    try:
        from rover_control import drive_limits, teensy_link, vehicle
        from rover_control.dashboard import model
    except ImportError as exc:
        return None, ('rover_control is not installed (%s): source its workspace before this one, e.g. '
                      '"source ~/Rover_Motor_Driver/ros2_ws/install/setup.bash"' % exc)
    return (teensy_link, vehicle, drive_limits, model), ''


def rounded(value, digits=3):
    return None if value is None else round(float(value), digits)


class Drive:
    """What drive_node.DriveNode is to rover_control's window, for the browsers. Every method may be called
    from any thread. `clock` is a steady clock in seconds."""

    def __init__(self, hold_s=0.5, speed=1.0, curve=0.65, accel=0.6, coast=0.5, brake=1.6, drive_file='',
                 title='VYOMI', clock=time.monotonic, parts=None):
        self.clock, self.hold_s, self.title = clock, hold_s, title
        self.lock = threading.RLock()
        self.reason = ''
        if parts is None:
            parts, self.reason = rover_control()
        self.available = parts is not None
        self.limits = self.vehicle = None
        if self.available:
            self.link, vehicle, drive_limits, self.model = parts
            self.controls = vehicle.Controls
            try:
                self.limits = drive_limits.DriveLimits.load(drive_file)
            except Exception as exc:    # noqa: B902 any fault in finding or reading drive.yaml
                self.available, self.reason = False, 'the drive limits (drive.yaml) cannot be read: %s' % exc
            else:
                self.vehicle = vehicle.Vehicle(self.limits, top=speed, curve=curve, accel=accel, coast=coast,
                                               brake=brake)
        self.command = (0.0, 0.0)                   # what is sent now: v (m/s), w (rad/s)
        self.held = set()                           # the drive keys of the driver
        self.local_armed = False                    # the armed state while there is no Teensy and no bridge
        self.notice = ('', -1e9)                    # something the driver should read, and when it was said
        self.status, self.status_time = None, -1e9  # teensy_link.Status: the Teensy's heartbeat
        self.report, self.report_time = None, -1e9  # teensy_link.Report: what the bridge says about the link
        self.beats = []
        self.driver = ''                            # the browser whose keys count, '' for none
        self.keys_at = -1e9                         # when its keys last arrived
        self.key_time = None                        # when the keys last changed
        self.owner = ''                             # the browser that drove or armed last
        self.arm_out = []                           # values still to be published on teensy/arm
        self.stops_left = 0
        self.publishing = False

    # ---- what comes back from the Teensy and the bridge (as drive_node.py) ------------------------------

    def on_status(self, line):
        """One line of teensy/status."""
        if not self.available:
            return
        with self.lock:
            now = self.clock()
            status = self.link.parse_status(line)
            if status is not None:
                self.status, self.status_time = status, now
                self.beats = [t for t in self.beats if now - t <= 2.0] + [now]
                return
            report = self.link.parse_report(line)
            if report is not None:
                self.report, self.report_time = report, now
            elif line.startswith('E arm refused'):
                self.say('Teensy: let go of the drive keys to arm')
            elif line.startswith('E control loop stalled'):
                self.say('Teensy fault: motors switched off')

    def say(self, words):
        self.notice = (words, self.clock())

    def teensy_live(self):
        return self.clock() - self.status_time < self.link.ALIVE_S

    def bridge_live(self):
        return self.clock() - self.report_time < BRIDGE_ALIVE_S

    def heartbeat_rate(self):
        now = self.clock()
        return sum(now - t <= 2.0 for t in self.beats) / 2.0

    def armed(self):
        """With a Teensy (or its bridge) the Teensy's own word counts; without, this one's."""
        if self.bridge_live() or self.teensy_live():
            return self.teensy_live() and self.link.armed(self.status)
        return self.local_armed

    def motors(self):
        """(left, right) motor speed as a fraction of full speed, for what is sent now."""
        left, right = self.limits.side_speeds(*self.command)
        return left / self.limits.max_linear, right / self.limits.max_linear

    # ---- what the browsers ask -------------------------------------------------------------------------

    def driving(self, now):
        """The browser that drives now, '' if none: its keys are down and fresh."""
        return self.driver if self.held and now - self.keys_at < self.hold_s else ''

    def busy(self, who, now):
        driver = self.driving(now)
        return 'another browser drives (%s)' % driver if driver and driver != who else ''

    def refuse(self, words):
        self.say(words)
        return words

    def keys(self, who, held):
        """The browser `who` holds these keys now (a subset of KEYS). '' or why they are not taken."""
        if not self.available:
            return self.reason
        with self.lock:
            now = self.clock()
            reason = self.busy(who, now)
            if reason:
                return reason
            held = set(held) & set(KEYS)
            if held != self.held or who != self.driver:
                self.key_time = now
            if held:
                self.owner = who
            self.driver, self.keys_at, self.held = who, now, held
            return ''

    def arm(self, who, on):
        """Arm (on) or disarm, as R and Space do in rover_control's dashboard. '' or why not."""
        if not self.available:
            return self.reason
        with self.lock:
            now = self.clock()
            if on:
                reason = self.busy(who, now)
                if reason:
                    return reason
                if self.driving(now) and self.held - {'boost'}:
                    return self.refuse('let go of the drive keys to arm')
            if self.bridge_live() or self.teensy_live():
                self.local_armed = False
                if on and not self.teensy_live():
                    return self.refuse('the Teensy does not answer: cannot arm')
                self.arm_out.append(bool(on))
            else:
                self.local_armed = bool(on)
                if not on:
                    self.arm_out.append(False)      # harmless without a bridge, right with one
            if on:
                self.owner = who
            return ''

    def speed(self, who, level):
        """Set the speed level 1 .. LEVELS. '' or why not."""
        if not self.available:
            return self.reason
        with self.lock:
            reason = self.busy(who, self.clock())
            if reason:
                return reason
            self.vehicle.top = self.model.level_speed(int(level))
            return ''

    def release(self, who, why):
        """The browser `who` went away. True if that stopped and disarmed the rover."""
        if not self.available:
            return False
        with self.lock:
            stopped = False
            if who and who == self.owner:
                self.owner, self.held = '', set()
                self.vehicle.stop()
                self.local_armed = False
                self.arm_out.append(False)
                self.say('the browser that drove went away (%s): stopped and disarmed' % why)
                stopped = True
            if who and who == self.driver:
                self.driver, self.held = '', set()
            return stopped

    def halt(self, words):
        """Stop a drive that is under way (AUTONOMOUS was entered). The arming stays as it is."""
        if not self.available:
            return
        with self.lock:
            if self.held or self.command != (0.0, 0.0):
                self.say(words)
            self.held, self.driver = set(), ''
            self.vehicle.stop()

    # ---- the ROS side, `rate` times a second -------------------------------------------------------------

    def step(self, dt):
        """Advance by dt seconds. ((v, w) to publish on cmd_vel or None, [values to publish on teensy/arm])."""
        if not self.available:
            return None, []
        with self.lock:
            now = self.clock()
            if self.held and now - self.keys_at > self.hold_s:
                self.held = set()
                self.vehicle.stop()
                self.say('no keys from the browser for %.1f s: stopped' % self.hold_s)
            if self.armed():
                self.command = self.vehicle.update(self.controls.from_keys(self.held), dt)
            else:                                   # disarmed: nothing but "stand still"
                self.vehicle.stop()
                self.command = (0.0, 0.0)
            twist = None
            if self.held or self.command != (0.0, 0.0):
                twist, self.stops_left = self.command, FINAL_STOPS
            elif self.stops_left > 0:
                twist, self.stops_left = (0.0, 0.0), self.stops_left - 1
            self.publishing = twist is not None
            arms, self.arm_out = self.arm_out, []
            return twist, arms

    def telemetry(self):
        """What the TRAVERSAL page shows: rover_control's Telemetry as plain values."""
        if not self.available:
            return {'available': False, 'reason': self.reason}
        with self.lock:
            now = self.clock()
            t = self.model.snapshot(self, self.held, now, self.key_time, self.title)
            transport = t.transport
            if ':' in t.port and not t.port.startswith('/'):    # the bridge names a network address (VYOMI's
                transport = transport.replace('USB SERIAL', 'ETHERNET')     # does): rover_control's words say USB
            return {
                'available': True, 'link': t.link, 'link_level': t.link_level, 'transport': transport,
                'port': t.port, 'updated_s': rounded(t.updated_s, 2), 'round_trip_ms': rounded(t.round_trip_ms, 1),
                'heartbeat_hz': rounded(t.heartbeat_hz, 1), 'live': bool(t.live),
                'wheels': [[w.name, rounded(w.output), rounded(w.target), w.word] for w in t.wheels],
                'state': t.state, 'v': rounded(t.v), 'w': rounded(t.w), 'command': t.command,
                'armed': bool(t.armed), 'notice': t.notice, 'speed_percent': t.speed_percent,
                'speed_level': t.speed_level, 'levels': self.model.LEVELS, 'uptime_s': rounded(t.uptime_s, 1),
                'command_age_s': rounded(t.command_age_s, 2), 'keyboard_s': rounded(t.keyboard_s, 1),
                'sent': [rounded(self.command[0]), rounded(self.command[1])], 'publishing': self.publishing,
                'driver': self.driving(now), 'owner': self.owner, 'hold_s': self.hold_s,
                'max_linear': rounded(self.limits.max_linear), 'max_angular': rounded(self.limits.max_angular),
            }
