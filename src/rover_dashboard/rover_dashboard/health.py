"""Connected, Warning, Error or Disconnected: the state of a topic, of a node and of a whole component,
worked out from message rates, message ages and the nodes' own diagnostics.

    disconnected    nothing publishes the topic, or nothing has arrived for `lost_s`
    error           a publisher is there but no message came, or the last one is older than `stale_s`
                    (three periods of the expected rate if that is longer); a node reports ERROR
    warning         messages arrive at less than `warn_share` of the expected rate; a node reports WARN
    connected       everything else

No ROS imports; times are seconds of a steady clock.
"""
import collections

CONNECTED, WARNING, ERROR, DISCONNECTED = 'connected', 'warning', 'error', 'disconnected'
RANK = {CONNECTED: 0, WARNING: 1, ERROR: 2, DISCONNECTED: 3}
LIMITS = {'warn_share': 0.8, 'stale_s': 1.0, 'lost_s': 5.0}


class Watch:
    """Arrival times of the messages of one topic. on_message() may be called from another thread than
    the one that reads."""

    def __init__(self, expected_hz=0.0):
        self.window_s = max(2.0, 5.0 / expected_hz) if expected_hz > 0.0 else 10.0
        self.arrivals = collections.deque()
        self.total, self.first, self.last, self.latency_s = 0, None, None, None

    def on_message(self, now, latency_s=None):
        self.arrivals.append(now)
        self.total += 1
        self.first = now if self.first is None else self.first
        self.last, self.latency_s = now, latency_s

    def rate(self, now):
        while self.arrivals and now - self.arrivals[0] > self.window_s:
            self.arrivals.popleft()
        if self.first is None:
            return 0.0
        return len(self.arrivals) / min(self.window_s, max(now - self.first, 0.2))

    def age(self, now):
        return None if self.last is None else max(0.0, now - self.last)


def topic_state(total, age_s, rate_hz, expected_hz, publishers, limits=LIMITS):
    """(state, sentence) of one topic. expected_hz 0 = a topic that is sent on change: no rate is asked of
    it, and it is not judged by its age either."""
    if total == 0:
        if publishers == 0:
            return DISCONNECTED, 'no publisher'
        if expected_hz <= 0.0:
            return CONNECTED, 'publisher present, nothing sent yet'
        return ERROR, 'publisher present, no message'
    if expected_hz <= 0.0:
        if publishers == 0:
            return DISCONNECTED, 'publisher gone, last message %.0f s ago' % age_s
        return CONNECTED, 'last message %.0f s ago' % age_s
    if age_s > limits['lost_s']:
        return DISCONNECTED, 'no message for %.0f s' % age_s
    if age_s > max(limits['stale_s'], 3.0 / expected_hz):
        return ERROR, 'last message %.1f s ago' % age_s
    if rate_hz < limits['warn_share'] * expected_hz:
        return WARNING, '%.1f Hz, expected %.0f' % (rate_hz, expected_hz)
    return CONNECTED, '%.1f Hz' % rate_hz


def node_state(level, age_s, message, limits=LIMITS):
    """(state, sentence) of one entry of /diagnostics. level: 0 OK, 1 WARN, 2 ERROR, 3 STALE."""
    if age_s > limits['lost_s']:
        return DISCONNECTED, 'no diagnostics for %.0f s' % age_s
    return {0: CONNECTED, 1: WARNING}.get(level, ERROR), message


def unheard(others_since, heard_at, now, limit_s):
    """Whether the backend hears none of the nodes that are there: other nodes have offered their reports
    since `others_since` (None: none does), the last message of another node came at `heard_at`, and for
    longer than `limit_s` neither changed. Nodes that are not there at all are a different matter: then the
    topics say Disconnected."""
    if others_since is None:
        return False
    return now - max(others_since, heard_at) > limit_s


def worst(parts):
    """(state, sentence) of the part that is worst off; parts = [(name, state, sentence), ...]."""
    if not parts:
        return DISCONNECTED, 'nothing to judge by'
    name, state, sentence = max(parts, key=lambda part: RANK[part[1]])
    return state, sentence if state == CONNECTED else '%s: %s' % (name, sentence)
