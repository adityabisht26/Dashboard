"""The video (gst.py): the pipelines as text, the JPEG pictures cut out of a program's output, which camera
goes to which tile, and one run of the real thing on this computer: a test picture encoded to H.264, sent
over UDP to a port of this computer, decoded there (skipped where GStreamer or an encoder is missing)."""
import socket
import time

import cv2
import numpy as np
import pytest

from rover_dashboard import gst

LIVE = bool(gst.GST_LAUNCH) and gst.has('x264enc') and gst.has('avdec_h264') and gst.has('multipartmux')


def jpeg(number=0, width=64, height=48):
    image = np.full((height, width, 3), number % 256, np.uint8)
    return cv2.imencode('.jpg', image)[1].tobytes()


def multipart(picture):
    return b'--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n' % len(picture) + picture + b'\r\n'


def test_the_size_sent_keeps_the_shape_and_is_never_larger_than_the_camera():
    assert gst.size_sent(1920, 1080, 720) == (1280, 720)
    assert gst.size_sent(1280, 720, 480) == (854, 480)          # even numbers, as the encoders want
    assert gst.size_sent(640, 480, 1080) == (640, 480)          # nothing is enlarged
    assert gst.size_sent(1280, 800, 475) == (758, 474)


def test_a_camera_pipeline_sends_h264_to_the_base_station_and_gives_python_the_cameras_own_pictures():
    words = gst.camera_pipeline('/dev/video2', 1280, 720, 30, 'x264', 480, 15, 800, 1.0, '192.168.50.1', 5600)
    text = ' '.join(words)
    assert text.startswith('v4l2src device=/dev/video2 do-timestamp=true ! image/jpeg,width=1280,height=720,'
                           'framerate=30/1 ! tee name=t')
    assert 'image/jpeg,framerate=15/1 ! jpegdec' in text                # 15 of the camera's 30 a second are sent
    assert 'width=854,height=480 ! x264enc tune=zerolatency' in text and 'bitrate=800 key-int-max=15' in text
    assert 'rtph264pay config-interval=1 pt=96 mtu=1200 ! udpsink host=192.168.50.1 port=5600' in text
    assert text.endswith('multipartmux boundary=frame ! fdsink fd=1 sync=false')
    assert '!' in words and all(' ' not in word for word in words)      # each word is one argument
    raw = ' '.join(gst.camera_pipeline('raw:/dev/video4', 640, 480, 30, 'x264', 480, 30, 500, 1.0, 'h', 1))
    assert 'v4l2src device=/dev/video4 do-timestamp=true ! video/x-raw,width=640' in raw and 'jpegenc' in raw
    assert ' '.join(gst.camera_pipeline('test', 640, 480, 30, 'x264', 480, 30, 500, 1.0, 'h', 1)) \
        .startswith('videotestsrc is-live=true')


def test_the_jetson_pipelines_use_its_hardware_and_the_bitrate_in_bits():
    hardware = ' '.join(gst.camera_pipeline('/dev/video0', 1920, 1080, 30, 'jetson', 720, 30, 1500, 1.0, 'h', 1))
    assert 'nvv4l2decoder mjpeg=1 ! nvvidconv ! video/x-raw(memory:NVMM),format=NV12,width=1280,height=720' in hardware
    assert 'nvv4l2h264enc bitrate=1500000' in hardware and 'iframeinterval=30 idrinterval=30' in hardware
    cpu = ' '.join(gst.camera_pipeline('/dev/video0', 1920, 1080, 30, 'jetson-cpu-decode', 720, 30, 1500, 1.0, 'h', 1))
    assert 'jpegdec ! videoconvert' in cpu and 'nvv4l2h264enc' in cpu and 'nvv4l2decoder' not in cpu
    command = gst.command_line(gst.camera_pipeline('/dev/video0', 1920, 1080, 30, 'jetson', 720, 30, 1500, 1.0, 'h', 1))
    assert "'video/x-raw(memory:NVMM),format=NV12,width=1280,height=720'" in command    # safe to paste into a shell
    assert ' ! ' in command and "'!'" not in command
    with pytest.raises(ValueError, match='one of auto'):
        gst.encoders_here('h265')
    assert gst.encoders_here('jetson') == ['jetson']                    # a named encoder is taken at its word


def test_pictures_of_a_ros_topic_go_in_through_the_standard_input_and_the_receiver_gives_pictures_out():
    stdin = ' '.join(gst.stdin_pipeline(1280, 720, 15, 'x264', 480, 800, 1.0, '10.0.0.1', 5601))
    assert stdin.startswith('fdsrc fd=0 do-timestamp=true ! jpegparse ! jpegdec') and 'port=5601' in stdin
    assert 'fdsink' not in stdin                                        # those pictures are in Python already
    receiver = ' '.join(gst.receiver_pipeline(5600, quality=70))
    assert receiver.startswith('udpsrc port=5600 caps=application/x-rtp,media=video,clock-rate=90000,'
                               'encoding-name=H264,payload=96 ! rtpjitterbuffer')
    assert 'rtph264depay ! avdec_h264' in receiver and 'jpegenc quality=70 ! multipartmux' in receiver


