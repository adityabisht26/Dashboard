"""ON THE BASE STATION (the operator's computer): the web page, and the link to the rover.

    ros2 launch rover_dashboard base.launch.py rover:=192.168.50.147
    ros2 launch rover_dashboard base.launch.py rover:=192.168.50.147 open:=true      # and open the page

Then open http://127.0.0.1:8080 in a browser on this computer. The base station's half needs no ROS: without
it, from src/rover_dashboard:    python3 -m rover_dashboard.base_server --rover 192.168.50.147
"""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, ExecuteProcess, OpaqueFunction, TimerAction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def base(context):
    value = {name: LaunchConfiguration(name).perform(context)
             for name in ('rover', 'rover_port', 'port', 'video_port', 'open')}
    actions = [Node(package='rover_dashboard', executable='base_server', output='screen',
                    arguments=['--rover', value['rover'], '--rover-port', value['rover_port'],
                               '--port', value['port'], '--video-port', value['video_port']])]
    if value['open'].lower() == 'true':
        page = ExecuteProcess(cmd=['xdg-open', 'http://127.0.0.1:%s' % value['port']], output='log')
        actions.append(TimerAction(period=2.0, actions=[page]))
    return actions


def generate_launch_description():
    return LaunchDescription([
        DeclareLaunchArgument('rover', default_value='192.168.50.147', description='Address of the rover.'),
        DeclareLaunchArgument('rover_port', default_value='5500', description='The rover\'s link port.'),
        DeclareLaunchArgument('port', default_value='8080', description='Port of the web page.'),
        DeclareLaunchArgument('video_port', default_value='5600',
                              description='First of the six UDP ports the video is received on.'),
        DeclareLaunchArgument('open', default_value='false', description='true: open the page in the browser.'),
        OpaqueFunction(function=base),
    ])
