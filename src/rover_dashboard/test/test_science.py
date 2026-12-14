"""ABEx records and panoramas (science.py, panorama.py). The readings, positions and pictures here are made up
for the test: no ROS topic, no camera. The panorama pictures are views of a made-up round scene from a camera
that turns on the spot, as the rover's does when it turns for a panorama."""
import csv
import json
import math
import os
import zipfile

import cv2
import numpy as np
import pytest

from rover_dashboard import panorama, science

FIX = {'lat': 28.6139012, 'lon': 77.2090034, 'alt': 216.4, 'accuracy_m': 1.8, 'status_text': 'FIX',
       'covariance': 'diagonal known', 'located': True, 'age_s': 0.2}


class Clock:
    def __init__(self, start=0.0):
        self.now = start

    def __call__(self):
        return self.now


def records(tmp_path, entries=science.DEFAULT_CHANNELS, **changed):
    clock, wall = Clock(), Clock(1801234567.0)
    return science.Science(science.parse_channels(entries), str(tmp_path / 'abex'), clock=clock, wall=wall,
                           **changed), clock, wall


def textured(width, height, seed=3):
    """A scene with grit, blobs and lines in it, so that pictures of it have features to match. (Blobs alone,
    of a few colours, are too alike: the stitcher then cannot tell the pictures' directions apart.)"""
    rng = np.random.default_rng(seed)
    grit = rng.integers(40, 110, (height // 4 + 1, width // 4 + 1, 3)).astype(np.uint8)
    scene = np.ascontiguousarray(cv2.resize(grit, None, fx=4, fy=4, interpolation=cv2.INTER_NEAREST)[:height, :width])
    for _ in range(width // 5):
        centre = (int(rng.integers(0, width)), int(rng.integers(0, height)))
        cv2.circle(scene, centre, int(rng.integers(3, 30)), [int(c) for c in rng.integers(0, 255, 3)], -1)
    for _ in range(width // 25):
        a = (int(rng.integers(0, width)), int(rng.integers(0, height)))
        b = (int(rng.integers(0, width)), int(rng.integers(0, height)))
        cv2.line(scene, a, b, [int(c) for c in rng.integers(0, 255, 3)], 2)
    return scene


def turning_views(count, step_deg, size=(640, 480), fov_deg=70.0):
    """Pictures of a pinhole camera turning on the spot inside a textured cylinder, `step_deg` apart."""
    width, height = size
    focal = (width / 2.0) / math.tan(math.radians(fov_deg) / 2.0)
    around = 3600
    radius = around / (2.0 * math.pi)                       # pixels of the cylinder's texture per radian
    texture = textured(around, int(2.2 * radius * math.tan(math.radians(fov_deg) / 2.0) * height / width) + 40)
    u, v = np.meshgrid(np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32))
    x, y = (u - width / 2.0) / focal, (v - height / 2.0) / focal
    views = []
    for number in range(count):
        angle = np.radians(number * step_deg) + np.arctan(x)
        column = (angle * radius) % around
        row = texture.shape[0] / 2.0 + y / np.sqrt(x * x + 1.0) * radius
        views.append(cv2.remap(texture, column.astype(np.float32), row.astype(np.float32), cv2.INTER_LINEAR))
    return views


def jpeg(picture):
    return cv2.imencode('.jpg', picture, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tobytes()


def test_the_rulebooks_channels_are_there_by_default_and_wrong_ones_refused():
    channels = science.parse_channels(science.DEFAULT_CHANNELS)
    required = [c.key for c in channels if c.required]
    assert required == ['soil_temperature', 'soil_humidity', 'soil_ph', 'air_pressure']
    assert channels[0].unit == '°C' and channels[0].type == 'temperature'
    for wrong in (['a | A | /a | float32'], ['A | A | /a | float32 | x'], ['a | A | a | float32 | x'],
                  ['a | A | /a | float32 | x | maybe'], ['a | A | /a | string | x']):
        with pytest.raises(ValueError):
            science.parse_channels(wrong)


def test_numbers_are_shown_in_the_unit_of_their_channel():
    assert science.shown('humidity', '%', 0.42) == pytest.approx(42.0)
    assert science.shown('pressure', 'hPa', 101325.0) == pytest.approx(1013.25)
    assert science.shown('pressure', 'kPa', 101325.0) == pytest.approx(101.325)
    assert science.shown('range', 'cm', 0.12) == pytest.approx(12.0)
    assert science.shown('float32', 'pH', 6.8) == 6.8


def test_a_channel_shows_only_what_arrived(tmp_path):
    kit, clock, _ = records(tmp_path)
    rows = {row['key']: row for row in kit.document()['channels']}
    assert rows['soil_ph']['value'] is None and rows['soil_ph']['count'] == 0 and rows['soil_ph']['age_s'] is None
    kit.on_value('soil_humidity', 0.31, 5.0)
    kit.on_value('soil_ph', float('nan'), 5.0)
    clock.now = 2.5
    rows = {row['key']: row for row in kit.document()['channels']}
    assert rows['soil_humidity']['value'] == 31.0 and rows['soil_humidity']['age_s'] == 2.5
    assert rows['soil_ph']['invalid'] is True and rows['soil_ph']['value'] is None
    kit.on_value('not_a_channel', 1.0, 0.0)                 # a topic nobody configured changes nothing


def test_sites_readings_and_notes_are_written_for_the_report(tmp_path):
    kit, clock, wall = records(tmp_path)
    assert kit.document()['expedition'] == ''                # nothing written before the first site
    assert kit.new_site('crater rim', FIX, '') == 1
    assert kit.new_site('', None, 'the GNSS has no fix (NO FIX)') == 2
    kit.on_value('soil_temperature', 18.25, 0.0)
    kit.on_value('air_pressure', 95210.0, 0.0)
    clock.now = 1.5
    assert kit.log_readings(1) == 2
    kit.note(1, 'reddish, dry crust over damp soil')
    kit.locate(2, FIX, '')
    folder = os.path.join(str(tmp_path / 'abex'), kit.document()['expedition'])
    assert kit.document()['expedition'] == 'abex_20270129_145607'
    with open(os.path.join(folder, 'sites.csv')) as source:
        sites = list(csv.DictReader(source))
    assert sites[0]['name'] == 'crater rim' and sites[0]['latitude'] == '28.6139012'
    assert sites[0]['time_utc'] == '2027-01-29 14:56:07 UTC' and sites[0]['accuracy_m'] == '1.8'
    assert sites[0]['note'].startswith('reddish') and sites[1]['name'] == 'site 2' and sites[1]['fix'] == 'FIX'
    with open(os.path.join(folder, 'readings.csv')) as source:
        readings = list(csv.DictReader(source))
    assert readings[0]['soil_temperature_°C'] == '18.25' and readings[0]['air_pressure_hPa'] == '952.1'
    assert readings[0]['soil_ph_pH'] == '' and readings[0]['soil_temperature_age_s'] == '1.5'
    with open(os.path.join(folder, 'abex.json')) as source:
        document = json.load(source)
    assert document['sites'][0]['readings'] == 1 and len(document['channels']) == 8
    with pytest.raises(LookupError):
        kit.log_readings(7)
    with pytest.raises(LookupError, match='no fix'):
        kit.locate(1, None, 'the GNSS has no fix (NO FIX)')


def test_a_site_without_a_fix_has_no_made_up_position(tmp_path):
    kit, _, _ = records(tmp_path)
    kit.new_site('pit', None, 'no GNSS message has arrived')
    site = kit.document()['sites'][0]
    assert site['lat'] is None and site['lon'] is None and site['fix'] == 'none'
    assert site['fix_note'] == 'no GNSS message has arrived'
    assert 'position: none' in science.place_text(site)


def test_a_photograph_is_kept_as_the_camera_made_it_with_where_and_when(tmp_path):
    kit, _, _ = records(tmp_path)
    kit.new_site('crater rim', FIX, '')
    data = jpeg(textured(1920, 1080))
    name, size = kit.photo(1, data, FIX, '')
    folder = os.path.join(str(tmp_path / 'abex'), kit.document()['expedition'])
    assert name == 'site_01/photo_01.jpg' and size == (1920, 1080)
    with open(os.path.join(folder, name), 'rb') as source:
        assert source.read() == data
    with open(os.path.join(folder, 'site_01', 'photo_01.json')) as source:
        about = json.load(source)
    assert about['lat'] == FIX['lat'] and about['size'] == [1920, 1080]
    assert kit.document()['sites'][0]['photos'] == ['site_01/photo_01.jpg']


def wait_for(kit, state, seconds=90.0):
    kit.stitcher.submit(lambda: None).result(seconds)
    return kit.document()['sites'][0]['panoramas'][-1]


def test_a_panorama_is_taken_while_the_rover_turns_and_stitched_with_its_caption(tmp_path):
    kit, clock, _ = records(tmp_path, interval_s=1.0, stitch_width=640)
    kit.new_site('crater rim', FIX, '')
    assert kit.start_panorama(1, 90.0, FIX, '') == 1
    with pytest.raises(LookupError):
        kit.start_panorama(1, None, FIX, '')                # one at a time
    views = turning_views(14, 22.0)                         # 286 degrees and the camera's 70
    assert kit.take(0, None, clock.now) == ''                 # no picture yet
    sequence = 0
    for index, view in enumerate(views):
        sequence += 1
        clock.now += 0.6
        if index:
            assert kit.take(sequence, jpeg(view), clock.now - 0.05) == ''   # 0.6 s after the last: too soon
        clock.now += 0.4
        assert kit.take(sequence, jpeg(view), clock.now - 0.05) == 'taken'
        assert kit.take(sequence, jpeg(view), clock.now) == ''               # the same picture again
    assert kit.take(sequence + 1, jpeg(views[0]), clock.now - 2.0) == ''    # an old picture
    taking = kit.document()['taking']
    assert taking['frames'] == 14 and taking['site'] == 1
    kit.stop_panorama()
    record = wait_for(kit, 'done')
    assert record['state'] == 'done', record['message']
    width, height = record['size']
    assert record['ratio'] >= panorama.MIN_RATIO and width / height == pytest.approx(record['ratio'], abs=0.01)
    folder = os.path.join(str(tmp_path / 'abex'), kit.document()['expedition'])
    stitched = cv2.imread(os.path.join(folder, record['file']))
    assert stitched is not None and stitched.shape[1] == width and stitched.shape[0] > height       # the band
    assert len(os.listdir(os.path.join(folder, 'site_01', 'panorama_01'))) == 14
    with open(os.path.join(folder, 'site_01', 'panorama_01.json')) as source:
        about = json.load(source)
    assert '28.6139012 N, 77.2090034 E (WGS 84)' in about['caption'][1]
    assert 'accuracy +/- 1.8 m' in about['caption'][1] and '90 deg from north' in about['caption'][2]
    assert 'at least 1:3' in about['caption'][2]


def test_pictures_that_do_not_overlap_are_not_stitched_and_are_kept(tmp_path):
    kit, clock, _ = records(tmp_path, interval_s=0.5)
    kit.new_site('pit', FIX, '')
    kit.start_panorama(1, None, None, 'no GNSS message has arrived')
    for number in range(3):
        clock.now += 1.0
        kit.take(number + 1, jpeg(textured(640, 480, seed=10 + number)), clock.now)
    kit.stop_panorama()
    record = wait_for(kit, 'failed')
    assert record['state'] == 'failed' and 'pictures are kept' in record['message']
    assert record['lat'] is None


def test_a_panorama_ends_by_itself_when_it_has_its_most_pictures(tmp_path):
    kit, clock, _ = records(tmp_path, interval_s=0.2, most_frames=3)
    kit.new_site('pit', FIX, '')
    kit.start_panorama(1, None, FIX, '')
    answers = []
    for number in range(4):
        clock.now += 1.0
        answers.append(kit.take(number + 1, jpeg(textured(320, 240, seed=number)), clock.now))
    assert answers == ['taken', 'taken', 'full', ''] and kit.document()['taking'] is None
    wait_for(kit, 'failed')
    with pytest.raises(LookupError):
        kit.stop_panorama()


def test_a_cancelled_panorama_keeps_its_pictures_and_frees_the_camera(tmp_path):
    kit, clock, _ = records(tmp_path)
    kit.new_site('pit', FIX, '')
    kit.start_panorama(1, None, FIX, '')
    clock.now += 2.0
    kit.take(1, jpeg(textured(320, 240)), clock.now)
    kit.cancel_panorama()
    assert kit.document()['taking'] is None and kit.document()['sites'][0]['panoramas'][0]['state'] == 'cancelled'
    assert kit.start_panorama(1, None, FIX, '') == 2


def test_the_whole_expedition_comes_as_one_zip(tmp_path):
    kit, _, _ = records(tmp_path)
    with pytest.raises(LookupError):
        kit.archive()
    kit.new_site('crater rim', FIX, '')
    kit.photo(1, jpeg(textured(320, 240)), FIX, '')
    source, size, name = kit.archive()
    with zipfile.ZipFile(source) as bundle:
        names = sorted(bundle.namelist())
    assert size > 0 and name == kit.document()['expedition']
    assert names == sorted('%s/%s' % (name, entry) for entry in (
        'abex.json', 'readings.csv', 'sites.csv', 'site_01/photo_01.jpg', 'site_01/photo_01.json'))
    kit.new_expedition()
    assert kit.document()['expedition'] == '' and kit.document()['sites'] == []


def test_a_browser_gets_the_pictures_of_the_records_and_nothing_else(tmp_path):
    kit, _, _ = records(tmp_path)
    with pytest.raises(LookupError):
        kit.open_picture('site_01/photo_01.jpg')                 # nothing recorded yet
    kit.new_site('crater rim', FIX, '')
    data = jpeg(textured(320, 240))
    kit.photo(1, data, FIX, '')
    source, size = kit.open_picture('site_01/photo_01.jpg')
    with source:
        assert source.read() == data and size == len(data)
    for name in ('site_01/photo_02.jpg', 'site_01/photo_01.json', 'sites.csv', '../abex.json',
                 'site_01/../../x/photo_01.jpg', '/etc/passwd', ''):
        with pytest.raises(LookupError):
            kit.open_picture(name)


def test_the_inner_box_has_no_empty_pixel():
    mask = np.zeros((60, 200), bool)
    mask[10:50, 5:195] = True
    mask[10:14, 5:40] = False                               # a bite out of a corner
    x0, y0, x1, y1 = panorama.inner_box(mask)
    assert mask[y0:y1, x0:x1].all() and (x1 - x0) * (y1 - y0) > 0.7 * 40 * 190
