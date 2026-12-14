"""Latest-only delivery inside a bandwidth budget.

Nothing queues. A Source holds the newest item of a stream and forgets the one before. Each browser
connection has an Outlet per stream that remembers what it sent last; when a stream is due, the newest item
goes out, and whatever arrived in between is never sent. A frame that does not fit is dropped and counted.

Three things can hold a frame back:

    its rate cap        the stream sent less than 1 / rate_hz ago
    the budget          all connections together may send `bits_per_s`; a token bucket holds what is free.
                        Group 0 (the overview and the answers) always goes. Of the rest the most overdue
                        stream comes first, and while it waits for the budget nothing behind it is sent, so
                        that a large picture is not starved by many small frames. How overdue a stream is, is
                        counted in its own turns (time waited x its rate cap) divided by the weight of its
                        group: when the budget is short every stream slows down, pictures most, none stops.
    the link            the browser reports with every ping how many bytes have arrived. While a frame that
                        was sent more than `wait_limit_s` ago is not reported as arrived, only group 0 is
                        sent: a link that is slower than the budget shows an older picture for a moment, not
                        an ever older one. The limit is a time, so it holds whatever the link's real speed.

No ROS imports; times are seconds of a steady clock, handed in by the caller.
"""
import collections
import threading


class Source:
    """The newest item of one stream. put() may be called from any thread."""

    def __init__(self):
        self.latest = (0, None, 0.0, 0.0)           # sequence, item, stamp, time of arrival

    def put(self, item, stamp, now):
        self.latest = (self.latest[0] + 1, item, stamp, now)

    @property
    def sequence(self):
        return self.latest[0]


class Budget:
    """Token bucket in bytes, shared by all connections."""

    def __init__(self, bits_per_s, burst_s=0.5):
        self.burst_s = burst_s
        self.lock = threading.Lock()
        self.tokens, self.updated = 0.0, None
        self.set_rate(bits_per_s)

    def set_rate(self, bits_per_s):
        self.rate = bits_per_s / 8.0                # bytes per second
        self.capacity = self.rate * self.burst_s

    def _refill(self, now):
        if self.updated is None:
            self.tokens = self.capacity
        else:
            self.tokens = min(self.capacity, self.tokens + max(0.0, now - self.updated) * self.rate)
        self.updated = now

    def take(self, size, now):
        """True and the bytes are spent, or False and nothing is. A frame larger than the whole bucket goes
        when the bucket is full, and leaves a debt: it would never fit otherwise."""
        with self.lock:
            self._refill(now)
            if self.tokens >= min(size, self.capacity):
                self.tokens -= size
                return True
            return False

    def spend(self, size, now):
        """Bytes that are sent in any case (answers, downloads): they count, and may leave a debt."""
        with self.lock:
            self._refill(now)
            self.tokens = max(self.tokens - size, -self.capacity)

    def free(self, now):
        with self.lock:
            self._refill(now)
            return self.tokens


class Meter:
    """Bytes and frames per second over the last `window_s`."""

    def __init__(self, window_s=2.0):
        self.window_s = window_s
        self.events = collections.deque()
        self.bytes = 0

    def add(self, size, now):
        self.events.append((now, size))
        self.bytes += size

    def _trim(self, now):
        while self.events and now - self.events[0][0] > self.window_s:
            self.bytes -= self.events.popleft()[1]

    def rates(self, now):
        """(bits per second, frames per second)"""
        self._trim(now)
        return 8.0 * self.bytes / self.window_s, len(self.events) / self.window_s


