"""The frame format, and latest-only delivery inside a budget. Synthetic values, for these tests only."""
import json

import pytest

from rover_dashboard import protocol, streams


def test_a_frame_survives_packing():
    frame = protocol.pack('map_cloud', 7, 12.5, {'n': 1, 'scale_m': 0.02}, b'\x01\x00\x02\x00\x03\x00')
    assert frame[0] == protocol.VERSION and frame[1] == protocol.NUMBER['map_cloud']
    back = protocol.unpack(frame)
    assert back == {'stream': 'map_cloud', 'kind': protocol.KIND_POINTS, 'sequence': 7, 'stamp': 12.5,
                    'description': {'n': 1, 'scale_m': 0.02}, 'payload': b'\x01\x00\x02\x00\x03\x00'}


def test_a_json_frame_carries_its_document_and_refuses_nan():
    back = protocol.unpack(protocol.pack_json('status', 1, 0.0, {'mode': 'RECON', 'x': None}))
    assert back['kind'] == protocol.KIND_JSON and back['payload'] == {'mode': 'RECON', 'x': None}
    with pytest.raises(ValueError):
        protocol.pack_json('status', 1, 0.0, {'x': float('nan')})
    assert protocol.clean(float('nan')) is None and protocol.clean(float('inf')) is None
    assert protocol.clean(1.23456, 2) == 1.23


def test_stream_numbers_are_unique_and_every_switchable_stream_exists():
    numbers = [entry[0] for entry in protocol.STREAMS.values()]
    assert len(set(numbers)) == len(numbers)
    assert set(protocol.SWITCHABLE) <= set(protocol.STREAMS)


@pytest.mark.parametrize('text, problem', [
    ('not json', 'not JSON'), ('[1, 2]', 'no request type'), ('{"t": 5}', 'no request type'),
    ('{"t": "reboot"}', 'unknown request type'), ('{"t": "ping", "pad": "%s"}' % ('x' * 5000), 'longer than'),
])
def test_requests_that_cannot_be_read_are_refused(text, problem):
    with pytest.raises(protocol.BadRequest, match=problem):
        protocol.parse_request(text)


def test_a_request_is_read():
    assert protocol.parse_request(json.dumps({'t': 'ping', 'id': 3})) == ('ping', {'t': 'ping', 'id': 3})


def test_a_source_keeps_only_the_newest_item():
    source = streams.Source()
    for number in range(5):
        source.put('item %d' % number, float(number), 100.0 + number)
    assert source.latest == (5, 'item 4', 4.0, 104.0)


def test_the_budget_lets_through_what_it_holds_and_fills_up_again():
    budget = streams.Budget(80000.0, burst_s=0.5)       # 10 000 bytes a second, 5 000 in the bucket
    assert budget.take(4000, 0.0)
    assert not budget.take(2000, 0.0)
    assert budget.take(2000, 0.1)                       # 1 000 left + 1 000 filled in
    assert not budget.take(5000, 0.2)
    assert budget.take(5000, 10.0)                      # never more than the bucket holds
    assert not budget.take(1, 10.0)


def test_a_frame_larger_than_the_bucket_goes_when_the_bucket_is_full_and_is_paid_off():
    budget = streams.Budget(80000.0, burst_s=0.5)
    assert budget.take(12000, 0.0)                      # debt of 7 000
    assert not budget.take(100, 0.5)                    # 5 000 filled in: still 2 000 short
    assert budget.take(100, 0.8)


def test_the_meter_measures_bits_and_frames_per_second():
    meter = streams.Meter(window_s=2.0)
    for step in range(20):
        meter.add(1000, step * 0.1)
    bits, frames = meter.rates(1.95)
    assert bits == 8.0 * 20000 / 2.0 and frames == 10.0
    assert meter.rates(10.0) == (0.0, 0.0)


def test_an_outlet_waits_for_its_rate_and_for_something_new():
    outlet = streams.Outlet(True)
    assert outlet.due(1, 5.0, 0.0)
    outlet.sent(1, 100, 0.0)
    assert not outlet.due(1, 5.0, 1.0)                  # nothing new
    assert not outlet.due(2, 5.0, 0.1)                  # too soon
    assert outlet.due(2, 5.0, 0.2)
    assert not streams.Outlet(False).due(1, 5.0, 0.0)   # switched off


