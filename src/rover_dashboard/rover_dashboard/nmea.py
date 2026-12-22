"""NMEA 0183, the text a GNSS receiver sends, as plain values: what gps_reader.py needs to make a NavSatFix.

A receiver sends lines like

    $GNGGA,123519.00,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*5A

`$`, two letters for the satellite system (GP GPS, GL GLONASS, GA Galileo, GB or BD BeiDou, GN several), three
for the kind of sentence, the fields, `*` and a checksum. Read here:

    GGA   the fix: position, quality, satellites used, HDOP, height
    GST   the receiver's own error estimate (not every receiver sends it)
    GSA   2D or 3D fix, PDOP / HDOP / VDOP
    RMC   speed and course over ground, date

Nothing is filled in: a field the receiver leaves empty is None.

No ROS imports, no serial port.
"""
import math

# GGA's fix quality as NavSatStatus.status: -1 no fix, 0 fix, 1 with satellite-based augmentation (SBAS, or
# another differential correction), 2 with ground-based augmentation (RTK fixed or float)
STATUS_OF_QUALITY = {0: -1, 1: 0, 2: 1, 3: 0, 4: 2, 5: 2, 6: -1, 9: 1}
QUALITY_TEXT = {0: 'no fix', 1: 'fix', 2: 'differential fix', 3: 'PPS fix', 4: 'RTK fixed', 5: 'RTK float',
                6: 'dead reckoning only', 9: 'SBAS fix'}
# Without a GST sentence the receiver gives no error estimate, only HDOP (how well the satellites are spread).
# The usual rough figure is then HDOP times a typical range error in metres for that kind of fix, and the fix
# is marked "approximated". The figures are those of ROS's nmea_navsat_driver, except 2 (it trusts a
# differential fix to 0.1 m, which a receiver with SBAS does not reach).
RANGE_ERROR_M = {1: 4.0, 2: 3.0, 3: 4.0, 4: 0.02, 5: 4.0, 9: 3.0}
COVARIANCE_UNKNOWN, COVARIANCE_APPROXIMATED, COVARIANCE_DIAGONAL_KNOWN = 0, 1, 2


def checksum(body):
    """The checksum of what stands between `$` and `*`: all its characters XORed, as two hex digits."""
    value = 0
    for character in body.encode('ascii', 'replace'):
        value ^= character
    return '%02X' % value


def sentence(line):
    """(talker, kind, fields) of one line if it is a whole NMEA sentence with the right checksum, else None.
    ('GN', 'GGA', ['123519.00', '4807.038', 'N', ...])"""
    line = line.strip()
    start = line.rfind('$')                 # binary messages of the receiver may stand in front of it
    if start < 0 or '*' not in line[start:]:
        return None
    body, _, given = line[start + 1:].rpartition('*')
    if given[:2].upper() != checksum(body):
        return None
    fields = body.split(',')
    if len(fields[0]) != 5 or not fields[0].isalnum():
        return None
    return fields[0][:2], fields[0][2:], fields[1:]


def number(text):
    """A field as a number, None when it is empty or not a number."""
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def degrees(text, hemisphere):
    """'4807.038', 'N' (degrees and minutes, ddmm.mmm) as decimal degrees: 48.1173. South and west are
    negative. None when the field is empty."""
    value = number(text)
    if value is None or hemisphere not in ('N', 'S', 'E', 'W'):
        return None
    whole = int(value // 100)
    result = whole + (value - whole * 100) / 60.0
    return -result if hemisphere in ('S', 'W') else result


def field(fields, index):
    return fields[index] if index < len(fields) else ''


def parse(line):
    """One line as {'kind': 'GGA', ...} with the values named below, or None when it is not a sentence read
    here (or its checksum is wrong)."""
    found = sentence(line)
    if found is None:
        return None
    talker, kind, f = found
    if kind == 'GGA':
        quality = number(field(f, 5))
        return {'kind': kind, 'talker': talker, 'time': field(f, 0),
                'lat': degrees(field(f, 1), field(f, 2)), 'lon': degrees(field(f, 3), field(f, 4)),
                'quality': int(quality) if quality is not None else 0,
                'satellites': int(number(field(f, 6)) or 0), 'hdop': number(field(f, 7)),
                'altitude_msl': number(field(f, 8)), 'geoid_separation': number(field(f, 10))}
    if kind == 'GST':       # standard deviations of the latitude, longitude and height errors, metres
        return {'kind': kind, 'talker': talker, 'std_lat': number(field(f, 5)), 'std_lon': number(field(f, 6)),
                'std_alt': number(field(f, 7))}
    if kind == 'GSA':
        mode = number(field(f, 1))
        return {'kind': kind, 'talker': talker, 'fix': int(mode) if mode is not None else 1,     # 1 none, 2 2D, 3 3D
                'pdop': number(field(f, 14)), 'hdop': number(field(f, 15)), 'vdop': number(field(f, 16))}
    if kind == 'RMC':
        knots = number(field(f, 6))
        return {'kind': kind, 'talker': talker, 'valid': field(f, 1) == 'A',
                'speed_mps': knots * 0.514444 if knots is not None else None, 'course_deg': number(field(f, 7)),
                'date': field(f, 8), 'time': field(f, 0)}
    return None


def navsat(gga, gst=None):
    """What a sensor_msgs/NavSatFix says for a GGA sentence (and the newest GST, if the receiver sends one):

        {'status', 'latitude', 'longitude', 'altitude', 'covariance' (9 numbers: east, north, up), 'covariance_type'}

    Without a fix the position is NaN, as NavSatFix asks. The altitude is the height above the WGS 84 ellipsoid,
    as NavSatFix defines it: GGA's height above sea level plus its geoid separation; when the receiver sends
    no separation, the height above sea level as it is."""
    status = STATUS_OF_QUALITY.get(gga['quality'], -1)
    located = status >= 0 and gga['lat'] is not None and gga['lon'] is not None
    nan = float('nan')
    altitude = nan
    if located and gga['altitude_msl'] is not None:
        altitude = gga['altitude_msl'] + (gga['geoid_separation'] or 0.0)
    covariance, kind = [0.0] * 9, COVARIANCE_UNKNOWN
    if located and gst and None not in (gst['std_lat'], gst['std_lon'], gst['std_alt']):
        covariance[0], covariance[4], covariance[8] = gst['std_lon'] ** 2, gst['std_lat'] ** 2, gst['std_alt'] ** 2
        kind = COVARIANCE_DIAGONAL_KNOWN
    elif located and gga['hdop'] is not None and gga['quality'] in RANGE_ERROR_M:
        horizontal = gga['hdop'] * RANGE_ERROR_M[gga['quality']]
        covariance[0] = covariance[4] = horizontal ** 2
        covariance[8] = (2.0 * horizontal) ** 2
        kind = COVARIANCE_APPROXIMATED
    return {'status': status if located else -1,
            'latitude': gga['lat'] if located else nan, 'longitude': gga['lon'] if located else nan,
            'altitude': altitude, 'covariance': covariance, 'covariance_type': kind}


def lines_of(pending):
    """(whole text lines, rest) of the bytes read so far from the receiver. A receiver may send binary messages
    between its sentences (u-blox's UBX): what is not text is dropped, and a "line" that never ends is cut."""
    *whole, rest = pending.split(b'\n')
    if len(rest) > 1024:
        rest = b''
    return [line.decode('ascii', 'ignore') for line in whole], rest
