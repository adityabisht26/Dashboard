"""The GPS inside a Ubiquiti airOS radio (the rover's Rocket Prism 5AC), read from the radio's own web interface.

The radio has a GPS receiver for its own timing. It gives the position only to someone who has logged in to its
web interface, as a browser does:

    POST https://<radio>/api/auth      username=...&password=...     -> a session cookie
    GET  https://<radio>/status.cgi                                  -> the radio's status as JSON

(the same request the radio's own login page makes: checked against the page's script of airOS 8.7.11; a login
that is refused is answered with 403 and {"error": "..."})

and in that status the part "gps":

    {"lat": 28.6139, "lon": 77.209, "fix": 1, "sats": 9, "dim": 3, "dop": 1.2, "alt": 216.0,
     "last_sync": "2026-12-22 10:43:49", "time_sync_enabled": 1}

(the names and kinds of value as the rover's Rocket Prism 5AC, airOS 8.7.11, gave them on 2026-12-22; the place
here is made up). "fix" 0 means the receiver has no fix; the latitude and longitude beside it are then not a
measurement (airOS puts the place typed into its settings there) and are not passed on. "dim" is read as the
dimensions of the fix, 2 being a fix without a height: only 3 has been seen from the radio.

The DOP says how the satellites stand, not how wrong the place is. On 2026-12-22 the rover stood still indoors
with 5 or 6 satellites: the radio's place went 126 m north and south within 97 s while its DOP was near 2. Judge
the fix under an open sky.

The login is kept in a file on the rover outside the repository: one line, `username password`. A read-only
account of the radio is enough for it (airOS: System, System Accounts, Read-Only Account), and safer in a file
than the administrator's.

Only reads: nothing is changed on the radio. No ROS imports.
"""
import http.cookiejar
import json
import math
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request

SCHEME = 'https'                # the radio's web interface; its certificate is its own, so it is not checked
PREFIX = 'airos://'             # gps.port: airos://192.168.50.185
RANGE_ERROR_M = 4.0             # as nmea.RANGE_ERROR_M for a plain fix: the radio gives a DOP, no error estimate


class RadioError(Exception):
    """Why the radio's GPS could not be read, in words for the operator."""


def host_of(port_setting):
    """'192.168.50.185' of the setting 'airos://192.168.50.185', or '' when the setting is not a radio."""
    return port_setting[len(PREFIX):].strip('/') if str(port_setting).startswith(PREFIX) else ''


def read_login(path):
    """(username, password) from the login file: one line, `username password`."""
    shown, path = path, os.path.expanduser(path)
    try:
        with open(path) as source:
            parts = source.read().split()
    except OSError:
        raise RadioError('the radio\'s login is not there: put one line, "username password" (a read-only account '
                         'of the radio), in %s' % shown)
    if len(parts) != 2:
        raise RadioError('%s does not hold one line "username password"' % shown)
    if parts in (['NAME', 'PASSWORD'], ['username', 'password']):       # an example copied as it stood
        raise RadioError('%s still holds the words of the example (%s %s), not a login: put the name and the '
                         'password of the radio\'s read-only account there' % (shown, parts[0], parts[1]))
    return parts[0], parts[1]


class Radio:
    """A session with one radio's web interface."""

    def __init__(self, host, username, password, timeout_s=3.0):
        self.host, self.username, self.password, self.timeout_s = host, username, password, timeout_s
        self.base = '%s://%s' % (SCHEME, host)
        context = ssl.create_default_context()
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
            urllib.request.HTTPSHandler(context=context))
        self.logged_in = False

    def fetch(self, path, form=None):
        """The body of one request, as bytes. RadioError says what went wrong."""
        request = urllib.request.Request(self.base + path, data=urllib.parse.urlencode(form).encode() if form else None)
        try:
            with self.opener.open(request, timeout=self.timeout_s) as answer:
                return answer.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                self.logged_in = False
                raise RadioError('the radio %s refuses %s (HTTP %d%s)' % (
                    self.host, 'the login' if form else 'to give its status: the session has ended', exc.code,
                    said_by_radio(exc)))
            raise RadioError('the radio %s answers HTTP %d to %s' % (self.host, exc.code, path))
        except (OSError, urllib.error.URLError) as exc:
            self.logged_in = False
            raise RadioError('the radio %s does not answer: %s' % (self.host, getattr(exc, 'reason', exc)))

    def status(self):
        """The radio's status (the JSON of status.cgi) as a dict. Logs in first when there is no session."""
        if not self.logged_in:
            self.fetch('/api/auth', {'username': self.username, 'password': self.password})
            self.logged_in = True
        try:
            return json.loads(self.fetch('/status.cgi'))
        except ValueError:
            self.logged_in = False
            raise RadioError('the radio %s gave no status that can be read (not an airOS 8 radio?)' % self.host)

    def gps(self):
        """The "gps" part of the radio's status. RadioError when the status has none."""
        part = self.status().get('gps')
        if not isinstance(part, dict):
            raise RadioError('the status of the radio %s has no GPS part: is it a model with GPS?' % self.host)
        return part


def said_by_radio(answer):
    """The radio's own word for a refusal: its web interface answers {"error": "..."} with a 403."""
    try:
        reason = json.loads(answer.read()).get('error')
    except (OSError, ValueError, AttributeError):
        return ''
    return ', the radio says: %s' % reason if reason else ''


def number(value):
    """A value of the radio's JSON as a number (it sends some as text), None when it is none."""
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def navsat(gps):
    """What a sensor_msgs/NavSatFix says for the radio's "gps" part: the same values as nmea.navsat() gives.

    Without a fix the position is NaN. The altitude is passed on as the radio gives it. The radio gives one DOP
    and no error estimate: the accuracy is that DOP times RANGE_ERROR_M, marked as approximated."""
    lat, lon = number(gps.get('lat')), number(gps.get('lon'))
    located = bool(number(gps.get('fix'))) and lat is not None and lon is not None \
        and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0 and (lat, lon) != (0.0, 0.0)
    nan = float('nan')
    altitude, dop, dim = number(gps.get('alt')), number(gps.get('dop')), number(gps.get('dim'))
    if dim is not None and dim < 3:             # read as a 2D fix: the height beside it is then not measured
        altitude = None
    covariance, kind = [0.0] * 9, 0
    if located and dop is not None and dop > 0.0:
        horizontal = dop * RANGE_ERROR_M
        covariance[0] = covariance[4] = horizontal ** 2
        covariance[8] = (2.0 * horizontal) ** 2
        kind = 1                                    # approximated
    return {'status': 0 if located else -1, 'latitude': lat if located else nan, 'longitude': lon if located else nan,
            'altitude': altitude if located and altitude is not None else nan,
            'covariance': covariance, 'covariance_type': kind}


def words(gps):
    """The radio's GPS in words: for the log and for /diagnostics."""
    values = navsat(gps)
    satellites, dop, dim = number(gps.get('sats')), number(gps.get('dop')), number(gps.get('dim'))
    text = 'no fix' if values['status'] < 0 else '%dD fix' % dim if dim in (2, 3) else 'fix'
    if satellites is not None:
        text += ', %d satellites' % satellites
    if dop is not None:
        text += ', DOP %.1f' % dop
    if values['status'] >= 0:
        text += ', %.6f %.6f' % (values['latitude'], values['longitude'])
    return text
