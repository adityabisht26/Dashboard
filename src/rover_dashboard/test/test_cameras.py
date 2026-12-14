"""The CAMERA page's recordings and photos (cameras.py): the AVI files, what happens when the disk is slow or
full, and which files a browser may fetch. Synthetic pictures only."""
import os
import struct
import tempfile
import threading
import time
import types

import cv2
import numpy as np
import pytest

from rover_dashboard import cameras, command_gate, protocol


def jpeg(number, width=64, height=48):
    """A small synthetic JPEG that differs with `number`."""
    image = np.zeros((height, width, 3), np.uint8)
    image[:, :, 1] = (np.arange(width) * 4 + number) % 256
    image[:, :, 2] = number % 256
    return cv2.imencode('.jpg', image)[1].tobytes()


def compressed(number, **size):
    return types.SimpleNamespace(data=jpeg(number, **size))


def raw(number, width=64, height=48):
    image = np.full((height, width, 3), number % 256, np.uint8)
    return types.SimpleNamespace(height=height, width=width, encoding='rgb8', step=width * 3, data=image.tobytes())


def chunks(path):
    """The pictures of an AVI file read by walking its RIFF chunks, and the numbers of its header."""
    with open(path, 'rb') as source:
        data = source.read()
    assert data[:4] == b'RIFF' and data[8:12] == b'AVI '
    riff = struct.unpack_from('<I', data, 4)[0]
    avih = struct.unpack_from('<14I', data, 32)
    movi_size = struct.unpack_from('<I', data, 216)[0]
    assert data[212:216] == b'LIST' and data[220:224] == b'movi'
    pictures, at = [], 224
    while at < 220 + 4 + movi_size - 4:
        name, size = data[at:at + 4], struct.unpack_from('<I', data, at + 4)[0]
        assert name == b'00dc'
        pictures.append(data[at + 8:at + 8 + size])
        at += 8 + size + (size & 1)
    index = []
    if data[at:at + 4] == b'idx1':
        size = struct.unpack_from('<I', data, at + 4)[0]
        index = [struct.unpack_from('<4sIII', data, at + 8 + 16 * i) for i in range(size // 16)]
    return {'riff': riff, 'length': len(data), 'frames': avih[4], 'width': avih[8], 'height': avih[9],
            'usec': avih[0], 'pictures': pictures, 'index': index}


def test_an_avi_file_holds_every_picture_as_it_came_and_players_read_it():
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, 'a.avi')
    writer = cameras.AviWriter(path)
    sent = [jpeg(i) for i in range(25)]
    for i, data in enumerate(sent):
        writer.add(data, 10.0 + i / 25.0)          # 25 pictures a second
    writer.close()
    found = chunks(path)
    assert found['pictures'] == sent                # nothing decoded, nothing encoded again
    assert found['frames'] == 25 and (found['width'], found['height']) == (64, 48)
    assert found['riff'] == found['length'] - 8
    assert abs(found['usec'] - 40000) <= 1          # the mean rate: 25 a second
    assert [entry[0] for entry in found['index']] == [b'00dc'] * 25
    assert all(found['pictures'][i] == sent[i] for i in range(25))
    first = found['index'][0]
    assert first[1] == 0x10 and first[2] == 4 and first[3] == len(sent[0])     # offset from 'movi'
    capture = cv2.VideoCapture(path)
    try:
        assert capture.isOpened()
        assert int(capture.get(cv2.CAP_PROP_FRAME_COUNT)) == 25
        assert int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)) == 64
        ok, picture = capture.read()
        assert ok and picture.shape == (48, 64, 3)
    finally:
        capture.release()


def test_a_file_whose_writing_was_cut_short_still_says_how_many_pictures_it_holds():
    folder = tempfile.mkdtemp()
    path = os.path.join(folder, 'cut.avi')
    writer = cameras.AviWriter(path)
    for i in range(7):
        writer.add(jpeg(i), i / 30.0)
    writer.sync()                                   # what a recording does every CHECK_S
    writer.file.close()                             # no index: the process was killed
    found = chunks(path)
    assert found['frames'] == 7 and len(found['pictures']) == 7 and not found['index']


def recording(folder, stream='drive_video', **more):
    more.setdefault('free', lambda path: 100e9)
    return cameras.Recording(folder, stream, 90, 2e9, **more)