def sends(rate_hz, newest, seconds=30.0, tick_s=0.02):
    """How many frames an outlet sends when the sender looks every tick and newest(now) is the newest item."""
    outlet, count = streams.Outlet(True), 0
    for step in range(int(seconds / tick_s)):
        now = step * tick_s
        if outlet.due(newest(now), rate_hz, now):
            outlet.sent(newest(now), 100, now, rate_hz)
            count += 1
    return count


def test_a_camera_as_fast_as_the_stream_gets_its_frames_through_but_never_more():
    assert sends(15.0, lambda now: int(now * 15.0) + 1) >= 0.97 * 30 * 15     # a 15 Hz camera, 15 a second
    assert sends(5.0, lambda now: int(now * 15.0) + 1) >= 0.97 * 30 * 5       # a 15 Hz camera, 5 a second
    assert sends(15.0, lambda now: int(now * 50.0) + 1) <= 30 * 15 + 2        # faster than the cap: held to it
    assert sends(5.0, lambda now: int(now * 50.0) + 1) <= 30 * 5 + 2
    late = streams.Outlet(True)
    late.sent(1, 100, 0.0, 5.0)
    late.sent(2, 100, 0.35, 5.0)                        # 150 ms late: the next turn is at 0.4 at the earliest
    assert not late.due(3, 5.0, 0.42) and late.due(3, 5.0, 0.45)       # half a turn after the late one


def test_items_between_two_sent_ones_are_never_sent():
    outlet = streams.Outlet(True)
    outlet.sent(1, 100, 0.0)
    outlet.sent(8, 100, 1.0)
    assert outlet.skipped == 6 and outlet.frames == 2


def test_the_overview_comes_first_then_the_most_overdue_stream():
    names = ('status', 'terrain_grid', 'rgb', 'depth', 'detections', 'mapping')
    outlets = {name: streams.Outlet(True) for name in names}
    rates = {name: 5.0 for name in outlets}
    for name, sent_at in (('status', 9.9), ('rgb', 5.0), ('depth', 3.0), ('detections', 4.0), ('terrain_grid', 8.5),
                          ('mapping', 9.0)):
        outlets[name].sent(1, 1, sent_at)
    # at 10 s: depth waited 35 turns / 4, detections 30 / 4, rgb 25 / 4, mapping 5 / 1, terrain_grid 7.5 / 2
    order = streams.order(list(outlets), outlets, protocol.GROUP, rates, 10.0)
    assert order == ['status', 'depth', 'detections', 'rgb', 'mapping', 'terrain_grid']
    # a small stream that has waited one turn goes before a picture that has waited three of its own
    outlets['rgb'].sent(2, 1, 9.4)
    outlets['mapping'].sent(2, 1, 9.8)
    assert streams.order(['rgb', 'mapping'], outlets, protocol.GROUP, rates, 10.0) == ['mapping', 'rgb']
    assert streams.order(['rgb', 'mapping'], outlets, protocol.GROUP, rates, 10.3) == ['mapping', 'rgb']
    outlets['mapping'].sent(3, 1, 10.2)
    assert streams.order(['rgb', 'mapping'], outlets, protocol.GROUP, rates, 10.3) == ['rgb', 'mapping']
    # what has sent nothing yet is the most overdue
    outlets['costmap'] = streams.Outlet(True)
    assert streams.order(['rgb', 'costmap'], outlets, protocol.GROUP, dict(rates, costmap=2.0), 10.3)[0] == 'costmap'


def serve(outlets, sizes, rates, budget, seconds, made_hz=15.0):
    """The sending loop of the hub in small: every 20 ms the due streams in order; the first that waits for
    the budget keeps the rest waiting too. Returns the bytes sent."""
    sent, free = 0, streams.Link()
    for tick in range(1, int(seconds / 0.02) + 1):
        now = tick * 0.02
        sequences = {name: int(now * made_hz) + 1 for name in outlets}
        chosen = streams.choose(outlets, sequences, rates, protocol.GROUP, now)
        for place, name in enumerate(chosen):
            if streams.admit(name, sequences[name], sizes[name], outlets, protocol.GROUP, budget, free, 1e9, now):
                streams.wait_behind(chosen[place + 1:], sequences, outlets, protocol.GROUP)
                break
            outlets[name].sent(sequences[name], sizes[name], now)
            sent += sizes[name]
    return sent


