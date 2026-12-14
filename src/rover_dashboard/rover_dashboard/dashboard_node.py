"""The dashboard backend: one process with the ROS half in a thread of its own and the web server in the
main thread. It is started by itself; no perception node knows it exists.

    ros2 run rover_dashboard dashboard_node
"""
import os
import sys
import threading

import rclpy
from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor
from rclpy.signals import SignalHandlerOptions


def main():
    try:
        from rover_dashboard import command_gate, hub, server
        from rover_dashboard.ros_side import RosSide
    except ImportError as exc:
        sys.exit('rover_dashboard cannot start: %s.\nIt needs FastAPI, uvicorn and wsproto:\n'
                 '    sudo apt install python3-fastapi python3-uvicorn python3-wsproto' % exc)
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)      # the web server takes Ctrl-C
    gate = command_gate.Gate()
    ros = RosSide(gate)
    settings = ros.settings
    audit = command_gate.Audit(settings['audit.folder'])
    web_root = behind_links(os.path.expanduser(settings['web_root'])) if settings['web_root'] else web_folder()
    shared = hub.Hub(ros, gate, audit)
    web = server.web_server(server.application(shared, web_root), settings['host'], settings['port'])
    shared.stopping = lambda: web.should_exit
    executor = SingleThreadedExecutor()
    executor.add_node(ros)

    def spin():
        try:
            executor.spin()
        except ExternalShutdownException:
            pass
        except Exception as exc:        # noqa: B902 without its ROS half the backend has nothing to show
            if web.should_exit:         # while it stops, executor.shutdown can catch the executor in mid-wait
                ros.get_logger().debug('the ROS half, stopping: %r' % exc)
            else:
                ros.get_logger().fatal('the ROS half stopped: %r' % exc)
        web.should_exit = True

    thread = threading.Thread(target=spin, name='ros', daemon=True)
    thread.start()
    everywhere = settings['host'] in ('0.0.0.0', '')
    ros.get_logger().info('the dashboard is a web page: open http://%s:%d in a browser on this computer%s '
                          '(frontend from %s)'
                          % ('127.0.0.1' if everywhere else settings['host'], settings['port'],
                             ', or http://<address of this computer>:%d from another' % settings['port']
                             if everywhere else '', web_root))
    try:
        web.run()
    finally:
        # The ROS thread must be out of rclpy before the interpreter ends: a thread still inside rclpy's C++ code
        # then aborts the whole process ("terminate called without an active exception", exit code 134). The
        # executor lets the callback that runs finish and ends spin(); then the thread is waited for.
        web.should_exit = True
        executor.shutdown(timeout_sec=1.0)
        thread.join(timeout=2.0)
        if thread.is_alive():
            ros.get_logger().warning('the ROS thread did not stop within 3 s: the process may end abruptly')
        ros.close()
        audit.close()
        if rclpy.ok():
            rclpy.shutdown()


def behind_links(folder):
    """The folder the files of `folder` really lie in. After `colcon build --symlink-install` the installed
    frontend is a set of links into the source tree, and the web server serves no file that leaves its
    folder through a link: it is given the folder the links lead to."""
    index = os.path.join(folder, 'index.html')
    return os.path.dirname(os.path.realpath(index)) if os.path.islink(index) else folder


def web_folder():
    """The built frontend as it is installed with the package."""
    from ament_index_python.packages import get_package_share_directory
    return behind_links(os.path.join(get_package_share_directory('rover_dashboard'), 'web'))


if __name__ == '__main__':
    main()