def wait_for(condition, seconds=5.0):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.01)
    return condition()


def test_a_recording_writes_every_picture_handed_to_it():
    folder = tempfile.mkdtemp()
    taken = recording(folder)
    for i in range(30):
        taken.put(compressed(i), 1000, i / 30.0)
    taken.stop()
    summary = taken.summary()
    assert summary['frames'] == 30 and summary['dropped'] == 0 and summary['reason'] == ''
    assert len(summary['files']) == 1 and cameras.NAME.match(summary['files'][0])
    assert len(chunks(os.path.join(folder, summary['files'][0]))['pictures']) == 30


def test_a_long_recording_goes_on_in_a_next_file():
    folder = tempfile.mkdtemp()
    taken = recording(folder, segment_bytes=4000)
    for i in range(40):
        taken.put(compressed(i), 1000, i / 30.0)
    taken.stop()
    files = taken.summary()['files']
    assert len(files) > 2 and files[1].endswith('_2.avi') and all(cameras.NAME.match(name) for name in files)
    counted = sum(len(chunks(os.path.join(folder, name))['pictures']) for name in files)
    assert counted == 40
    assert all(os.path.getsize(os.path.join(folder, name)) <= 4000 + 16 * 40 + 8 for name in files)


def test_a_slow_disk_drops_the_oldest_pictures_and_never_holds_up_the_callbacks():
    folder = tempfile.mkdtemp()
    released = threading.Event()

    class Slow(cameras.Recording):
        def write(self, message, at):
            released.wait(5.0)
            super().write(message, at)
    taken = Slow(folder, 'cam3', 90, 2e9, free=lambda path: 100e9, queue_bytes=5000)
    started = time.monotonic()
    for i in range(20):
        taken.put(compressed(i), 1000, i / 30.0)
    assert time.monotonic() - started < 0.5         # put() never waits for the disk
    released.set()
    taken.stop()
    summary = taken.summary()
    assert summary['dropped'] >= 10 and summary['frames'] + summary['dropped'] == 20


def test_a_recording_stops_by_itself_when_the_disk_is_nearly_full():
    folder = tempfile.mkdtemp()
    free = {'bytes': 100e9}
    taken = recording(folder, free=lambda path: free['bytes'])
    taken.put(compressed(1), 1000, 0.0)
    assert wait_for(lambda: taken.frames == 1)
    free['bytes'] = 1e9
    assert wait_for(lambda: not taken.active, cameras.CHECK_S + 3.0)
    assert 'less than 2.0 GB' in taken.summary()['reason']
    assert len(chunks(os.path.join(folder, taken.files[0]))['pictures']) == 1     # the file is closed properly


def test_the_d455_raw_pictures_are_made_into_jpeg_once():
    folder = tempfile.mkdtemp()
    taken = recording(folder, stream='d455_video')
    for i in range(5):
        taken.put(raw(i * 40), 64 * 48 * 3, i / 15.0)
    taken.stop()
    found = chunks(os.path.join(folder, taken.files[0]))
    assert len(found['pictures']) == 5 and all(p[:2] == b'\xff\xd8' for p in found['pictures'])
    assert (found['width'], found['height']) == (64, 48)


def test_a_photo_is_the_newest_picture_and_only_a_fresh_one():
    folder = tempfile.mkdtemp()
    kept = cameras.Cameras(folder, free=lambda path: 100e9)
    message = compressed(7, width=80, height=60)
    with pytest.raises(LookupError, match='in the last second'):
        kept.photo('drive_video', message, 3.0)
    with pytest.raises(LookupError):
        kept.photo('drive_video', None, None)
    name, size, width, height = kept.photo('drive_video', message, 0.1)
    assert cameras.NAME.match(name) and name.startswith('photo_drive_')
    assert (size, width, height) == (len(message.data), 80, 60)
    with open(os.path.join(folder, name), 'rb') as source:
        assert source.read() == message.data       # as the camera made it
    name, _, width, _ = kept.photo('d455_video', raw(3), 0.1)
    assert name.startswith('photo_d455_') and width == 64
    assert not [entry for entry in os.listdir(folder) if entry.endswith('.part')]


