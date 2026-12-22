"""NMEA sentences as plain values, and what a NavSatFix says for them (nmea.py). The sentences are the
standard's textbook examples and ones made here; none comes from a receiver of the rover."""
import math

from rover_dashboard import nmea

GGA = '$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47'      # the standard's example
RMC = '$GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W*6A'


def made(body):
    """A sentence with its checksum."""
    return '$%s*%s' % (body, nmea.checksum(body))


def test_a_sentence_is_taken_only_whole_and_with_the_right_checksum():
    assert nmea.sentence(GGA)[:2] == ('GP', 'GGA') and nmea.sentence(GGA)[2][0] == '123519'
    assert nmea.sentence(GGA + '\r\n') is not None                          # as it comes off the wire
    assert nmea.sentence(GGA.replace('*47', '*46')) is None                 # a bit fell over on the way
    assert nmea.sentence(GGA.replace('4807', '4817')) is None
    assert nmea.sentence('GPGGA,123519*00') is None and nmea.sentence('$GPGGA,123519') is None
    assert nmea.sentence(RMC[:-2] + '6a') is not None                       # the checksum in small letters
    assert nmea.sentence('\xb5\x62\x01\x07 binary of the receiver ' + GGA) is not None
    assert nmea.sentence('') is None and nmea.sentence('$*00') is None


def test_degrees_and_minutes_become_decimal_degrees():
    assert abs(nmea.degrees('4807.038', 'N') - 48.1173) < 1e-9
    assert abs(nmea.degrees('01131.000', 'E') - 11.5166667) < 1e-6
    assert nmea.degrees('3351.000', 'S') == -33.85 and nmea.degrees('07010.500', 'W') == -(70 + 10.5 / 60)
    assert nmea.degrees('', 'N') is None and nmea.degrees('4807.038', '') is None
    assert nmea.number('0.9') == 0.9 and nmea.number('') is None and nmea.number('nan') is None


def test_the_position_sentence_is_read_field_by_field():
    fix = nmea.parse(GGA)
    assert fix['kind'] == 'GGA' and fix['quality'] == 1 and fix['satellites'] == 8 and fix['hdop'] == 0.9
    assert (fix['altitude_msl'], fix['geoid_separation']) == (545.4, 46.9)
    searching = nmea.parse(made('GNGGA,101112.00,,,,,0,00,99.99,,,,,,'))    # a receiver that has no fix yet
    assert searching['quality'] == 0 and searching['lat'] is None and searching['altitude_msl'] is None
    assert nmea.parse(made('GPGSV,3,1,11,03,03,111,00')) is None            # satellites in view: not read here
    assert nmea.parse('not a sentence') is None


def test_the_other_sentences():
    moving = nmea.parse(RMC)
    assert moving['valid'] and abs(moving['speed_mps'] - 22.4 * 0.514444) < 1e-9 and moving['course_deg'] == 84.4
    assert moving['date'] == '230394'
    assert nmea.parse(made('GNRMC,101112.00,V,,,,,,,221226,,,N'))['valid'] is False
    spread = nmea.parse(made('GNGSA,A,3,04,05,,09,12,,,24,,,,,2.5,1.3,2.1'))
    assert (spread['fix'], spread['pdop'], spread['hdop'], spread['vdop']) == (3, 2.5, 1.3, 2.1)
    errors = nmea.parse(made('GNGST,172814.0,0.006,0.023,0.020,273.6,0.023,0.020,0.031'))
    assert (errors['std_lat'], errors['std_lon'], errors['std_alt']) == (0.023, 0.020, 0.031)


def test_a_fix_becomes_what_a_navsatfix_says():
    said = nmea.navsat(nmea.parse(GGA))
    assert said['status'] == 0 and abs(said['latitude'] - 48.1173) < 1e-9
    assert abs(said['altitude'] - 592.3) < 1e-9                             # above the ellipsoid: 545.4 + 46.9
    # no error estimate from the receiver: HDOP 0.9 times 4 m, marked as approximated
    assert said['covariance_type'] == nmea.COVARIANCE_APPROXIMATED
    assert abs(said['covariance'][0] - 3.6 ** 2) < 1e-9 and abs(said['covariance'][8] - 7.2 ** 2) < 1e-9
    # with the receiver's own estimate (GST): east from the longitude's error, north from the latitude's
    errors = nmea.parse(made('GNGST,172814.0,0.006,0.023,0.020,273.6,0.5,0.3,0.9'))
    known = nmea.navsat(nmea.parse(GGA), errors)
    assert known['covariance_type'] == nmea.COVARIANCE_DIAGONAL_KNOWN
    assert [round(known['covariance'][i], 4) for i in (0, 4, 8)] == [0.09, 0.25, 0.81]


def test_the_kinds_of_fix_and_no_fix():
    def fix(quality, body='101112.00,2836.8340,N,07712.5400,E,%d,12,0.8,216.0,M,-36.0,M,,'):
        return nmea.navsat(nmea.parse(made('GNGGA,' + body % quality)))
    assert [fix(q)['status'] for q in (0, 1, 2, 4, 5, 6, 9, 7)] == [-1, 0, 1, 2, 2, -1, 1, -1]
    rtk = fix(4)
    assert abs(rtk['latitude'] - (28 + 36.834 / 60)) < 1e-9 and abs(rtk['longitude'] - (77 + 12.54 / 60)) < 1e-9
    assert abs(rtk['altitude'] - 180.0) < 1e-9 and abs(rtk['covariance'][0] - (0.8 * 0.02) ** 2) < 1e-12
    none = fix(0)
    assert math.isnan(none['latitude']) and math.isnan(none['longitude']) and math.isnan(none['altitude'])
    assert none['covariance_type'] == nmea.COVARIANCE_UNKNOWN and none['covariance'] == [0.0] * 9
    # a quality that claims a fix without a position is no fix
    assert nmea.navsat(nmea.parse(made('GNGGA,101112.00,,,,,1,00,,,,,,,')))['status'] == -1
    # no geoid separation from the receiver: the height above sea level as it is; no HDOP: no accuracy
    bare = nmea.navsat(nmea.parse(made('GPGGA,101112.00,2836.8340,N,07712.5400,E,1,05,,216.0,M,,M,,')))
    assert bare['altitude'] == 216.0 and bare['covariance_type'] == nmea.COVARIANCE_UNKNOWN


def test_the_bytes_of_the_receiver_are_cut_into_lines_whatever_else_it_sends():
    stream = (GGA + '\r\n' + RMC + '\r\n').encode() + b'\xb5\x62\x01\x07\x5c\x00 binary \xff\xfe\n' + GGA[:30].encode()
    lines, rest = nmea.lines_of(stream)
    assert [nmea.sentence(line) is not None for line in lines] == [True, True, False]
    assert rest == GGA[:30].encode()                                        # not whole yet: kept for the next read
    lines, rest = nmea.lines_of(rest + GGA[30:].encode() + b'\r\n')
    assert nmea.parse(lines[0])['kind'] == 'GGA' and rest == b''
    assert nmea.lines_of(b'x' * 5000) == ([], b'')                          # a "line" without an end is dropped
