"""The MAPPING page's streams, made by the real ROS half of the backend from the kinds of message RTAB-Map and
Nav2's costmap nodes publish.

A node of this test publishes synthetic messages (made here, for this test only) on topics of its own under
/test_mapping, on ROS domain 87, so that no rover hears them and nothing of a rover is heard. The drive of
the backend is switched off and its topics moved under /test_mapping as well."""
import array

import cv2
import numpy as np
import pytest
import rclpy
from geometry_msgs.msg import PoseStamped
from nav_msgs.msg import OccupancyGrid, Odometry, Path
from rclpy.executors import SingleThreadedExecutor
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import PointCloud2, PointField
from std_msgs.msg import Header

from rover_dashboard import command_gate, health, ros_side

DOMAIN = 87
TOPICS = {'odometry_topic': '/test_mapping/odom', 'map_path_topic': '/test_mapping/path',
          'local_costmap_topic': '/test_mapping/local_costmap', 'map_topic': '/test_mapping/map',
          'global_costmap_topic': '/test_mapping/global_costmap', 'map_cloud_topic': '/test_mapping/cloud_map'}
KEPT = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE, durability=DurabilityPolicy.TRANSIENT_LOCAL)


def grid(frame, width, height, resolution, fill=-1):
    message = OccupancyGrid(header=Header(frame_id=frame))
    message.info.width, message.info.height, message.info.resolution = width, height, resolution
    message.info.origin.position.x, message.info.origin.position.y = -2.0, -3.0
    message.info.origin.orientation.w = 1.0
    cells = np.full((height, width), fill, dtype=np.int8)
    return message, cells


def odometry(x, lost=False):
    message = Odometry(header=Header(frame_id='odom'), child_frame_id='base_link')
    message.pose.pose.position.x = 0.0 if lost else x
    message.pose.pose.orientation.w = 1.0
    message.pose.covariance[0] = 9999.0 if lost else 0.001
    message.twist.twist.linear.x = 0.0 if lost else 0.3
    return message


def map_cloud(count):
    values = np.zeros((count, 4), dtype='<f4')
    values[:, 0] = np.linspace(0.0, 30.0, count)
    values[:, 2] = 0.5
    fields = [PointField(name=name, offset=4 * i, datatype=PointField.FLOAT32, count=1)
              for i, name in enumerate(('x', 'y', 'z', 'rgb'))]
    return PointCloud2(header=Header(frame_id='map'), height=1, width=count, fields=fields, is_bigendian=False,
                       point_step=16, row_step=16 * count, data=array.array('B', values.tobytes()), is_dense=True)


@pytest.fixture
def rig(tmp_path):
    settings = dict(TOPICS, **{
        'drive.enabled': 'false', 'drive.cmd_vel_topic': '/test_mapping/cmd_vel',
        'drive.arm_topic': '/test_mapping/arm', 'drive.status_topic': '/test_mapping/status',
        'gps_topic': '/test_mapping/gps', 'mode_topic': '/test_mapping/mode',
        'science.folder': str(tmp_path / 'abex'), 'cameras.folder': str(tmp_path / 'recordings'),
        'mapping.max_cells': '100', 'mapping.cloud_points': '1000'})
    arguments = ['--ros-args'] + [part for name, value in settings.items() for part in ('-p', '%s:=%s' % (name, value))]
    rclpy.init(args=arguments, domain_id=DOMAIN)
    ros = ros_side.RosSide(command_gate.Gate())
    source = rclpy.create_node('test_mapping_source')
    executor = SingleThreadedExecutor()
    executor.add_node(ros)
    executor.add_node(source)

    def spin_until(condition, seconds, every=None):
        end = ros.steady() + seconds
        while ros.steady() < end:
            if every is not None:
                every()
            executor.spin_once(timeout_sec=0.02)
            if condition():
                return True
        return False
    try:
        yield ros, source, spin_until
    finally:
        executor.shutdown()
        source.destroy_node()
        ros.close()
        ros.destroy_node()
        rclpy.shutdown()