class Outlet:
    """What one connection has had of one stream."""

    def __init__(self, enabled):
        self.enabled = enabled
        self.sent_sequence, self.sent_at = 0, None
        self.turn_at = None                         # the turn the last frame went out in: see due()
        self.meter = Meter()
        self.frames = self.dropped_budget = self.dropped_link = self.skipped = 0
        self.last_size = 0                          # size of the last frame sent: the estimate for the next
        self.dropped_sequence = 0

    def due(self, sequence, rate_hz, now):
        """Is there something new, and has the stream waited its turn?

        Turns come every 1 / rate_hz. A frame that went out late in its turn lets the next one go that much
        sooner, but never sooner than half a turn after it: a camera as fast as the stream is not cut down
        to every other frame by when its frames happen to arrive, and over any while no more than rate_hz
        frames a second go out."""
        if not self.enabled or sequence == self.sent_sequence or rate_hz <= 0.0:
            return False
        if self.sent_at is None or self.turn_at is None:
            return True
        turn = 1.0 / rate_hz
        return now >= max(self.turn_at + turn, self.sent_at + 0.5 * turn) - 1e-3

    def sent(self, sequence, size, now, rate_hz=0.0):
        if self.sent_sequence and sequence - self.sent_sequence > 1:
            self.skipped += sequence - self.sent_sequence - 1       # items that were never sent: by design
        if self.sent_at is None or self.turn_at is None or rate_hz <= 0.0:
            self.turn_at = now
        else:                                       # the next turn; at most half a turn of lateness is kept
            self.turn_at = max(self.turn_at + 1.0 / rate_hz, now - 0.5 / rate_hz)
        self.sent_sequence, self.sent_at, self.last_size = sequence, now, size
        self.frames += 1
        self.meter.add(size, now)

    def dropped(self, reason, sequence):
        """Count an item that was held back, once, however often it is tried."""
        if sequence != self.dropped_sequence:
            self.dropped_sequence = sequence
            if reason == 'link':
                self.dropped_link += 1
            else:
                self.dropped_budget += 1


class Link:
    """What was sent to one browser and is not reported as arrived: how much, and since when."""

    MARKS = 2048                                    # frames remembered; beyond that the oldest are merged

    def __init__(self):
        self.sent = self.arrived = 0
        self.marks = collections.deque()            # (bytes sent in all after a frame, when it was sent)

    def on_sent(self, size, now):
        self.sent += size
        if len(self.marks) >= self.MARKS:           # keep the oldest time: the wait is never understated
            _, oldest = self.marks.popleft()
            total, _ = self.marks.popleft()
            self.marks.appendleft((total, oldest))
        self.marks.append((self.sent, now))

    def on_report(self, arrived):
        if isinstance(arrived, (int, float)) and not isinstance(arrived, bool):
            self.arrived = max(self.arrived, min(int(arrived), self.sent))
            while self.marks and self.marks[0][0] <= self.arrived:
                self.marks.popleft()

    def backlog(self):
        return self.sent - self.arrived

    def waiting_s(self, now):
        """How long the oldest frame that is not reported as arrived has been on its way."""
        return max(0.0, now - self.marks[0][1]) if self.marks else 0.0


# When the budget is short, a stream of that group waits this many of its turns for each turn that a stream
# of group 1 waits: small data first, then maps, then pictures and the 3D map.
WEIGHT = {0: 1.0, 1: 1.0, 2: 2.0, 3: 4.0}


def urgency(outlet, rate_hz, group, now):
    """How overdue a stream is: the turns it has waited (1 = just due) divided by the weight of its group.
    A stream that has sent nothing yet is the most overdue of all."""
    if outlet.sent_at is None:
        return float('inf')
    return (now - outlet.sent_at) * rate_hz / WEIGHT[group]


def order(names, outlets, group, rates, now):
    """The streams in the order they are served: group 0, then the most overdue first."""
    def key(name):
        if group[name] == 0:
            return (0, 0.0, 0)
        return (1, -urgency(outlets[name], rates.get(name, 0.0), group[name], now), group[name])
    return sorted(names, key=key)


def choose(outlets, sequences, rates, group, now):
    """The streams of one connection that have something new to send now, in serving order."""
    return order([name for name, outlet in outlets.items()
                  if outlet.due(sequences.get(name, 0), rates.get(name, 0.0), now)], outlets, group, rates, now)


def wait_behind(names, sequences, outlets, group):
    """The streams behind one that waits for the budget are not sent either: count their items as held."""
    for name in names:
        if group[name] != 0:
            outlets[name].dropped('budget', sequences[name])


def admit(name, sequence, size, outlets, group, budget, link, wait_limit_s, now, charge=True):
    """May this item go? '' = yes; otherwise the reason it is held back ('link' or 'budget').

    With charge=False nothing is spent: that is the question asked before a picture is encoded, with the
    size of the last one, so that no picture is made only to be thrown away.
    """
    if group[name] == 0:
        if charge:
            budget.spend(size, now)
        return ''
    if link.waiting_s(now) > wait_limit_s:
        outlets[name].dropped('link', sequence)
        return 'link'
    if charge:
        fits = budget.take(size, now)
    else:
        fits = budget.free(now) >= min(size, budget.capacity)
    if not fits:
        outlets[name].dropped('budget', sequence)
        return 'budget'
    return ''