def test_a_browser_gets_the_recordings_and_photos_and_nothing_else():
    folder = tempfile.mkdtemp()
    kept = cameras.Cameras(folder, free=lambda path: 100e9)
    photo = kept.photo('cam3', compressed(1), 0.0)[0]
    with open(os.path.join(folder, 'notes.txt'), 'w') as out:
        out.write('not a recording')
    source, size, kind = kept.open_file(photo)
    source.close()
    assert kind == 'image/jpeg' and size == os.path.getsize(os.path.join(folder, photo))
    for name in ('notes.txt', '../' + photo, '/etc/passwd', 'photo_cam9_20261209_101530_123Z.jpg', '', None,
                 'drive_20261209_101530_123Z.avi'):        # the last one has the right form but does not exist
        with pytest.raises(LookupError):
            kept.open_file(name)


def test_a_file_being_recorded_is_not_given_out_and_the_page_learns_about_everything():
    folder = tempfile.mkdtemp()
    kept = cameras.Cameras(folder, free=lambda path: 100e9)
    first = kept.start('drive_video')
    with pytest.raises(LookupError, match='already'):
        kept.start('drive_video')
    assert kept.recording() == ['drive_video']
    for i in range(10):
        kept.on_frame('drive_image', compressed(i), i / 30.0)
        kept.on_frame('cam3_image', compressed(i), i / 30.0)            # not recorded: ignored
    assert wait_for(lambda: kept.recordings['drive_video'].frames == 10)
    with pytest.raises(LookupError, match='still being recorded'):
        kept.open_file(first)
    document = kept.document({'drive_video': {'name': 'Integrated Camera'}})
    tile = document['tiles'][0]
    assert [t['stream'] for t in document['tiles']] == list(cameras.STREAMS)
    assert tile['recording']['frames'] == 10 and tile['source'] == {'name': 'Integrated Camera'}
    assert document['files'][0]['name'] == first and document['files'][0]['busy']
    summary = kept.stop('drive_video')
    assert summary['frames'] == 10 and summary['files'] == [first]
    with pytest.raises(LookupError, match='not being recorded'):
        kept.stop('drive_video')
    source, _, kind = kept.open_file(first)
    source.close()
    assert kind == 'video/x-msvideo'
    document = kept.document({})
    assert document['tiles'][0]['recording'] is None and document['tiles'][0]['last']['frames'] == 10
    assert document['count'] == 1 and not document['files'][0]['busy']


def test_nothing_is_recorded_when_the_disk_is_nearly_full_and_a_stop_without_pictures_says_so():
    folder = tempfile.mkdtemp()
    with pytest.raises(LookupError, match='less than cameras.min_free_gb'):
        cameras.Cameras(folder, free=lambda path: 1e9).start('cam4')
    kept = cameras.Cameras(folder, free=lambda path: 100e9)
    kept.start('cam5')
    summary = kept.stop('cam5')
    assert summary['frames'] == 0 and 'no file was written' in summary['reason']
    assert not os.listdir(folder)


def test_the_dashboard_stopping_closes_every_recording():
    folder = tempfile.mkdtemp()
    kept = cameras.Cameras(folder, free=lambda path: 100e9)
    kept.start('cam6')
    kept.on_frame('cam6_image', compressed(1), 0.0)
    assert wait_for(lambda: kept.recordings['cam6'].frames == 1)
    kept.close()
    assert kept.finished['cam6']['reason'] == 'the dashboard stopped'
    assert chunks(os.path.join(folder, kept.finished['cam6']['files'][0]))['index']


def test_camera_requests_are_checked_before_anything_is_done():
    assert command_gate.checked('camera', {'action': 'photo', 'stream': 'cam3'}, {}, {}) == \
        {'action': 'photo', 'stream': 'cam3'}
    assert command_gate.checked('camera', {'action': 'record', 'stream': 'd455_video', 'on': False}, {}, {}) == \
        {'action': 'record', 'stream': 'd455_video', 'on': False}
    for bad in ({'action': 'delete', 'stream': 'cam3'}, {'action': 'photo', 'stream': 'rgb'},
                {'action': 'record', 'stream': 'cam3'}, {'action': 'record', 'stream': 'cam3', 'on': 1}):
        with pytest.raises(protocol.BadRequest):
            command_gate.checked('camera', bad, {}, {})
    assert command_gate.Gate('AUTONOMOUS').refusal('camera')
    assert not command_gate.Gate('TELEOP').refusal('camera')
