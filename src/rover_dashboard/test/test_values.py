"""ROS messages as the plain values the dashboard shows (values.py). No running ROS system is needed."""
import array
import math

import numpy as np
from geometry_msgs.msg import Point, PoseStamped, Vector3
from nav_msgs.msg import Odometry, Path
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import PointCloud2, PointField
from std_msgs.msg import Header
from vision_msgs.msg import Detection3D, Detection3DArray, ObjectHypothesisWithPose

from rover_dashboard import values
from rover_interfaces.msg import Obstacle, ObstacleArray


def obstacle(x, y, nearest, source, kind=Obstacle.KIND_RAISED):
    return Obstacle(centroid=Point(x=x, y=y, z=0.3), extent=Vector3(x=0.4, y=0.2, z=0.6), min_range=nearest,
                    max_range=nearest + 0.4, bearing=math.atan2(y, x), width=0.2, source=source, kind=kind)


def test_obstacles_become_short_rows_and_the_nearest_is_named():
    message = ObstacleArray(obstacles=[obstacle(3.0, 0.5, 2.8, Obstacle.SOURCE_BOTH),
                                       obstacle(1.0, -1.0, 1.2, Obstacle.SOURCE_DEPTH, Obstacle.KIND_DROP)])
    rows = values.obstacle_rows(message)
    assert rows[0] == [3.0, 0.5, 0.3, 0.4, 0.2, 0.6, 2.8, 9.5, 0.2, 3, 0]
    assert rows[1][6:] == [1.2, -45.0, 0.2, 2, 1]
    assert values.closest(message) == {'range': 1.2, 'bearing': -45.0, 'source': 2, 'kind': 1}
    assert values.closest(ObstacleArray()) is None and values.obstacle_rows(ObstacleArray()) == []


def cloud(names, values, big_endian=False):
    values = np.asarray(values, dtype='<f4').reshape(-1, len(names))
    fields = [PointField(name=name, offset=4 * i, datatype=PointField.FLOAT32, count=1)
              for i, name in enumerate(names)]
    return PointCloud2(header=Header(frame_id='base_link'), height=1, width=len(values), fields=fields,
                       is_bigendian=big_endian, point_step=4 * len(names), row_step=4 * len(names) * len(values),
                       data=array.array('B', values.tobytes()), is_dense=True)


def fields(message, names):
    return values.cloud_fields(message, names)


def test_x_and_y_are_read_from_a_point_cloud_whatever_else_it_carries():
    points = [[1.0, 2.0, 3.0, 7.0], [4.0, 5.0, 6.0, 8.0]]
    assert fields(cloud(['x', 'y', 'z', 'cluster'], points), ('x', 'y')).tolist() == [[1.0, 2.0], [4.0, 5.0]]
    assert fields(cloud(['z', 'y', 'x'], [[3.0, 2.0, 1.0]]), ('x', 'y')).tolist() == [[1.0, 2.0]]
    assert fields(cloud(['x', 'y', 'z'], np.zeros((0, 3))), ('x', 'y')).shape == (0, 2)
    assert fields(cloud(['a', 'b'], [[1.0, 2.0]]), ('x', 'y')).shape == (0, 2)           # no x and y: nothing
    assert fields(cloud(['x', 'y'], [[1.0, 2.0]], big_endian=True), ('x', 'y')).shape == (0, 2)


def sighting(name, score, x, y, z, located=True):
    result = ObjectHypothesisWithPose()
    result.hypothesis.class_id, result.hypothesis.score = name, score
    detection = Detection3D(results=[result])
    detection.bbox.center.position.x, detection.bbox.center.position.y, detection.bbox.center.position.z = x, y, z
    if located:
        detection.bbox.size.x = detection.bbox.size.y = detection.bbox.size.z = 0.2
    return detection


def test_a_sighting_without_a_depth_has_a_bearing_but_no_range():
    message = Detection3DArray(header=Header(frame_id='camera_color_optical_frame'),
                               detections=[sighting('hammer', 0.8, -1.0, 0.0, 4.0),       # 1 m left, 4 m ahead
                                           sighting('wrench', 0.5, 0.7, 0.0, 0.7, located=False),
                                           Detection3D()])
    # no transform known: positions as they came, and no bearing is made up
    plain = values.detections_3d(message)
    assert plain['frame'] == plain['reported_in'] == 'camera_color_optical_frame' and len(plain['rows']) == 2
    assert plain['rows'][0]['cls'] == 'hammer' and plain['rows'][0]['score'] == 0.8
    assert plain['rows'][0]['range'] == 4.12 and plain['rows'][0]['bearing'] is None
    assert (plain['rows'][0]['x'], plain['rows'][0]['z']) == (-1.0, 4.0) and plain['rows'][1]['range'] is None
    # the camera 0.2 m ahead of and 0.5 m above the rover's centre, looking straight ahead
    optical_to_body = np.array([[0.0, 0.0, 1.0], [-1.0, 0.0, 0.0], [0.0, -1.0, 0.0]])
    placed = values.detections_3d(message, ('base_link', optical_to_body, np.array([0.2, 0.0, 0.5])))
    assert placed['frame'] == 'base_link' and placed['reported_in'] == 'camera_color_optical_frame'
    hammer, wrench = placed['rows']
    assert (hammer['x'], hammer['y'], hammer['z']) == (4.2, 1.0, 0.5)
    assert hammer['bearing'] == 13.4 and hammer['range'] == 4.12      # left is positive; distance from the camera
    assert wrench['range'] is None and wrench['bearing'] == -45.0       # a direction only: turned, not moved


