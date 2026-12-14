"""The dashboard backend by itself.

    ros2 launch rover_dashboard dashboard.launch.py
    ros2 launch rover_dashboard dashboard.launch.py port:=8090 mode:=RECON budget_bps:=1000000
    ros2 launch rover_dashboard dashboard.launch.py budget_bps:=20000000 picture_rate_hz:=15     # no radio link

Then open http://<address of this computer>:<port> in a browser on the base station.
An argument that is not given leaves the value of the parameter file as it is.
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

OVERRIDES = {'port': int, 'mode': str, 'budget_bps': float, 'title': str, 'base_frame': str}
PICTURES = ('rgb', 'depth', 'detections')       # the streams picture_rate_hz is for


def backend(context):
    given = {'use_sim_time': LaunchConfiguration('use_sim_time').perform(context).lower() == 'true'}
    for name, kind in OVERRIDES.items():
        text = LaunchConfiguration(name).perform(context)
        if text:
            given[name] = kind(text)
    rate = LaunchConfiguration('picture_rate_hz').perform(context)
    if rate:
        given.update({'rate.' + name: float(rate) for name in PICTURES})
    return [Node(package='rover_dashboard', executable='dashboard_node', name='rover_dashboard', output='screen',
                 parameters=[LaunchConfiguration('params_file').perform(context), given])]


def generate_launch_description():
    defaults = os.path.join(get_package_share_directory('rover_dashboard'), 'config', 'dashboard.yaml')
    return LaunchDescription([
        DeclareLaunchArgument('params_file', default_value=defaults, description='Parameter file of the backend.'),
        DeclareLaunchArgument('port', default_value='', description='Port of the web server.'),
        DeclareLaunchArgument('mode', default_value='', description='TELEOP, RECON or AUTONOMOUS.'),
        DeclareLaunchArgument('budget_bps', default_value='',
                              description='What all browsers together may be sent (bits per second).'),
        DeclareLaunchArgument('title', default_value='', description='Name shown at the top.'),
        DeclareLaunchArgument('base_frame', default_value='',
                              description='Frame of the rover; camera_link_level with the camera on a table.'),
        DeclareLaunchArgument('picture_rate_hz', default_value='',
                              description='Most pictures per second of each picture stream (rgb, depth, '
                                          'detections).'),
        DeclareLaunchArgument('use_sim_time', default_value='false'),
        OpaqueFunction(function=backend),
    ])
