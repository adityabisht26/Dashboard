"""SIMULATION TEST ONLY. Everything the dashboard can show, from the simulated rover of ~/Rover_Perception:
the object test world of rover_tracking (detector with its test-only colour backend, colour markers, object
map) together with the depth-camera node. The rover has no lidar since 2026-12-10, and with it the lidar node
and the fusion went (their version of this file is in ~/rover_ws/retired). RTAB-Map and Nav2's costmaps are
not started here yet: the MAPPING page shows them as not running. The dashboard itself is NOT started here:
it is a process of its own, and the test stops it while this keeps running.

The object map works in the frame "odom" here (the simulation has no localisation that publishes "map"), and
the simulation publishes the depth image under another name. Run it on a ROS domain and a Gazebo partition of its
own:

    export ROS_DOMAIN_ID=87 IGN_PARTITION=rover_test_87
    ros2 launch ~/rover_ws/src/rover_dashboard/test/sim/dashboard_sim.launch.py recon_root:=/tmp/recon_test

and start both halves of the dashboard on the same domain with a settings file that holds these lines:

    map_frame: 'odom'
    depth_topic: '/camera/camera/aligned_depth_to_color/image_raw'
    depth_info_topic: '/camera/camera/color/camera_info'
    recon.root: '/tmp/recon_test'

    export ROS_DOMAIN_ID=87
    ros2 launch rover_dashboard dashboard.launch.py config:=/path/to/those/lines.yaml use_sim_time:=true

Not run since the dashboard was split into a rover's and a base station's half (2026-12-22).
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, GroupAction, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCES = os.path.normpath(os.path.join(HERE, '..', '..', '..'))


def generate_launch_description():
    sim_time = {'use_sim_time': True}

    def config(package, name):
        return os.path.join(get_package_share_directory(package), 'config', name)

    return LaunchDescription([
        DeclareLaunchArgument('recon_root', description='Folder for the run folders of this test'),
        DeclareLaunchArgument('run_id', default_value=''),
        GroupAction([IncludeLaunchDescription(
            PythonLaunchDescriptionSource(os.path.join(SOURCES, 'rover_tracking', 'test', 'sim',
                                                       'object_map_sim.launch.py')),
            launch_arguments={'recon_root': LaunchConfiguration('recon_root'),
                              'run_id': LaunchConfiguration('run_id')}.items())]),
        Node(package='rover_depth_camera', executable='depth_camera_node', name='rover_depth_camera',
             output='screen',
             parameters=[config('rover_depth_camera', 'depth_camera.yaml'), sim_time,
                         {'depth_topic': '/camera/camera/aligned_depth_to_color/image_raw',
                          'info_topic': '/camera/camera/color/camera_info'}]),
    ])
