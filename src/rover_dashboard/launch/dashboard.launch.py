"""BOTH HALVES ON THIS COMPUTER: for a bench, a simulation, or a first try without the radio.

    ros2 launch rover_dashboard dashboard.launch.py
    ros2 launch rover_dashboard dashboard.launch.py config:=/path/to/mine.yaml port:=8090

Then open http://127.0.0.1:8080. With the rover and the base station on two computers, use rover.launch.py on
the rover and base.launch.py on the base station instead.
"""
import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration


def generate_launch_description():
    folder = os.path.join(get_package_share_directory('rover_dashboard'), 'launch')
    return LaunchDescription([
        DeclareLaunchArgument('config', default_value='',
                              description='A settings file of your own for the rover\'s half.'),
        DeclareLaunchArgument('mode', default_value='', description='TELEOP, RECON or AUTONOMOUS.'),
        DeclareLaunchArgument('use_sim_time', default_value='false'),
        DeclareLaunchArgument('port', default_value='8080', description='Port of the web page.'),
        DeclareLaunchArgument('open', default_value='false', description='true: open the page in the browser.'),
        IncludeLaunchDescription(PythonLaunchDescriptionSource(os.path.join(folder, 'rover.launch.py')),
                                 launch_arguments={'config': LaunchConfiguration('config'),
                                                   'mode': LaunchConfiguration('mode'), 'gps': 'false',
                                                   'use_sim_time': LaunchConfiguration('use_sim_time')}.items()),
        IncludeLaunchDescription(PythonLaunchDescriptionSource(os.path.join(folder, 'base.launch.py')),
                                 launch_arguments={'rover': '127.0.0.1', 'port': LaunchConfiguration('port'),
                                                   'open': LaunchConfiguration('open')}.items()),
    ])
