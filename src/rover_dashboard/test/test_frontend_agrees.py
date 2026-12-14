"""The frontend decodes frames by a description of its own (frontend/src/link/protocol.ts). Both sides are
held to the same bytes: the frames below are written to a file the frontend's tests decode, and this test
fails when the file no longer matches what the backend packs (then write it again, see below, and make the
frontend's tests pass)."""
import json
import os
import struct

from rover_dashboard import protocol

FIXTURE = os.path.join(os.path.dirname(__file__), '..', 'frontend', 'src', 'link', 'frames.fixture.json')


def frames():
    return {
        'hello': protocol.pack_json('hello', 1, 0.0, {
            'title': 'VYOMI', 'streams': {name: [entry[0], entry[1]] for name, entry in protocol.STREAMS.items()}}),
        'status': protocol.pack_json('status', 2, 1733400000.25, {'mode': 'RECON', 'value': None, 'text': 'µ ok'}),
        'cloud': protocol.pack('cloud', 1, 3.0, {'n': 1, 'scale_m': 0.01}, struct.pack('<3h', 200, -150, 32767)),
        'map_cloud': protocol.pack('map_cloud', 7, 12.5, {'n': 2, 'of': 9, 'scale_m': 0.02},
                                   struct.pack('<6h', -1, 258, -32767, 772, 0, 5)),
        'picture': protocol.pack('rgb', 4294967295, 9.0, {'w': 2, 'h': 1}, b'\xff\xd8\xff\xd9'),
    }


def written():
    return {name: frame.hex() for name, frame in frames().items()}


def test_the_fixture_of_the_frontend_is_what_the_backend_packs():
    with open(FIXTURE) as source:
        assert json.load(source) == written(), 'run: python3 test/test_frontend_agrees.py'


def test_the_two_point_frames_differ_in_where_their_payload_starts():
    """One payload starts at an even offset, one at an odd one: a decoder must not rely on alignment."""
    made = frames()
    offsets = [protocol.HEADER.size + struct.unpack_from('<H', made[name], 16)[0] for name in ('cloud', 'map_cloud')]
    assert offsets[0] % 2 != offsets[1] % 2


if __name__ == '__main__':
    with open(FIXTURE, 'w') as out:
        json.dump(written(), out, indent=1)
        out.write('\n')
    print('written', FIXTURE)