def test_the_mapping_page_gets_odometry_path_maps_and_the_3d_map(rig):
    ros, source, spin_until = rig
    assert ros.settings['odometry_topic'] == '/test_mapping/odom'        # the test's own topics only
    odometry_pub = source.create_publisher(Odometry, TOPICS['odometry_topic'], 10)
    path_pub = source.create_publisher(Path, TOPICS['map_path_topic'], KEPT)
    local_pub = source.create_publisher(OccupancyGrid, TOPICS['local_costmap_topic'], KEPT)
    map_pub = source.create_publisher(OccupancyGrid, TOPICS['map_topic'], KEPT)
    global_pub = source.create_publisher(OccupancyGrid, TOPICS['global_costmap_topic'], KEPT)
    cloud_pub = source.create_publisher(PointCloud2, TOPICS['map_cloud_topic'], KEPT)

    # the map: 250 x 120 cells of 5 cm, known in its first corner, with one obstacle cell; published once,
    # before the backend wants it: kept by its publisher, it must arrive all the same
    the_map, cells = grid('map', 250, 120, 0.05)
    cells[:40, :60] = 0
    cells[10, 20] = 100
    the_map.data = array.array('b', cells.tobytes())
    map_pub.publish(the_map)
    costs, cells = grid('map', 250, 120, 0.05, fill=0)
    cells[100:, 200:] = 99
    costs.data = array.array('b', cells.tobytes())
    global_pub.publish(costs)
    cloud_pub.publish(map_cloud(50000))
    path = Path(header=Header(frame_id='map'))
    for i in range(10):
        pose = PoseStamped()
        pose.pose.position.x = 0.5 * i
        path.poses.append(pose)
    path_pub.publish(path)
    local, cells = grid('odom', 60, 60, 0.05, fill=0)
    cells[30, 30] = 100
    local.data = array.array('b', cells.tobytes())
    local_pub.publish(local)

    def want():
        for stream in ('map_grid', 'global_costmap', 'map_cloud'):
            ros.want(stream)
        odometry_pub.publish(odometry(1.25))
    assert spin_until(lambda: all(ros.sources[key].latest[1] is not None for key in (
        'map_grid', 'global_costmap', 'map_cloud', 'map_path', 'local_costmap', 'odometry')), 5.0, want)
    assert set(ros.demand_subscriptions) >= {'map_grid', 'global_costmap', 'map_cloud'}
    spin_until(lambda: False, 0.5, want)                                # the mapping document made again

    document = ros.sources['mapping'].latest[1]
    assert document['odometry']['x'] == 1.25 and document['odometry']['lost'] is False
    assert document['odometry']['speed'] == 0.3 and 'lost_s' not in document['odometry']
    assert document['path']['n'] == 10 and document['path']['length_m'] == 4.5
    assert document['path']['points_cm'][-2:] == [450, 0]
    assert document['maps']['map']['grid']['w'] == 250 and document['maps']['map']['grid']['known'] == 2400
    assert document['maps']['map']['grid']['occupied'] == 1 and document['maps']['map']['publishers'] == 1
    assert document['maps']['map']['subscribed'] is True and document['maps']['cloud']['points'] == 50000
    assert document['maps']['local']['grid']['occupied'] == 1
    assert document['maps']['global']['grid']['occupied_m2'] == round(50 * 20 * 0.0025, 1)

    feeds = ros.feeds()
    stamp, description, payload = feeds['map_grid'][1]()
    picture = cv2.imdecode(np.frombuffer(payload, np.uint8), cv2.IMREAD_UNCHANGED)
    assert description['factor'] == 3 and (description['w'], description['h']) == (84, 40)
    assert description['res'] == 0.15 and description['of'] == [250, 120] and picture.shape == (40, 84)
    assert (description['x'], description['y']) == (-2.0, -3.0)
    assert picture[40 - 1 - 10 // 3, 20 // 3] == 100                    # the obstacle, +y up
    assert picture[0, 83] == 255 and picture[39, 0] == 0                 # unknown far away, free in the corner
    stamp, description, payload = feeds['map_cloud'][1]()
    assert description['n'] == 1000 and description['of'] == 50000 and len(payload) == 6000
    assert description['frame'] == 'map' and description['high'] == [30.0, 0.0, 0.5]
    stamp, description, document = feeds['costmap'][1]()
    assert document['grid']['w'] == 60 and document['grid']['lethal'] == 1

    # the odometry is lost: RTAB-Map then sends zeros with a variance of 9999
    def lose():
        odometry_pub.publish(odometry(0.0, lost=True))
    assert spin_until(lambda: (ros.sources['mapping'].latest[1]['odometry'] or {}).get('lost') is True, 3.0, lose)
    spin_until(lambda: False, 0.5, lose)
    assert ros.sources['mapping'].latest[1]['odometry']['lost_s'] >= 0.2

    ros.publish_health()
    components = ros.sources['health'].latest[1]['components']
    assert 'lidar' not in components and 'fusion' not in components
    assert components['mapping']['state'] != health.DISCONNECTED        # publishers there (rates are this test's)
    assert components['costmaps']['state'] != health.DISCONNECTED
    rows = {row['key'] for row in ros.sources['health'].latest[1]['topics']}
    assert {'odometry', 'map_path', 'local_costmap'} <= rows and 'scan' not in rows


def test_maps_that_nobody_publishes_are_reported_as_missing(rig):
    ros, source, spin_until = rig
    spin_until(lambda: ros.sources['mapping'].latest[1] is not None, 2.0)
    document = ros.sources['mapping'].latest[1]
    assert document['odometry'] is None and document['path'] is None
    for name in ('map', 'global', 'local', 'cloud'):
        assert document['maps'][name]['publishers'] == 0 and document['maps'][name]['age'] is None
    ros.publish_health()
    components = ros.sources['health'].latest[1]['components']
    assert components['mapping'] == {'state': health.DISCONNECTED, 'text': 'odometry: no publisher'}
    assert components['costmaps'] == {'state': health.DISCONNECTED, 'text': 'local_costmap: no publisher'}
    assert components['perception']['state'] == health.DISCONNECTED
