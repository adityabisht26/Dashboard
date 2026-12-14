"""Listens to topics and prints, every second, how many messages came on each and the longest silence
between two of them (wall time). A node that stalls shows as a long silence, which an average rate hides.
Used for the kill test of the dashboard: start it, kill the dashboard, read the last line.

    python3 topic_gaps.py <seconds> <topic> [<topic> ...]

A line is marked when a silence passes 0.35 s. The last line gives the longest silence per topic.
"""
import sys
import time

import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from rosidl_runtime_py.utilities import get_message


def main():
    seconds, topics = float(sys.argv[1]), sys.argv[2:]
    rclpy.init()
    node = Node('topic_gaps')
    deadline = time.monotonic() + 10.0
    kinds = {}
    while time.monotonic() < deadline and len(kinds) < len(topics):
        rclpy.spin_once(node, timeout_sec=0.2)
        known = dict(node.get_topic_names_and_types())
        kinds = {t: known[t][0] for t in topics if t in known}
    last, count, gap = {}, {t: 0 for t in topics}, {t: 0.0 for t in topics}

    def heard(topic):
        now = time.monotonic()
        if topic in last:
            gap[topic] = max(gap[topic], now - last[topic])
        last[topic] = now
        count[topic] += 1

    for topic, kind in kinds.items():
        node.create_subscription(get_message(kind), topic, lambda m, topic=topic: heard(topic), qos_profile_sensor_data)
    print('# listening to %s' % ', '.join('%s' % t for t in kinds), flush=True)
    end, tick = time.monotonic() + seconds, time.monotonic() + 1.0
    worst = {t: 0.0 for t in topics}
    while time.monotonic() < end:
        rclpy.spin_once(node, timeout_sec=0.05)
        now = time.monotonic()
        if now >= tick:
            tick += 1.0
            for topic in topics:        # a silence still going on counts too
                if topic in last:
                    gap[topic] = max(gap[topic], now - last[topic])
                worst[topic] = max(worst[topic], gap[topic])
            long = [t for t in topics if gap[t] > 0.35]
            print('%s  %s%s' % (time.strftime('%H:%M:%S'),
                                '  '.join('%s %2d/%4.0fms' % (t.split('/')[-1][:12], count[t], gap[t] * 1e3)
                                          for t in topics),
                                '   <== SILENCE on ' + ', '.join(long) if long else ''), flush=True)
            count = {t: 0 for t in topics}
            gap = {t: 0.0 for t in topics}
    print('# longest silence: ' + '  '.join('%s %.0f ms' % (t.split('/')[-1], worst[t] * 1e3) for t in topics),
          flush=True)
    node.destroy_node()
    rclpy.shutdown()


if __name__ == '__main__':
    main()
