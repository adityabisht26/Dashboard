"""ON THE ROVER (the Jetson): the rover's half of the dashboard.

    ros2 launch rover_dashboard rover.launch.py
    ros2 launch rover_dashboard rover.launch.py config:=/home/rover/mine.yaml mode:=RECON
    ros2 launch rover_dashboard rover.launch.py gps:=false          # another driver publishes the GNSS fix

It waits for the base station on TCP port 5500 (link.port in config/rover.yaml). On the base station:

    ros2 launch rover_dashboard base.launch.py rover:=<address of the rover>
"""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def rover(context):
    config = LaunchConfiguration('config').perform(context)
    mode = LaunchConfiguration('mode').perform(context)
    parameters = {'use_sim_time': LaunchConfiguration('use_sim_time').perform(context).lower() == 'true'}
    if mode:
        parameters['mode'] = mode
    nodes = [Node(package='rover_dashboard', executable='rover_node', name='rover_dashboard', output='screen',
                  arguments=['--config', config] if config else [], parameters=[parameters])]
    if LaunchConfiguration('gps').perform(context).lower() == 'true':
        nodes.append(Node(package='rover_dashboard', executable='gps_reader', name='gps_reader', output='screen',
                          arguments=['--config', config] if config else []))
    return nodes


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('config', default_value='',
                              description='A settings file of your own: only the lines that differ from '
                                          'config/rover.yaml.'),
        DeclareLaunchArgument('mode', default_value='', description='TELEOP, RECON or AUTONOMOUS.'),
        DeclareLaunchArgument('gps', default_value='true',
                              description='true: also start gps_reader, which reads the GNSS receiver\'s serial '
                                          'port and publishes the fix. false when another driver does that.'),
        DeclareLaunchArgument('use_sim_time', default_value='false'),
        OpaqueFunction(function=rover),
    ])
