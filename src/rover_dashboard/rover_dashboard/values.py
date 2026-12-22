"""ROS messages as plain values: the small functions rover_node.py uses to turn what the topics carry into
what the dashboard shows (lists and dicts of rounded numbers that JSON can carry). No state, no node.
"""
import math

import numpy as np
from rclpy.qos import DurabilityPolicy, HistoryPolicy, QoSProfile, ReliabilityPolicy

from rover_dashboard import encoders, protocol

NEWEST = QoSProfile(history=HistoryPolicy.KEEP_LAST, depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
KEPT = QoSProfile(history=HistoryPolicy.KEEP_LAST, depth=1, reliability=ReliabilityPolicy.RELIABLE,
                  durability=DurabilityPolicy.TRANSIENT_LOCAL)
LOST_COVARIANCE = 9999.0        # RTAB-Map's odometry, lost, sends a pose with this variance


def seconds(stamp):
    return stamp.sec + stamp.nanosec * 1e-9


def yaw_of(q):
    return math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))


def r2(value):
    return protocol.clean(value, 2)


def obstacle_rows(message):
    """[x, y, z, size x, size y, size z, nearest range, bearing (deg), width, source, kind] per obstacle."""
    return [[r2(o.centroid.x), r2(o.centroid.y), r2(o.centroid.z), r2(o.extent.x), r2(o.extent.y),
             r2(o.extent.z), r2(o.min_range), protocol.clean(math.degrees(o.bearing), 1), r2(o.width),
             o.source, o.kind] for o in message.obstacles]


def closest(message):
    """The nearest obstacle of a list as {range, bearing, source, kind}, or None."""
    if not message.obstacles:
        return None
    nearest = min(message.obstacles, key=lambda o: o.min_range)
    return {'range': r2(nearest.min_range), 'bearing': protocol.clean(math.degrees(nearest.bearing), 1),
            'source': nearest.source, 'kind': nearest.kind}


def cloud_fields(message, names):
    """(N, len(names)) of the named 32-bit float fields of a PointCloud2. No copy of the cloud, no loop."""
    offsets = {f.name: f.offset for f in message.fields if f.datatype == 7 and f.name in names}
    count = message.width * message.height
    if len(offsets) != len(names) or not count or message.is_bigendian:
        return np.zeros((0, len(names)), dtype=np.float32)
    kind = np.dtype({'names': list(names), 'formats': ['<f4'] * len(names),
                     'offsets': [offsets[name] for name in names], 'itemsize': message.point_step})
    points = np.frombuffer(message.data, dtype=kind, count=count)
    return np.stack([points[name] for name in names], axis=1)


def odometry_row(message):
    """An Odometry as plain values: where (m, yaw in degrees), how fast (m/s ahead, deg/s turning), and
    whether it is lost (RTAB-Map then sends a pose of zeros with the variance LOST_COVARIANCE)."""
    p, q = message.pose.pose.position, message.pose.pose.orientation
    return {'frame': message.header.frame_id, 'child': message.child_frame_id,
            'x': protocol.clean(p.x, 3), 'y': protocol.clean(p.y, 3), 'z': protocol.clean(p.z, 3),
            'yaw': protocol.clean(math.degrees(yaw_of(q)), 1),
            'speed': r2(message.twist.twist.linear.x),
            'turn': protocol.clean(math.degrees(message.twist.twist.angular.z), 1),
            'lost': bool(message.pose.covariance[0] >= LOST_COVARIANCE)}


def path_row(message, limit):
    """A Path as {frame, n, length_m, points_cm}: at most `limit` of its points, evenly along it, as
    [x, y, x, y, ...] in centimetres."""
    xy = np.array([(s.pose.position.x, s.pose.position.y) for s in message.poses], dtype=np.float64).reshape(-1, 2)
    xy = xy[np.isfinite(xy).all(axis=1)]
    length = float(np.hypot(*np.diff(xy, axis=0).T).sum()) if len(xy) > 1 else 0.0
    if len(xy) > limit:
        xy = xy[np.linspace(0, len(xy) - 1, int(limit)).astype(np.int64)]
    return {'frame': message.header.frame_id, 'n': len(message.poses), 'length_m': round(length, 1),
            'points_cm': np.rint(xy * 100.0).astype(np.int64).ravel().tolist()}


def grid_summary(message):
    info = message.info
    summary = {'frame': message.header.frame_id, 'w': info.width, 'h': info.height, 'res': round(info.resolution, 4)}
    summary.update(encoders.grid_numbers(np.frombuffer(message.data, dtype=np.int8), info.resolution))
    return summary


def matching_qos(publishers):
    """KEPT when every publisher of a topic keeps its last message for late subscribers (a map, a costmap),
    so that it arrives at once; NEWEST otherwise: a KEPT subscription would not hear a publisher that does
    not keep it, or one that is best effort."""
    if publishers and all(p.qos_profile.durability == DurabilityPolicy.TRANSIENT_LOCAL
                          and p.qos_profile.reliability == ReliabilityPolicy.RELIABLE for p in publishers):
        return KEPT
    return NEWEST


def turning(q):
    """The rotation matrix of a quaternion."""
    x, y, z, w = q.x, q.y, q.z, q.w
    return np.array([[1.0 - 2.0 * (y * y + z * z), 2.0 * (x * y - z * w), 2.0 * (x * z + y * w)],
                     [2.0 * (x * y + z * w), 1.0 - 2.0 * (x * x + z * z), 2.0 * (y * z - x * w)],
                     [2.0 * (x * z - y * w), 2.0 * (y * z + x * w), 1.0 - 2.0 * (x * x + y * y)]])


def detections_3d(message, place=None):
    """A Detection3DArray as {'frame', 'reported_in', 'rows'} of plain values.

    The detector reports in the optical frame of the camera (z ahead, x right, y down). `place` is
    (frame, rotation, translation) into a frame with x ahead and y left, from TF: with it the rows carry x, y, z
    and the bearing (left positive) in that frame. Without it the positions stay as they came and there is no
    bearing: none is made up from axes that are not known. A sighting without a depth has no range."""
    rows = []
    for d in message.detections:
        if not d.results:
            continue
        p, size = d.bbox.center.position, d.bbox.size
        located = not (size.x == 0.0 and size.y == 0.0)
        distance = math.sqrt(p.x * p.x + p.y * p.y + p.z * p.z)
        x, y, z, bearing = p.x, p.y, p.z, None
        if place is not None:
            x, y, z = (float(v) for v in place[1] @ np.array([p.x, p.y, p.z]) + (place[2] if located else 0.0))
            bearing = protocol.clean(math.degrees(math.atan2(y, x)), 1)
        rows.append({'cls': d.results[0].hypothesis.class_id, 'score': r2(d.results[0].hypothesis.score),
                     'x': r2(x), 'y': r2(y), 'z': r2(z), 'range': r2(distance) if located else None,
                     'bearing': bearing})
    return {'frame': place[0] if place is not None else message.header.frame_id,
            'reported_in': message.header.frame_id, 'rows': rows}