def test_a_short_budget_slows_every_stream_and_stops_none():
    """What is wanted is 1.5 Mbit/s, the budget 300 kbit/s, and a picture is larger than the whole bucket."""
    sizes = {'status': 4700, 'mapping': 2200, 'obstacles': 400, 'terrain_grid': 1500, 'costmap': 2300, 'rgb': 30000,
             'depth': 35000}
    rates = {'status': 2.0, 'mapping': 5.0, 'obstacles': 5.0, 'terrain_grid': 5.0, 'costmap': 2.0, 'rgb': 5.0,
             'depth': 5.0}
    outlets = {name: streams.Outlet(True) for name in sizes}
    sent = serve(outlets, sizes, rates, streams.Budget(300e3), 60.0)
    assert sent * 8 / 60.0 <= 300e3 * 1.03
    assert sent * 8 / 60.0 >= 300e3 * 0.9                                   # and the budget is used
    share = {name: outlets[name].frames / (rates[name] * 60.0) for name in sizes}
    assert share['status'] > 0.97                                           # the overview is not slowed
    assert all(part > 0.05 for part in share.values()), share              # nothing stops
    assert share['mapping'] > share['terrain_grid'] > share['rgb']         # small data, then maps, then pictures
    assert abs(share['rgb'] - share['depth']) < 0.03 and abs(share['mapping'] - share['obstacles']) < 0.05
    assert outlets['rgb'].dropped_budget > 0 and outlets['mapping'].dropped_budget > 0


def test_a_budget_that_is_enough_holds_nothing_back():
    sizes = {'status': 4700, 'mapping': 2200, 'terrain_grid': 1500, 'rgb': 30000}
    rates = {'status': 2.0, 'mapping': 5.0, 'terrain_grid': 5.0, 'rgb': 5.0}
    outlets = {name: streams.Outlet(True) for name in sizes}
    serve(outlets, sizes, rates, streams.Budget(2e6), 20.0, made_hz=50.0)
    assert all(outlets[name].frames >= rates[name] * 20.0 * 0.95 for name in sizes)
    assert sum(outlet.dropped_budget for outlet in outlets.values()) == 0


def test_choose_lists_only_what_is_due():
    outlets = {'terrain_grid': streams.Outlet(True), 'rgb': streams.Outlet(False), 'costmap': streams.Outlet(True)}
    outlets['costmap'].sent(4, 10, 0.9)
    chosen = streams.choose(outlets, {'terrain_grid': 3, 'rgb': 9, 'costmap': 5},
                            {'terrain_grid': 5.0, 'rgb': 5.0, 'costmap': 2.0}, protocol.GROUP, 1.0)
    assert chosen == ['terrain_grid']


def link(sent=0, arrived=0):
    made = streams.Link()
    made.on_sent(sent, 0.0)
    made.on_report(arrived)
    return made


def test_a_frame_is_held_back_when_the_budget_is_spent_and_counted_once():
    outlets = {'rgb': streams.Outlet(True)}
    budget = streams.Budget(80000.0)
    assert streams.admit('rgb', 1, 4000, outlets, protocol.GROUP, budget, link(), 1e9, 0.0) == ''
    for _ in range(3):                                  # the same item, tried again and again
        assert streams.admit('rgb', 2, 4000, outlets, protocol.GROUP, budget, link(), 1e9, 0.0) == 'budget'
    assert outlets['rgb'].dropped_budget == 1
    assert streams.admit('rgb', 3, 4000, outlets, protocol.GROUP, budget, link(), 1e9, 0.0) == 'budget'
    assert outlets['rgb'].dropped_budget == 2


def test_asking_without_charging_spends_nothing():
    outlets = {'rgb': streams.Outlet(True)}
    budget = streams.Budget(80000.0)
    for _ in range(5):
        assert streams.admit('rgb', 1, 4000, outlets, protocol.GROUP, budget, link(), 1e9, 0.0, charge=False) == ''
    assert budget.free(0.0) == 5000.0


