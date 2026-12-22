"""What travels between rover, base station and browser (protocol.py): frames, the link's framing, requests."""
import errno
import socket
import struct

import pytest

from rover_dashboard import protocol


def test_a_frame_comes_apart_as_it_was_put_together():
    frame = protocol.pack('depth', 7, 12.5, {'w': 4, 'h': 2}, b'\xff\xd8picture')
    assert protocol.stream_of(frame) == 'depth'
    taken = protocol.unpack(frame)
    assert taken == {'stream': 'depth', 'kind': protocol.KIND_JPEG, 'sequence': 7, 'stamp': 12.5,
                     'description': {'w': 4, 'h': 2}, 'payload': b'\xff\xd8picture'}
    document = protocol.unpack(protocol.pack_json('status', 2 ** 32 + 5, 0.0, {'mode': 'TELEOP', 'x': None}))
    assert document['payload'] == {'mode': 'TELEOP', 'x': None} and document['sequence'] == 5   # wraps at 32 bits
    with pytest.raises(ValueError):
        protocol.pack_json('status', 1, 0.0, {'x': float('nan')})       # JSON has no NaN: clean() first
    with pytest.raises(ValueError, match='version'):
        protocol.unpack(b'\x09' + frame[1:])


def test_stream_numbers_are_unique_and_the_retired_ones_stay_unused():
    numbers = [entry[0] for entry in protocol.STREAMS.values()]
    assert len(set(numbers)) == len(numbers) and not {7, 10} & set(numbers)
    assert all(name in protocol.STREAMS for name in protocol.SWITCHABLE + protocol.VIDEO)
    assert all(protocol.STREAMS[name][1] == protocol.KIND_JPEG for name in protocol.VIDEO)


def test_the_link_cuts_the_bytes_that_arrive_back_into_frames():
    frames = [protocol.pack_json('status', n, float(n), {'n': n, 'pad': 'x' * (n * 300)}) for n in range(1, 6)]
    sent = b''.join(protocol.LENGTH.pack(len(frame)) + frame for frame in frames)
    reader, got = protocol.FrameReader(), []
    for start in range(0, len(sent), 7):                    # however the bytes are cut on their way
        got += reader.feed(sent[start:start + 7])
    assert got == frames and reader.pending == b''
    whole = protocol.FrameReader().feed(sent)               # or all at once
    assert whole == frames


def test_a_link_that_is_not_the_rover_is_noticed():
    with pytest.raises(ValueError, match='not the rover link'):
        protocol.FrameReader().feed(b'HTTP/1.1 400 Bad Request\r\n\r\n')
    with pytest.raises(ValueError):
        protocol.FrameReader().feed(struct.pack('>I', 3) + b'abc')      # shorter than any frame


def test_send_frame_writes_the_length_first():
    a, b = socket.socketpair()
    try:
        frame = protocol.pack('poses', 1, 2.0, None, b'{}')
        protocol.send_frame(a, frame)
        data = b.recv(4096)
        assert data[:4] == struct.pack('>I', len(frame)) and data[4:] == frame
    finally:
        a.close()
        b.close()


def test_requests_are_read_or_refused_with_the_reason():
    assert protocol.parse_request('{"t":"ping","id":3}') == ('ping', {'t': 'ping', 'id': 3})
    for text, reason in (('{"t":"reboot"}', 'unknown request type'), ('[1]', 'no request type'),
                         ('not json', 'not JSON'), ('{"t":"ping","pad":"%s"}' % ('x' * 5000), 'longer than')):
        with pytest.raises(protocol.BadRequest, match=reason):
            protocol.parse_request(text)
    with pytest.raises(protocol.BadRequest):
        protocol.parse_request('{"t":"want"}')              # only the base station says this, not a browser
    assert protocol.parse_request('{"t":"want"}', protocol.REQUESTS + protocol.LINK_REQUESTS)[0] == 'want'
    assert protocol.request_line({'t': 'ping', 'id': 1}) == b'{"t":"ping","id":1}\n'
    # what was refused can still be answered with its id, to the browser that asked
    assert protocol.readable_part('{"t":"reboot","id":8,"from":"b"}') == {'t': 'reboot', 'id': 8, 'from': 'b'}
    assert protocol.readable_part('not json') == {} and protocol.readable_part('[1, 2]') == {}


def test_a_failed_connection_is_said_in_words_that_tell_what_to_look_at():
    refused = protocol.why_not_connected(ConnectionRefusedError(), '10.0.0.5', 5500)
    assert 'nothing listens on port 5500' in refused and 'rover.launch.py' in refused
    for exc in (socket.timeout(), OSError(errno.EHOSTUNREACH, 'No route to host'), TimeoutError()):
        silent = protocol.why_not_connected(exc, '10.0.0.5', 5500)
        assert 'no answer from 10.0.0.5' in silent and 'ping 10.0.0.5' in silent
    assert 'not known' in protocol.why_not_connected(socket.gaierror(-2, 'Name or service not known'), 'rovr', 5500)


def test_numbers_are_made_fit_for_json():
    assert protocol.clean(1.23456, 2) == 1.23
    assert protocol.clean(float('nan')) is None and protocol.clean(float('inf')) is None
