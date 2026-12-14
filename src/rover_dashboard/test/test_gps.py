"""The fix and the track for the map (gps.py). Positions here are made up for the test: no ROS, no topic."""
import math

import pytest

from rover_dashboard import gps

LAT, LON = 28.6139, 77.2090                     # an origin for the arithmetic
NO_COVARIANCE = [0.0] * 9


def metres_north(metres):
    return LAT + math.degrees(metres / gps.EARTH_M)


def metres_east(metres):
    return LON + math.degrees(metres / gps.EARTH_M / math.cos(math.radians(LAT)))


def add(track, lat, lon, now, status=0, alt=210.0, covariance=NO_COVARIANCE, kind=0):
    track.add(lat, lon, alt, status, 1, covariance, kind, now, now)


def test_distances_and_bearings_on_the_ground():
    distance, bearing = gps.distance_bearing(LAT, LON, metres_north(100.0), LON)
    assert distance == pytest.approx(100.0, abs=0.01) and bearing == pytest.approx(0.0, abs=1e-6)
    distance, bearing = gps.distance_bearing(LAT, LON, LAT, metres_east(50.0))
    assert distance == pytest.approx(50.0, abs=0.01) and bearing == pytest.approx(90.0, abs=0.01)
    east, north = gps.local_metres(LAT, LON, metres_north(-20.0), metres_east(-30.0))
    assert east == pytest.approx(-30.0, abs=0.01) and north == pytest.approx(-20.0, abs=0.01)
    assert gps.distance_bearing(LAT, LON, metres_north(-5.0), LON)[1] == pytest.approx(180.0, abs=1e-6)


def test_targets_are_read_and_wrong_ones_refused():
    assert gps.parse_targets(['Drop A, 28.61, 77.20', '', 'Base, camp, -33.5, 151.25']) == [
        ('Drop A', 28.61, 77.20), ('Base, camp', -33.5, 151.25)]
    for wrong in (['28.61, 77.20'], ['A, north, 77.2'], ['A, 95.0, 77.2'], ['A, 28.6, 181.0'], ['A, nan, 7']):
        with pytest.raises(ValueError):
            gps.parse_targets(wrong)


def test_a_message_without_a_fix_is_no_position_and_not_on_the_track():
    track = gps.Track()
    assert track.current(0.0) == (None, 'no GNSS message has arrived')
    add(track, LAT, LON, 1.0, status=-1)
    document = track.document(1.5)
    assert document['fix']['located'] is False and document['fix']['lat'] is None
    assert document['fix']['status_text'] == 'NO FIX' and document['track'] == [] and document['origin'] is None
    assert 'no fix' in track.current(1.5)[1]
    add(track, float('nan'), LON, 2.0)
    assert track.document(2.0)['fix']['located'] is False


def test_the_accuracy_is_given_only_when_the_receiver_gives_a_covariance():
    track = gps.Track()
    add(track, LAT, LON, 1.0)
    assert track.document(1.0)['fix']['accuracy_m'] is None and track.document(1.0)['fix']['covariance'] == 'unknown'
    add(track, LAT, LON, 2.0, covariance=[4.0, 0, 0, 0, 2.25, 0, 0, 0, 9.0], kind=2)
    fix = track.document(2.0)['fix']
    assert fix['accuracy_m'] == pytest.approx(math.sqrt((4.0 + 2.25) / 2.0), abs=0.01)
    assert fix['vertical_m'] == 3.0 and fix['covariance'] == 'diagonal known' and fix['alt'] == 210.0


def test_the_track_keeps_a_point_every_spacing_and_thins_its_older_half():
    track = gps.Track(spacing_m=1.0, limit=20)
    for step in range(100):                                 # 0.4 m apart: every third point is kept
        add(track, metres_north(0.4 * step), LON, float(step))
    assert 10 <= len(track.points) <= 20
    first, last = track.points[0], track.points[-1]
    assert first == (LAT, LON) and gps.distance_bearing(*last, metres_north(39.6), LON)[0] < 1.0
    document = track.document(100.0)
    assert document['origin'] == [LAT, LON] and document['track'][0] == [0, 0]
    assert abs(document['track'][-1][1] - 396) <= 10        # decimetres north of the origin


def test_course_over_ground_only_once_the_rover_has_moved():
    track = gps.Track()
    for second in range(4):
        add(track, LAT, LON, float(second))                 # standing: GNSS noise is no course
    assert track.document(4.0)['course_deg'] is None
    for second in range(4, 10):
        add(track, LAT, metres_east(0.5 * (second - 3)), float(second))     # 0.5 m/s to the east
    document = track.document(10.0)
    assert document['course_deg'] == pytest.approx(90.0, abs=0.5)
    assert document['speed_mps'] == pytest.approx(0.5, abs=0.05)


def test_a_site_takes_only_a_fresh_fix():
    track = gps.Track()
    add(track, LAT, LON, 10.0, covariance=[1.0, 0, 0, 0, 1.0, 0, 0, 0, 4.0], kind=2)
    fix, why = track.current(11.0)
    assert why == '' and fix['lat'] == LAT and fix['accuracy_m'] == 1.0
    fix, why = track.current(13.2)
    assert fix is None and '3 s old' in why


def test_targets_get_distance_and_bearing_from_the_rover():
    track = gps.Track()
    assert track.document(0.0, [('Drop A', LAT, LON)])['targets'][0]['distance_m'] is None    # no fix: none
    add(track, LAT, LON, 1.0)
    row = track.document(1.0, [('Drop A', metres_north(30.0), metres_east(40.0))])['targets'][0]
    assert row['distance_m'] == pytest.approx(50.0, abs=0.1) and row['bearing_deg'] == pytest.approx(53.1, abs=0.2)