def test_the_overview_goes_out_even_when_the_budget_is_spent():
    outlets = {'status': streams.Outlet(True), 'rgb': streams.Outlet(True)}
    budget = streams.Budget(80000.0)
    assert budget.take(5000, 0.0)
    assert streams.admit('status', 1, 600, outlets, protocol.GROUP, budget, link(), 1e9, 0.0) == ''
    assert budget.free(0.0) == -600.0                   # and it is counted


def test_a_slow_link_holds_back_everything_but_the_overview():
    outlets = {'status': streams.Outlet(True), 'rgb': streams.Outlet(True), 'terrain_grid': streams.Outlet(True)}
    budget = streams.Budget(8e6)
    slow = streams.Link()
    slow.on_sent(30000, 10.0)                           # a picture is sent
    slow.on_sent(30000, 10.2)                           # and another
    assert slow.waiting_s(10.9) == pytest.approx(0.9)   # nothing reported yet: the first has waited 0.9 s
    assert streams.admit('rgb', 1, 100, outlets, protocol.GROUP, budget, slow, 1.5, 11.0) == ''
    # 2 s after the first was sent it is still not reported as arrived
    assert streams.admit('rgb', 1, 100, outlets, protocol.GROUP, budget, slow, 1.5, 12.0) == 'link'
    assert streams.admit('terrain_grid', 1, 100, outlets, protocol.GROUP, budget, slow, 1.5, 12.0) == 'link'
    assert streams.admit('status', 1, 100, outlets, protocol.GROUP, budget, slow, 1.5, 12.0) == ''
    assert outlets['rgb'].dropped_link == 1
    slow.on_report(30000)                               # the first has arrived: the second has waited 1.9 s
    assert slow.waiting_s(12.1) == pytest.approx(1.9) and slow.backlog() == 30000
    assert streams.admit('rgb', 2, 100, outlets, protocol.GROUP, budget, slow, 1.5, 12.1) == 'link'
    slow.on_report(60000)                               # all has arrived
    assert slow.waiting_s(12.2) == 0.0
    assert streams.admit('rgb', 2, 100, outlets, protocol.GROUP, budget, slow, 1.5, 12.2) == ''


def test_the_wait_of_a_link_is_never_understated_when_many_frames_are_on_their_way():
    made = streams.Link()
    for number in range(3 * streams.Link.MARKS):
        made.on_sent(100, 5.0 + number * 0.001)
    assert len(made.marks) <= streams.Link.MARKS
    assert made.waiting_s(20.0) == pytest.approx(15.0)  # the first frame is still the oldest
    made.on_report(made.sent - 100)
    assert made.waiting_s(20.0) == pytest.approx(15.0 - (3 * streams.Link.MARKS - 1) * 0.001)
    made.on_report(made.sent)
    assert made.waiting_s(20.0) == 0.0 and made.backlog() == 0


def test_a_link_report_cannot_claim_more_than_was_sent_or_go_backwards():
    made = link(sent=1000, arrived=5000)
    assert made.backlog() == 0
    made.on_report(200)
    made.on_report('many')
    made.on_report(True)
    assert made.backlog() == 0


def test_three_picture_streams_share_a_budget_that_fits_one():
    """Pictures of 25 kB at 5 a second each need 3 Mbit/s; the budget is 1 Mbit/s. Nothing queues: the
    budget is kept, and each stream gets its share."""
    names = ('detections', 'rgb', 'depth')
    outlets = {name: streams.Outlet(True) for name in names}
    budget, sent_bytes, free = streams.Budget(1e6), 0, streams.Link()
    for tick in range(1, 1001):                         # 20 s in steps of 20 ms
        now = tick * 0.02
        sequences = {name: int(now * 15) + 1 for name in names}        # the camera makes 15 pictures a second
        for name in streams.choose(outlets, sequences, {name: 5.0 for name in names}, protocol.GROUP, now):
            if streams.admit(name, sequences[name], 25000, outlets, protocol.GROUP, budget, free, 1e9, now) == '':
                outlets[name].sent(sequences[name], 25000, now)
                sent_bytes += 25000
    assert sent_bytes * 8 / 20.0 <= 1.05e6
    assert sent_bytes * 8 / 20.0 >= 0.9e6
    frames = [outlets[name].frames for name in names]
    assert max(frames) - min(frames) <= 2
    assert all(outlets[name].dropped_budget > 0 for name in names)