def test_x_y_and_z_of_the_3d_map_are_read_whatever_else_it_carries():
    points = [[1.0, 2.0, 3.0, 9.0], [4.0, 5.0, 6.0, 9.0]]                # x, y, z and RTAB-Map's packed colour
    assert fields(cloud(['x', 'y', 'z', 'rgb'], points), ('x', 'y', 'z')).tolist() == [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0]]
    assert fields(cloud(['x', 'y'], [[1.0, 2.0]]), ('x', 'y', 'z')).shape == (0, 3)            # no z: nothing
    assert fields(cloud(['x', 'y', 'z'], [[1.0, 2.0, 3.0]], big_endian=True), ('x', 'y', 'z')).shape == (0, 3)


def odometry(x, yaw, speed, variance=0.01):
    message = Odometry(header=Header(frame_id='odom'), child_frame_id='base_link')
    message.pose.pose.position.x = x
    message.pose.pose.orientation.z, message.pose.pose.orientation.w = math.sin(yaw / 2.0), math.cos(yaw / 2.0)
    message.pose.covariance[0] = variance
    message.twist.twist.linear.x, message.twist.twist.angular.z = speed, 0.5
    return message


def test_odometry_becomes_plain_values_and_rtabmaps_lost_odometry_is_seen():
    row = values.odometry_row(odometry(2.5, math.radians(30.0), 0.4))
    assert row == {'frame': 'odom', 'child': 'base_link', 'x': 2.5, 'y': 0.0, 'z': 0.0, 'yaw': 30.0,
                   'speed': 0.4, 'turn': 28.6, 'lost': False}
    assert values.odometry_row(odometry(0.0, 0.0, 0.0, variance=9999.0))['lost'] is True


def test_a_long_path_is_thinned_evenly_and_keeps_its_ends_and_its_length():
    message = Path(header=Header(frame_id='map'))
    for i in range(1001):                                                 # 10 m straight ahead, 1 cm apart
        pose = PoseStamped()
        pose.pose.position.x, pose.pose.position.y = i * 0.01, 1.0
        message.poses.append(pose)
    row = values.path_row(message, 100)
    assert row['frame'] == 'map' and row['n'] == 1001 and row['length_m'] == 10.0
    assert len(row['points_cm']) == 200 and row['points_cm'][:2] == [0, 100] and row['points_cm'][-2:] == [1000, 100]
    assert values.path_row(Path(), 100) == {'frame': '', 'n': 0, 'length_m': 0.0, 'points_cm': []}


class Publisher:
    def __init__(self, reliability, durability):
        self.qos_profile = QoSProfile(depth=1, reliability=reliability, durability=durability)


def test_a_map_kept_by_all_its_publishers_is_subscribed_to_so_that_it_arrives_at_once():
    kept = Publisher(ReliabilityPolicy.RELIABLE, DurabilityPolicy.TRANSIENT_LOCAL)
    assert values.matching_qos([kept, kept]) is values.KEPT
    assert values.matching_qos([kept, Publisher(ReliabilityPolicy.RELIABLE, DurabilityPolicy.VOLATILE)]) \
        is values.NEWEST
    assert values.matching_qos([Publisher(ReliabilityPolicy.BEST_EFFORT, DurabilityPolicy.TRANSIENT_LOCAL)]) \
        is values.NEWEST
    assert values.matching_qos([]) is values.NEWEST


def test_the_rotation_of_a_quaternion():
    from geometry_msgs.msg import Quaternion
    half = math.sqrt(0.5)
    quarter_left = values.turning(Quaternion(x=0.0, y=0.0, z=half, w=half))          # 90 degrees about z
    assert np.allclose(quarter_left @ np.array([1.0, 0.0, 0.0]), [0.0, 1.0, 0.0])
    optical = values.turning(Quaternion(x=-0.5, y=0.5, z=-0.5, w=0.5))                # camera_link -> optical
    assert np.allclose(optical @ np.array([0.0, 0.0, 1.0]), [1.0, 0.0, 0.0])            # optical z is ahead
    assert np.allclose(optical @ np.array([1.0, 0.0, 0.0]), [0.0, -1.0, 0.0])           # optical x is right
