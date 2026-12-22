import os
from glob import glob

from setuptools import setup

package_name = 'rover_dashboard'


def web_files():
    """The built frontend, folder by folder, as it is served."""
    entries = []
    for folder, _, names in os.walk('web'):
        if names:
            entries.append((os.path.join('share', package_name, folder),
                            [os.path.join(folder, name) for name in sorted(names)]))
    return entries


setup(
    name=package_name,
    version='0.2.0',
    packages=[package_name],
    data_files=[
        ('share/ament_index/resource_index/packages', ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml', 'README.md']),
        ('share/' + package_name + '/launch', glob('launch/*.launch.py')),
        ('share/' + package_name + '/config', glob('config/*.yaml')),
    ] + web_files(),
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='Rover team',
    maintainer_email='todo@example.com',
    description='Mission dashboard: a ROS node on the rover, a web server on the base station, GStreamer video between them.',
    license='TODO: License declaration',
    tests_require=['pytest'],
    entry_points={
        'console_scripts': [
            'rover_node = rover_dashboard.rover_node:main',         # on the rover
            'gps_reader = rover_dashboard.gps_reader:main',         # on the rover: the GNSS receiver as NavSatFix
            'base_server = rover_dashboard.base_server:main',       # on the base station
            'link_check = rover_dashboard.link_check:main',         # what arrives from the rover, without a browser
        ],
    },
)
