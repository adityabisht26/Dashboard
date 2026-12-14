"""The rover's robot arm from the dashboard (ARM page): each joint is moved while its key or button is held.

STATUS 2026-12-11: the arm's hardware is not known here: its joints, its controller, the topic and message its
driver takes, its limits and what it reports. Until the parameter `arm.joints` names the joints nothing is
published and the page says that the arm is not set up. What is sent is a proposal to be agreed with the
arm's driver, not a fact about it:

    arm.command_topic   sensor_msgs/JointState: `name` = the joints, `velocity` = for each joint the share of
                        its full speed, -1 .. 1 (0 = stand still). Sent `arm.rate_hz` times a second while the
                        arm is moved, then FINAL_STOPS messages of zeros, then nothing
    arm.state_topic     sensor_msgs/JointState from the arm, optional: the positions shown beside the joints

The speeds are shares, not rad/s, because no joint's speed is known. Nothing here knows a joint's limits
either: the arm's own controller has to stop a joint at its end.

The word "arm" has two meanings on this rover. Arming the Teensy (request "arm", drive.py) switches the wheel
motors on; this file is about the robot arm, and its request and stream are called "manipulator".

What stands between a browser at the end of a radio link and the arm, as for driving (drive.py):

    enabled         the arm takes no motion until ENABLE was pressed on the page, and DISABLE stops it
    one operator    one browser moves the arm at a time: motion from another is refused while the
                    operator's is fresh
    dead man        a browser repeats what it holds 10 times a second. When nothing has come for hold_s the
                    joints are stopped at once
    going away      when the browser that enabled or moved the arm last goes away, the arm is stopped and
                    disabled
    AUTONOMOUS      no motion, enabling or speed request is taken (command_gate refuses them); entering the
                    mode stops a motion under way and disables the arm here

No ROS here: the ROS side publishes what step() returns and hands in the joint states.
"""
import re
import threading
import time

LEVELS = 5              # speed levels: level n = n / 5 of a joint's full speed
FINAL_STOPS = 5         # messages of zeros after the last motion
MAX_JOINTS = 12
STATE_ALIVE_S = 1.5     # a joint position older than this is not shown as the joint's position
NOTICE_S = 6.0          # a notice is shown this long
NAME = re.compile(r'^[A-Za-z][A-Za-z0-9_]{0,39}$')
NOT_SET_UP = ('the arm is not set up: the parameter arm.joints names no joint. Give the joints in order by the '
              'names the arm\'s driver knows them, and check arm.command_topic')
SWITCHED_OFF = 'moving the arm is switched off here (parameter arm.enabled)'


def parse_joints(texts):
    """The joints named in `arm.joints`, in order; empty texts are left out. ValueError says what is wrong."""
    names = [text.strip() for text in texts or [] if isinstance(text, str) and text.strip()]
    if len(names) > MAX_JOINTS:
        raise ValueError('arm.joints: %d joints, at most %d' % (len(names), MAX_JOINTS))
    for name in names:
        if not NAME.match(name):
            raise ValueError('arm.joints: "%s" is not a joint name (a letter, then letters, digits or _)'
                             % name[:40])
    if len(set(names)) != len(names):
        raise ValueError('arm.joints: a joint is named twice')
    return names