def test_jpeg_pictures_are_cut_out_of_a_programs_output_however_it_arrives():
    pictures = [jpeg(n, 64 + 16 * n) for n in range(5)]
    output = b''.join(multipart(picture) for picture in pictures)
    got, rest = gst.split_jpegs(output)
    assert got == pictures and rest.strip() == b''
    got, pending = [], b''
    for start in range(0, len(output), 97):                             # in pieces of any size
        found, pending = gst.split_jpegs(pending + output[start:start + 97])
        got += found
    assert got == pictures
    got, rest = gst.split_jpegs(output[:len(multipart(pictures[0])) + 30])
    assert got == pictures[:1] and rest.startswith(b'--frame')          # the next one is not whole yet
    assert gst.split_jpegs(b'') == ([], b'')


def test_the_size_of_a_jpeg_is_read_from_its_header():
    assert gst.jpeg_size(jpeg(1, 320, 240)) == (320, 240)
    assert gst.jpeg_size(b'not a jpeg') is None and gst.jpeg_size(b'') is None


def test_each_tile_gets_a_camera_of_its_own_and_a_realsense_is_left_to_its_driver():
    found = [('/dev/video0', 'Intel(R) RealSense(TM) Depth Camera 455'), ('/dev/video6', 'Brio 100'),
             ('/dev/video8', 'USB Camera'), ('/dev/video10', 'HD Webcam')]
    given = gst.assign_cameras({'drive_video': 'auto', 'd455_video': 'topic:/camera/color/image_raw',
                                'cam3': '/dev/video8', 'cam4': 'auto', 'cam5': 'auto', 'cam6': ''}, found)
    assert given['drive_video'] == ('/dev/video6', 'Brio 100')          # the first that is not a RealSense
    assert given['cam3'] == ('/dev/video8', 'USB Camera')               # named: that one, with its name
    assert given['cam4'] == ('/dev/video10', 'HD Webcam')               # the next one nobody named
    assert given['cam5'] == ('', '') and given['cam6'] == ('', '')      # none left; none wanted
    assert given['d455_video'] == ('topic:/camera/color/image_raw', '')
    assert gst.assign_cameras({'drive_video': 'test'}, [])['drive_video'] == ('test', 'test picture')


@pytest.mark.skipif(not gst.GST_INSPECT, reason='gst-inspect-1.0 is not installed here')
def test_an_element_is_looked_for_by_its_name_alone(monkeypatch):
    assert gst.has('videotestsrc') and not gst.has('an_element_that_is_not_there')
    # not with --exists, which refuses NVIDIA's encoder on a Jetson for its plugin's old version number
    asked = []
    monkeypatch.setattr(gst.subprocess, 'call', lambda command, **more: asked.append(command) or 0)
    monkeypatch.setattr(gst, '_exists', {})
    assert gst.has('nvv4l2h264enc') and asked == [[gst.GST_INSPECT, 'nvv4l2h264enc']]


def test_a_rate_counts_the_last_two_seconds():
    rate = gst.Rate()
    for index in range(30):
        rate.add(1000, 10.0 + index / 30.0)
    fps, bps = rate.read(11.0)
    assert fps == 15.0 and bps == 30 * 1000 * 8 / 2.0                   # 30 pictures in a window of 2 s
    assert rate.read(20.0) == (0.0, 0.0)


@pytest.mark.skipif(not LIVE, reason='GStreamer with x264enc and avdec_h264 is not installed here')
def test_a_test_picture_goes_through_the_whole_video_chain_on_this_computer():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:    # a UDP port that is free now
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    received, made = [], []
    receiver = gst.GstProgram('receiver', gst.receiver_pipeline(port), received.append)
    sender = gst.GstProgram('sender', gst.camera_pipeline('test', 640, 360, 30, 'x264', 360, 30, 800, 1.0,
                                                          '127.0.0.1', port), made.append)
    try:
        end = time.monotonic() + 10.0
        while len(received) < 30 and time.monotonic() < end:
            time.sleep(0.05)
        assert sender.running and receiver.running, (sender.error(), receiver.error())
        assert len(made) >= 30                                          # the camera's own pictures, for Python
        assert len(received) >= 30, 'only %d pictures were decoded' % len(received)
        assert gst.jpeg_size(received[-1]) == (640, 360) and gst.jpeg_size(made[-1]) == (640, 360)
        assert sender.pictures == len(made) and receiver.last_picture is not None
    finally:
        sender.stop()
        receiver.stop()
    assert not sender.running and not receiver.running


@pytest.mark.skipif(not gst.GST_LAUNCH, reason='gst-launch-1.0 is not installed here')
def test_a_pipeline_that_cannot_run_ends_and_says_why():
    program = gst.GstProgram('broken', gst.camera_pipeline('/dev/video_that_is_not_there', 640, 480, 30, 'x264', 480,
                                                           30, 500, 1.0, '127.0.0.1', 9))
    end = time.monotonic() + 5.0
    while program.running and time.monotonic() < end:
        time.sleep(0.05)
    assert not program.running and program.pictures == 0
    assert 'video_that_is_not_there' in program.error() or 'rror' in program.error()
    program.stop()
