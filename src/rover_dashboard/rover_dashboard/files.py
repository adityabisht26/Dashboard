"""Where the files that come with the package are: the settings file, the built web page.

No ROS imports (the ROS package index is asked only when the code does not run from the source tree).
"""
import os


def packaged(*parts):
    """A file or folder that comes with the package: in the source tree when the code runs from there (also
    after `colcon build --symlink-install`), else where the package was installed."""
    here = os.path.dirname(os.path.realpath(__file__))
    local = os.path.join(os.path.dirname(here), *parts)
    if os.path.exists(local):
        return local
    from ament_index_python.packages import get_package_share_directory
    return os.path.join(get_package_share_directory('rover_dashboard'), *parts)
