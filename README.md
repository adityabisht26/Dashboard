# Rover Dashboard

The mission dashboard of our IRC 2027 rover, in two halves:

- **on the rover (Jetson)**: a ROS 2 Humble node that reads the rover's topics, sends telemetry over one TCP
  connection, and runs GStreamer to send each camera as H.264 over UDP (with the Jetson's hardware encoder);
  beside it a small node that reads the GNSS receiver;
- **on the base station (laptop)**: a small web server without ROS that keeps the link to the rover, receives the
  video, and serves the page (React, TypeScript) to a browser on the same computer.

No ROS traffic crosses the radio link, and the page needs nothing from the internet.

| Page | What it is for |
|---|---|
| OVERVIEW | state of every part of the system, mission mode, the link to the rover |
| TRAVERSAL | driving over the drive camera's video, drive read-outs, GNSS map |
| CAMERA | six cameras with EXPAND, RECORD and PHOTO |
| MAPPING | RTAB-Map's map and 3D map, Nav2's costmaps, the D455's depth and terrain |
| DIAGNOSTICS | topics, the link, every camera's video at both ends with its GStreamer command, the rover's computer |
| CONTROLS | streams, video size and bitrate, thresholds |
| RADO | recon and delivery results, mission timers |
| ABEX | records of the Astrobiology Expedition |
| ARM | the robot arm, joint by joint; sends nothing until the arm's joints are named in the settings |

## What is here

| Folder | Content |
|---|---|
| [src/rover_dashboard](src/rover_dashboard/README.md) | both halves, the frontend's source (`frontend/`), the built page (`web/`), settings, tests. Its README is the manual, with **where to look when nothing comes from the rover** |
| [src/rover_interfaces](src/rover_interfaces/README.md) | the ROS messages it needs |
| [start.sh](start.sh), [rover_settings.yaml](rover_settings.yaml) | for our rover's Jetson: one script that starts the Teensy bridge (of the VYOMI project in `~/VYOMI`), the rover's half and the GNSS reader, and the rover's own settings |

Not here: the programs that feed it (perception, mapping, the motor driver). Without them the dashboard starts
and shows their parts as Disconnected. Driving needs `rover_control` from
[Rover_Motor_Driver](https://github.com/adityabisht26/Rover_Motor_Driver).

## Install and build

On both computers (Ubuntu 22.04):

```bash
sudo apt install gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly gstreamer1.0-libav
```

On the rover, with ROS 2 Humble:

```bash
sudo apt install python3-yaml python3-psutil python3-opencv python3-numpy ros-humble-vision-msgs
```

On the base station:

```bash
sudo apt install python3-fastapi python3-uvicorn python3-wsproto
```

On each:

```bash
git clone https://github.com/adityabisht26/Dashboard.git ~/Rover_Dashboard
```

```bash
cd ~/Rover_Dashboard && source /opt/ros/humble/setup.bash && colcon build --symlink-install
```

The page is already built, so Node.js is needed only to change the frontend.

## Run

On the rover, **and only there** (on our rover's Jetson: `~/Rover_Dashboard/start.sh`, which also starts the
bridge to the Teensy):

```bash
source /opt/ros/humble/setup.bash && source ~/Rover_Dashboard/install/setup.bash && ros2 launch rover_dashboard rover.launch.py
```

On the base station (with the rover's address):

```bash
source /opt/ros/humble/setup.bash && source ~/Rover_Dashboard/install/setup.bash && ros2 launch rover_dashboard base.launch.py rover:=192.168.50.147
```

Then open `http://127.0.0.1:8080` on the base station. Both halves on one computer, for a bench:
`ros2 launch rover_dashboard dashboard.launch.py`.

When nothing arrives, this says which part is at fault, step by step:

```bash
source ~/Rover_Dashboard/install/setup.bash && ros2 run rover_dashboard link_check --rover 192.168.50.147
```

**There is no login.** Whoever reaches the base station's port 8080 or the rover's port 5500 can see the
dashboard and, outside AUTONOMOUS, drive the rover. Keep both on the rover's own network.

## Tests

```bash
source /opt/ros/humble/setup.bash && source ~/Rover_Dashboard/install/setup.bash && cd ~/Rover_Dashboard/src/rover_dashboard && python3 -m pytest test
```

Tested on one laptop (245 tests, a browser), and on 2026-12-22 on the rover's Jetson over the antenna at bench
distance: the Brio 100 through the Jetson's hardware encoder arrives at 30 pictures a second, and the GPS
inside the rover's radio is read and shown on the map (indoors its fix was tens of metres off: judge it
outdoors). The bridge reaches the Teensy on port 184, not 8888: the firmware keeps its port in eight bits.
**Not tested yet: driving the real rover through it** (the Teensy came onto the network only at the end),
the GNSS under an open sky, range, a real arm. The manual lists what was tested and how.
