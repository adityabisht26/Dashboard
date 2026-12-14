# Rover Dashboard

The mission dashboard of our IRC 2027 rover: a web page served by the rover and opened in a browser on the
base station. ROS 2 Humble and FastAPI on the rover, React and TypeScript in the browser, one WebSocket
between them inside a bandwidth budget. No ROS traffic crosses the radio link, and the page needs nothing
from the internet.

| Page | What it is for |
|---|---|
| OVERVIEW | state of every part of the system, mission mode |
| TRAVERSAL | driving over the drive camera's video, drive read-outs, GNSS map |
| CAMERA | six cameras with EXPAND, RECORD and PHOTO; pictures sent at 480p, 720p or 1080p |
| MAPPING | RTAB-Map's map and 3D map, Nav2's costmaps, the D455's depth and terrain |
| DIAGNOSTICS | rates, delays and the radio link's load |
| CONTROLS | streams and thresholds |
| RADO | recon and delivery results, mission timers |
| ABEX | records of the Astrobiology Expedition |
| ARM | the robot arm, joint by joint; sends nothing until the arm's joints are named in the settings |

## What is here

| Folder | Content |
|---|---|
| [src/rover_dashboard](src/rover_dashboard/README.md) | the dashboard: backend, frontend source (`frontend/`), the built page (`web/`), settings, tests. Its README is the full manual |
| [src/rover_interfaces](src/rover_interfaces/README.md) | the ROS messages it needs |

Not here: the programs that feed it. Without them the dashboard starts and shows their parts as
Disconnected.

- Camera drivers, terrain check, detector and mapping are in the rover's perception workspace. The manual's
  commands with `rover_bringup` need that workspace.
- Driving needs `rover_control` from
  [Rover_Motor_Driver](https://github.com/adityabisht26/Rover_Motor_Driver). Without it the DRIVE read-outs
  stay empty.

## Install and build

Ubuntu 22.04 with ROS 2 Humble:

```bash
sudo apt install python3-fastapi python3-uvicorn python3-wsproto python3-psutil python3-opencv python3-numpy ros-humble-vision-msgs
```

```bash
git clone https://github.com/adityabisht26/Dashboard.git ~/Rover_Dashboard
```

```bash
cd ~/Rover_Dashboard && source /opt/ros/humble/setup.bash && colcon build --symlink-install
```

The page is already built, so Node.js is needed only to change the frontend.

## Run

```bash
source /opt/ros/humble/setup.bash && source ~/Rover_Dashboard/install/setup.bash && ros2 launch rover_dashboard dashboard.launch.py
```

Then open `http://127.0.0.1:8080`, or `http://<rover-ip>:8080` from another computer. With driving, source
`~/Rover_Motor_Driver/ros2_ws/install/setup.bash` before this workspace.

**There is no login.** Whoever reaches the port can see the dashboard and, outside AUTONOMOUS, drive the
rover. Keep it on the rover's own network.

## Tests

```bash
source /opt/ros/humble/setup.bash && source ~/Rover_Dashboard/install/setup.bash && cd ~/Rover_Dashboard/src/rover_dashboard && python3 -m pytest test
```

Tested on a laptop, in simulation and with a D455 that stood still. Not tested yet: the Jetson, the real
radio link, the real Teensy and motors, a real arm. The manual lists what was tested and how.