class Arm:
    """The robot arm for the browsers. Every method may be called from any thread. `clock` is a steady clock
    in seconds."""

    def __init__(self, joints=(), enabled=True, hold_s=0.5, ramp_s=0.3, level=2, command_topic='',
                 state_topic='', clock=time.monotonic):
        self.joints = list(joints)
        self.clock, self.hold_s, self.ramp_s = clock, hold_s, ramp_s
        self.command_topic, self.state_topic = command_topic, state_topic
        self.reason = SWITCHED_OFF if not enabled else '' if self.joints else NOT_SET_UP
        self.available = not self.reason
        self.lock = threading.RLock()
        self.level = min(LEVELS, max(1, int(level)))
        self.on = False                             # ENABLE was pressed and nothing has disabled it since
        self.held = {}                              # joint index: -1 or 1, of the operator
        self.operator, self.held_at = '', -1e9      # the browser whose motion counts, and when it last came
        self.owner = ''                             # the browser that enabled or moved last
        self.command = [0.0] * len(self.joints)     # what is sent now: share of full speed per joint
        self.stops_left = 0
        self.publishing = False
        self.notice = ('', -1e9)
        self.positions, self.state_time = {}, -1e9  # joint name: position as the arm reports it

    def say(self, words):
        self.notice = (words, self.clock())

    def refuse(self, words):
        self.say(words)
        return words

    def moving(self, now):
        """The browser that moves the arm now, '' if none: it holds something and its word is fresh."""
        return self.operator if self.held and now - self.held_at < self.hold_s else ''

    def busy(self, who, now):
        operator = self.moving(now)
        return 'another browser moves the arm (%s)' % operator if operator and operator != who else ''

    # ---- what the browsers ask -------------------------------------------------------------------------

    def jog(self, who, held):
        """The browser `who` holds these now: [(joint index, -1 or 1), ...]; none = it let go. '' or why the
        motion is not taken."""
        if not self.available:
            return self.reason
        with self.lock:
            now = self.clock()
            reason = self.busy(who, now)
            if reason:
                return reason
            wanted = {}
            for index, direction in held:
                if not 0 <= index < len(self.joints):
                    return 'the arm has no joint number %d: it has %d' % (index + 1, len(self.joints))
                wanted[index] = 1 if direction > 0 else -1
            if wanted and not self.on:
                self.held = {}
                return self.refuse('the arm is not enabled: press ENABLE first')
            if wanted:
                self.owner = who
            self.operator, self.held_at, self.held = who, now, wanted
            return ''

    def enable(self, who, on):
        """ENABLE (on) or DISABLE. '' or why not."""
        if not self.available:
            return self.reason
        with self.lock:
            now = self.clock()
            if on:
                reason = self.busy(who, now)
                if reason:
                    return reason
                if self.moving(now):
                    return self.refuse('let go of the joint keys to enable the arm')
                self.owner = who
            else:
                self.held = {}                      # DISABLE is taken from any browser: it only stops
            self.on = bool(on)
            self.say('arm enabled' if on else 'arm disabled: the joints are stopped')
            return ''

    def speed(self, who, level):
        """Set the speed level 1 .. LEVELS. '' or why not."""
        if not self.available:
            return self.reason
        with self.lock:
            reason = self.busy(who, self.clock())
            if reason:
                return reason
            self.level = min(LEVELS, max(1, int(level)))
            return ''

    def release(self, who, why):
        """The browser `who` went away. True if that stopped and disabled the arm."""
        if not self.available:
            return False
        with self.lock:
            stopped = False
            if who and who == self.owner:
                stopped = self.on or bool(self.held)
                self.owner, self.held, self.on = '', {}, False
                if stopped:
                    self.say('the browser that moved the arm went away (%s): stopped and disabled' % why)
            if who and who == self.operator:
                self.operator, self.held = '', {}
            return stopped

    def halt(self, words):
        """Stop a motion under way and disable the arm here (AUTONOMOUS was entered)."""
        if not self.available:
            return
        with self.lock:
            if self.held or self.on:
                self.say(words)
            self.held, self.operator, self.on = {}, '', False

    # ---- the ROS side, `rate` times a second -------------------------------------------------------------

    def on_state(self, names, positions):
        """The arm's own joint states: positions by joint name."""
        with self.lock:
            self.positions = {name: float(value) for name, value in zip(names, positions)}
            self.state_time = self.clock()

    def step(self, dt):
        """Advance by dt seconds. The shares of full speed to publish, one per joint, or None for nothing."""
        if not self.available:
            return None
        with self.lock:
            now = self.clock()
            if self.held and now - self.held_at > self.hold_s:
                self.held = {}
                self.say('nothing from the browser for %.1f s: the joints are stopped' % self.hold_s)
            top = self.level / float(LEVELS)
            rise = dt / self.ramp_s if self.ramp_s > 0.0 else 1.0
            for index in range(len(self.joints)):
                target = self.held.get(index, 0) * top if self.on else 0.0
                now_at = self.command[index]
                if target == 0.0 or target * now_at < 0.0:      # let go, or the other way: stop at once
                    now_at = 0.0
                if target:
                    now_at = max(-abs(target), min(abs(target), now_at + rise * target))
                self.command[index] = now_at
            sent = None
            if any(self.command):
                sent, self.stops_left = list(self.command), FINAL_STOPS
            elif self.stops_left > 0:
                sent, self.stops_left = [0.0] * len(self.joints), self.stops_left - 1
            self.publishing = sent is not None
            return sent

    def telemetry(self):
        """What the ARM page shows."""
        if not self.available:
            return {'available': False, 'reason': self.reason, 'command_topic': self.command_topic,
                    'state_topic': self.state_topic, 'max_joints': MAX_JOINTS}
        with self.lock:
            now = self.clock()
            reported = now - self.state_time < STATE_ALIVE_S
            words, said = self.notice
            return {
                'available': True, 'enabled': self.on, 'level': self.level, 'levels': LEVELS,
                'joints': [[name, round(self.command[index], 3), self.held.get(index, 0),
                            round(self.positions[name], 4) if reported and name in self.positions else None]
                           for index, name in enumerate(self.joints)],
                'operator': self.moving(now), 'owner': self.owner, 'hold_s': self.hold_s,
                'publishing': self.publishing, 'notice': words if now - said < NOTICE_S else '',
                'state': 'reported' if reported else 'none', 'command_topic': self.command_topic,
                'state_topic': self.state_topic,
            }
