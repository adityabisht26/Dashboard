# rover_dashboard

The mission dashboard, in two halves that talk over the radio link:

```
        ROVER (Jetson)                        radio link                 BASE STATION (laptop)
 ┌───────────────────────────┐                                    ┌──────────────────────────────┐
 │ rover_node   (ROS 2)      │  telemetry, answers   TCP 5500     │ base_server   (no ROS)       │
 │  reads the ROS topics     │ ─────────────────────────────────▶ │  keeps the link to the rover │
 │  publishes cmd_vel ...    │ ◀───────────────────────────────── │  serves the page on :8080    │
 │                           │  requests (keys, settings)         │  one WebSocket per browser   │
 │ gst-launch-1.0 per camera │  H.264 in RTP        UDP 5600..5605│ gst-launch-1.0 per camera    │
 │  camera → H.264 → UDP     │ ─────────────────────────────────▶ │  UDP → pictures for the page │
 │ file port                 │  downloads            TCP 5501     │                              │
 └───────────────────────────┘ ◀───────────────────────────────── └──────────────┬───────────────┘
                                                                       browser: http://127.0.0.1:8080
```

- **No ROS traffic crosses the radio.** The rover's half reads the topics on the rover itself. The base
  station's half is plain Python and needs no ROS at all.
- **Telemetry** travels on one TCP connection. The rover sends of each stream the newest item, and builds the
  next frame only when the one before has left: on a slow link every stream comes less often and none grows old.
- **Video** is H.264 made by GStreamer, sent as RTP over UDP straight to the base station. A 720p camera at 30
  pictures a second takes about 1.5 Mbit/s (as JPEG pictures it took about 40).
- **Every part says what it is doing**: one log line every ten seconds on each side, the exact GStreamer command
  of every camera in the log and on the DIAGNOSTICS page, and a check tool that tests the chain step by step.

Version 0.2.0 (2026-12-22) replaced the first design, in which one process on the rover served the page and the
pictures travelled as JPEG inside the WebSocket. See [What changed](#what-changed-in-020).

## Install

On **both** computers, Ubuntu 22.04. GStreamer for the video:

```bash
sudo apt install gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-plugins-ugly gstreamer1.0-libav
```

On the **rover** (ROS 2 Humble is there already):

```bash
sudo apt install python3-yaml python3-psutil python3-opencv python3-numpy ros-humble-vision-msgs
```

On the **base station**:

```bash
sudo apt install python3-fastapi python3-uvicorn python3-wsproto
```

Build, on each computer that uses `ros2 launch` (the base station can do without, see [Run](#run)):

```bash
cd ~/Rover_Dashboard && source /opt/ros/humble/setup.bash && colcon build --symlink-install
```

On a Jetson, JetPack brings the hardware encoder's GStreamer elements (`nvv4l2h264enc`, `nvv4l2decoder`,
`nvvidconv`); nothing else is needed for them. What a computer has:

```bash
source ~/Rover_Dashboard/install/setup.bash && ros2 run rover_dashboard rover_node --show-config
```

prints the settings in force, the cameras found and the H.264 encoders GStreamer has there, best first.

## Run

**On the rover:**

```bash
source /opt/ros/humble/setup.bash && source ~/Rover_Dashboard/install/setup.bash && ros2 launch rover_dashboard rover.launch.py
```

This starts `rover_node` and `gps_reader` ([GNSS](#gnss); `gps:=false` leaves it out). With driving, source
`~/Rover_Motor_Driver/ros2_ws/install/setup.bash` before this workspace. Do **not** start rover_control's
`webcam_stream` or another camera node for the same camera: the rover's half opens the cameras itself, and a
camera can be open in one program only.

**On our rover's Jetson** one script starts everything the rover needs, each program with its own workspace
sourced: the bridge to the Teensy over Ethernet (`teensy_bridge` of the VYOMI project in `~/VYOMI`),
`rover_node` with the rover's own settings ([rover_settings.yaml](../../rover_settings.yaml)) and `gps_reader`:

```bash
~/Rover_Dashboard/start.sh
```

Ctrl-C stops all three. (The bridge then prints a Python traceback that ends in `rcl_shutdown already called`:
VYOMI's `motor_bridge.py` shuts ROS down a second time. It has stopped all the same.) To keep it running after
the SSH session ends, start it in `screen` and look at it later:

```bash
ssh rover@192.168.50.147 'screen -dmS rover bash -c "cd ~/Rover_Dashboard && ./start.sh 2>&1 | tee -i ~/rover_start.log"'
ssh -t rover@192.168.50.147 screen -r rover        # Ctrl-A then D leaves it running, Ctrl-C stops it
```

**The rover's half runs on the rover only.** Started on the base station as well, the two find each other over
the radio through ROS, each hears the other's topics and both would publish drive commands. The rover's half
notices it and says so (its log, and ROS 2 on OVERVIEW).

**On the base station** (`rover:=` is the rover's address; 192.168.50.147 is the default):

```bash
source /opt/ros/humble/setup.bash && source ~/Rover_Dashboard/install/setup.bash && ros2 launch rover_dashboard base.launch.py rover:=192.168.50.147
```

or the same without ROS:

```bash
cd ~/Rover_Dashboard/src/rover_dashboard && python3 -m rover_dashboard.base_server --rover 192.168.50.147
```

Then open **http://127.0.0.1:8080** in Chrome or Firefox on the base station (`open:=true` on the launch line
opens it). The page comes from the base station, so it loads whether or not the rover answers, and its header
says in words how the link stands.

Either half may be started first, stopped and started again: the base station keeps trying once a second.

**Both halves on one computer** (a bench, a simulation, a first try without the radio):

```bash
source /opt/ros/humble/setup.bash && source ~/Rover_Dashboard/install/setup.bash && ros2 launch rover_dashboard dashboard.launch.py
```

There is **no login**. Whoever reaches port 8080 of the base station can see the dashboard and, outside
AUTONOMOUS, drive the rover; whoever reaches port 5500 of the rover can do the same without the page. Keep both
on the rover's own network.

| Port | On | Protocol | What |
|---|---|---|---|
| 5500 | rover | TCP | the link: telemetry out, requests in (`link.port`) |
| 5501 | rover | TCP, HTTP | downloads: recordings, photos, ABEx and recon files (`link.port` + 1) |
| 5600 to 5605 | base station | UDP | video, one port per camera (`video_port:=` of the launch) |
| 8080 | base station | TCP, HTTP | the page and its WebSocket (`port:=`) |

A firewall on the base station has to let UDP 5600 to 5605 in (`sudo ufw allow 5600:5605/udp`); one on the rover
TCP 5500 and 5501.

## Nothing comes from the rover: where to look

Work down this list; each step says which part is at fault.

1. **The page's header.** `ROVER LINKED` or `NO ROVER LINK`, and under it a red line with the reason:
   - *no answer from 192.168.50.147*: the rover is off, the antenna link is down or the address is wrong.
     `ping 192.168.50.147`.
   - *the rover answers, but nothing listens on port 5500*: the rover's half is not running. Start it.
   - `BASE STATION PROGRAM NOT RUNNING`: the page lost `base_server` on this computer.
2. **The check tool**, on the base station, with `base_server` stopped if `--video` is used:

   ```bash
   source ~/Rover_Dashboard/install/setup.bash && ros2 run rover_dashboard link_check --rover 192.168.50.147 --streams all --video drive_video
   ```

   (without ROS: `cd ~/Rover_Dashboard/src/rover_dashboard && python3 -m rover_dashboard.link_check ...`). It
   connects, prints the rover's status (every camera with its state, every ROS topic with its state on the
   rover), counts what arrives of each stream, times a ping, receives the video and counts the pictures decoded.
   Each step ends in OK or FAILED with the reason.
3. **The rover's terminal.** Every ten seconds one line:
   `base station: 192.168.50.1:41234 (telemetry 310 kbit/s) | video: drive_video on (jetson, 1280 x 720 ...) | topics with messages: 9 of 11 | mode TELEOP`.
   `NO BASE STATION CONNECTED` there, with the base station running: the base station cannot reach port 5500
   (address, firewall).
4. **ROS 2 reads Error: `a second "rover_dashboard" node is on this ROS network`.** `rover.launch.py` (or
   `dashboard.launch.py`) also runs on the base station. Stop it there with Ctrl-C: on the base station only
   `base.launch.py` runs.
5. **A topic reads "no publisher"** (OVERVIEW, DIAGNOSTICS, or the check tool): the node that publishes it is
   not running on the rover, or publishes under another name. The dashboard starts no driver and no perception
   node; the topic names are in [config/rover.yaml](config/rover.yaml). On the rover: `ros2 topic list`.
6. **A camera shows no picture.** DIAGNOSTICS, panel VIDEO: one row per camera with its state on the rover and
   at the base station, and on a click the two GStreamer commands. The tile itself says the reason too:

   | The page says | Cause |
   |---|---|
   | `NO CAMERA on the rover` | no USB camera was left for this tile when the rover's half started (they are assigned then; plug in, start again), or `camera.<tile>: off` |
   | `FAILED on the rover: ... Device '/dev/video0' is busy` | another program has the camera open (rover_control's `webcam_stream`, a second rover_node, a viewer) |
   | `FAILED on the rover: ... not-negotiated` or `Internal data stream error` | the camera does not offer the size and rate asked for. Its modes: `v4l2-ctl -d /dev/video0 --list-formats-ext`; then `camera.size`, `camera.fps`, or `raw:/dev/video0` for a camera without JPEG |
   | `FAILED on the rover: no H.264 pipeline works ...` | every encoder was tried; the reasons are listed. `gst-inspect-1.0 x264enc` |
   | `WAITING on the rover: no picture yet on the topic ...` | a camera that comes from a ROS topic (the D455), and nothing publishes it |
   | `the rover sends this video to 192.168.50.1:5600, but nothing arrives on UDP port 5600` | a firewall on the base station, or the rover has no route to that address. If neither: the encoder runs and makes nothing (the rover cannot see that). Put `video.encoder: 'x264'` in the settings and start the rover's half again |

7. **The video alone, by hand**, without the dashboard. On the base station, then on the rover:

   ```bash
   cd ~/Rover_Dashboard/src/rover_dashboard && python3 -m rover_dashboard.gst receive 5600
   cd ~/Rover_Dashboard/src/rover_dashboard && python3 -m rover_dashboard.gst send 192.168.50.1 5600 /dev/video0
   ```

   The sender prints the pipeline it runs and tries the encoders in order; the receiver prints the pictures a
   second it decodes. Without a camera argument the sender uses a moving test picture.
   `python3 -m rover_dashboard.gst cameras` lists the cameras and encoders of a computer.
8. **No position on the map** (`NO GNSS`): DIAGNOSTICS, NODES, the line of `gps_reader` says which of no
   receiver, no data and no fix it is. See [GNSS](#gnss).
9. **The rover does not move**: DRIVE on TRAVERSAL says how the link to the Teensy stands. See
   [Driving](#driving-and-the-robot-arm).

## Video

Per camera that a browser looks at, the rover runs one `gst-launch-1.0`:

```
v4l2src (the camera's own JPEG pictures) ─ tee ─┬─ decode ─ scale ─ H.264 encoder ─ RTP ─ UDP to the base station
                                                └─ every JPEG, as the camera made it, to rover_node: PHOTO, RECORD, ABEx
```

and the base station one more: `UDP ─ RTP ─ H.264 decoder ─ JPEG ─ base_server ─ WebSocket ─ the page`. The
page draws JPEG pictures as before; they only travel between two programs of the base station.

| Setting | Default | Meaning |
|---|---|---|
| `camera.drive_video`, `camera.d455_video`, `camera.cam3` .. `camera.cam6` | `auto`, a topic, `auto` | where each tile's pictures come from: `auto` (the next USB camera that is not a RealSense), `/dev/video2` or better `/dev/v4l/by-id/...`, `raw:/dev/video2`, `topic:/some/image` (`sensor_msgs/Image`, or `CompressedImage` when the name ends in `/compressed`), `test`, `off` |
| `camera.size`, `camera.fps` | `1280x720`, 30 | what the USB cameras are asked for; `camera.cam3.size` for one camera |
| `video.encoder` | `auto` | `auto` tries what the computer has, in this order: `jetson` (hardware JPEG decoder and hardware encoder), `jetson-cpu-decode`, `x264` (software; a Jetson Orin Nano has no hardware encoder). Or name one |
| `video.keyframe_s` | 1.0 | a whole picture this often: after lost packets the picture is right again by then |
| `drive_video.height`, `drive_video.kbps`, `rate.drive_video` | 720, 1500, 30 | the drive camera as sent. On the page: TRAVERSAL, VIDEO / RATE / KBIT/S |
| `cameras.height`, `cameras.kbps`, `cameras.fps` | 480, 800, 15 | the other cameras, each. On the page: CAMERA |

A change of these from the page starts that camera's program again (about a second without picture).

On TRAVERSAL the picture covers the whole page (`PICTURE FILL`): where its shape differs from the window's, a
strip is cut off at its edges (top and bottom in a wide window; nothing on a 16:9 screen with F, the page's own
full screen). `PICTURE FIT` shows all of it, with black beside it. The choice stays in the browser.

How much to ask for: the bitrates add up, and the radio has to carry them with room to spare. The design report
gives 24 Mbit/s at 50 m and 14 Mbit/s at 100 m. One drive camera at 1.5 Mbit/s and five more at 0.8 are
5.5 Mbit/s; lower KBIT/S first when the picture breaks up at range.

A camera's program runs only while a browser looks at that camera, or while it is recorded. RECORD and PHOTO
keep the camera's **own** JPEG pictures at the camera's own size on the rover (`cameras.folder`), not the video
that crossed the radio.

Lost packets show as smears until the next whole picture (at most `video.keyframe_s`); the video does not stop
and does not fall behind.

## Telemetry

| Stream | Content | Most per second (`rate.<stream>`) |
|---|---|---|
| status | mode, settings, the state of every topic and component, every camera's state | 2, always sent |
| drive, manipulator | what the Teensy reports and the keys ask; the robot arm | 10 |
| poses, obstacles | the rover in the fixed frames; obstacles and no-go cells | 5 |
| objects, mapping, science, costmap, terrain_grid | object map and sightings; odometry and path; ABEx; costmaps | 2 |
| gps, cameras, diagnostics | GNSS; recordings and photos; `/diagnostics` and the rover's computer | 1 |
| detections, rgb, depth | pictures of the MAPPING page, as JPEG | 5 |
| map_grid, global_costmap, map_cloud | RTAB-Map's map and 3D map, Nav2's global costmap | 0.5, 0.5, 0.2; sent once per new map |
| photo, cloud | photographs of mission objects; a point cloud on request | |

The rover sends a stream only while a browser has it switched on (the pages do that themselves), and reads the
large topics (images, grids, clouds) only then.

On the link each frame is one item of one stream ([protocol.py](rover_dashboard/protocol.py)): an 18-byte
header, a JSON description, the payload. Requests go the other way as one JSON object per line. The base
station passes frames on unchanged, so the WebSocket carries the same frames.

**A slow link.** Before the rover builds a frame it waits until what it sent before has left
(`Link.wait_until_sent`). Measured on one computer with the link held to a rate (2026-12-22): with 190 kbit/s
wanted and 150 kbit/s allowed, the drive telemetry came 3.9 times a second instead of 9.8 and was 0.5 s old on
arrival; at 60 kbit/s, 0.7 times a second and 1.3 s old. Without that wait the same link delivered data 3.7 s
old and growing.

## GNSS

`gps_reader` (started by `rover.launch.py` and by the rover's `start.sh`) publishes `sensor_msgs/NavSatFix` on
`/gps/fix` (`gps_topic`), which the map of TRAVERSAL and ABEX and the ABEx records read. It only reads: nothing
is ever written to a receiver or changed on a radio. Two kinds of receiver:

- **a receiver on a serial port** (USB or the Jetson's UART). It reads the NMEA text nearly every receiver sends
  as it comes out of its box (u-blox NEO and ZED, Quectel, USB "GPS mice"): one fix is published for each GGA
  sentence, with or without a position.
- **the GPS inside a Ubiquiti airOS radio.** Our rover's GNSS receiver is the one in its Rocket Prism 5AC
  (192.168.50.185, airOS 8.7.11). The radio gives its position only to someone logged in to its web interface,
  so the reader logs in as a browser does (`/api/auth`), asks for the status once a second (`/status.cgi`) and
  takes its `gps` part ([airos.py](rover_dashboard/airos.py)). The login is kept on the rover in
  `~/.rover_radio_login`: one line, `username password`. That file is not in the repository. A **Read-Only
  Account** of the radio is enough for it (its airOS page: System, System Accounts) and safer in a file than
  the administrator's login. With `"fix": 0` the radio's numbers are not a measurement (airOS puts the place
  typed into its settings there) and no position is published.

| Setting | Default | Meaning |
|---|---|---|
| `gps.port` | `auto` | `auto`: the USB serial device that names itself a GNSS receiver (u-blox, GPS or GNSS in its name under `/dev/serial/by-id`). No other serial device is opened: opening the port of a microcontroller board can restart it. Or a path: `/dev/serial/by-id/...`, `/dev/ttyACM0`, `/dev/ttyTHS1` (the Jetson's UART). Or `airos://192.168.50.185`: the GPS inside that radio (our rover's `rover_settings.yaml` says so) |
| `gps.baud` | 0 | serial ports: 0 = found by trying the usual speeds until text with correct checksums arrives; else 4800 to 460800 |
| `gps.airos_login`, `gps.airos_period_s` | `~/.rover_radio_login`, 1.0 | the radio: the file with its login, and how often it is asked (s) |
| `gps.frame` | `gps` | frame of the fix |

What it publishes: status -1 (no fix), 0 (fix), 1 (SBAS or another differential fix), 2 (RTK fixed or float); the
altitude above the WGS 84 ellipsoid (GGA's height above sea level plus its geoid separation); the accuracy from
the receiver's own estimate if it sends GST sentences (covariance "diagonal known"), else HDOP times 4 m for a
plain fix (3 m with SBAS, 0.02 m RTK fixed), marked "approximated". The page shows which. The radio gives one
DOP and no estimate: its accuracy is always that approximation.

Its line on DIAGNOSTICS (NODES) and in its log, whenever it changes:

| It says | Meaning |
|---|---|
| `NO RECEIVER: the radio's login is not there: put one line, "username password" ...` | `gps.port` names the radio and `~/.rover_radio_login` does not exist yet. The reader finds the file without a restart |
| `NO RECEIVER: the radio 192.168.50.185 refuses the login (HTTP 403 ...)` | the name or the password in that file is not the radio's. It is tried again every 30 s |
| `NO RECEIVER: the radio 192.168.50.185 does not answer ...` | the radio is off, or the address is not its own |
| `NO RECEIVER: no USB serial device is connected ...` | nothing is plugged in. For a receiver wired to the UART, set `gps.port` and `gps.baud` |
| `NO RECEIVER: no serial device names itself a GNSS receiver. Those here: ...` | a USB-serial adapter (CP210x, CH340, FTDI, Prolific) has the adapter's name, not a receiver's: put its path in `gps.port` |
| `NO DATA: nothing readable from ... at ... baud` | the port is there and no NMEA comes: wrong port, the receiver is off, or it was set to send binary only |
| `NO FIX: no fix, 0 satellites` | the receiver runs and sees too few satellites: indoors, or the antenna is not connected |
| `FIX: fix, 11 satellites, HDOP 0.9, 28.613900 77.209000 (... at 9600 baud)` | working, a serial receiver |
| `FIX: 3D fix, 7 satellites, DOP 1.7, 28.613900 77.209000 (the radio 192.168.50.185)` | working, the radio |

What a receiver sends, printed, without publishing anything (a serial port, or the radio with the settings'
login file):

```bash
source ~/Rover_Dashboard/install/setup.bash && ros2 run rover_dashboard gps_reader --listen /dev/ttyACM0
source ~/Rover_Dashboard/install/setup.bash && ros2 run rover_dashboard gps_reader --listen airos://192.168.50.185 --config ~/Rover_Dashboard/rover_settings.yaml
```

**Read from the rover's radio on 2026-12-22.** Its `gps` part held `lat`, `lon`, `fix` (1), `sats` (5 to 7),
`dim` (3), `dop` (1.7 to 12.5), `alt`, `last_sync` and `time_sync_enabled`; the fix reached the map through the
base station. `dim` is read as the dimensions of the fix (2: no height is passed on); only 3 has been seen.

**Indoors that fix is not the rover's place.** The rover stood still on the bench. In 97 s the radio's position
went 126 m north and south (11 m east and west), at up to 15 m a second, while its DOP was 1.9 for most of the
time, which the page shows as ±8 m. A DOP says how the satellites stand in the sky, not how wrong the place is.
The map drew a track, a course and a speed for a rover that did not move, and nothing in the dashboard can tell
that from driving. Judge the fix under an open sky, which has not been done yet. The track is kept by
`rover_node`: starting the rover's half again clears it.

When another driver publishes the fix already, start the rover's half with `gps:=false` (`GPS=0 ./start.sh`).

## Mission mode

`TELEOP`, `RECON`, `AUTONOMOUS`. In **AUTONOMOUS** the rover acts on nothing a browser asks (rulebook 3.3.2):
driving, settings, records, stream switches and the mode itself are refused with "read-only: the rover is in
AUTONOMOUS mode"; video and telemetry go on. A stream that is off when AUTONOMOUS begins stays off, so switch on
the cameras that are needed before. A browser can enter AUTONOMOUS and cannot leave it. The way out is on the
rover:

```bash
source /opt/ros/humble/setup.bash && ros2 param set /rover_dashboard mode TELEOP
```

or the mission software publishes the mode on `/mission/mode`
([MissionMode](../rover_interfaces/msg/MissionMode.msg)).

Every request (but the pings) is written to the audit trail on the rover, one JSON object per line in
`audit.folder`, with who asked, what was decided and why. The drive keys are written once per change.

## Driving and the robot arm

Unchanged in what they do ([drive.py](rover_dashboard/drive.py), [manipulator.py](rover_dashboard/manipulator.py)):
TRAVERSAL and ABEX drive through rover_control's vehicle model on `/cmd_vel` and `/teensy/arm`; ARM publishes
`sensor_msgs/JointState` once `arm.joints` names the joints. What protects the rover on a radio link:

- **dead man**: the page repeats the keys it holds 10 times a second; none for `drive.hold_s` (0.5 s) stops the
  rover. A stalled link, a frozen tab or a closed laptop stop it.
- **the link breaks or the browser closes**: the rover is stopped and disarmed (tested: see below).
- **one driver** at a time; **never in AUTONOMOUS**.

The rover does not move: DRIVE on TRAVERSAL says how the link to the Teensy stands, in the words of
rover_control and of the bridge that reports it (`ros2 topic echo /teensy/status` on the rover: its `B` lines):

| DRIVE says | Meaning | Look at |
|---|---|---|
| `NO BRIDGE`, `BRIDGE NOT RUNNING` | nothing reports about the Teensy | the bridge's lines in the terminal of `start.sh` |
| `NOT CONNECTED`, `ETHERNET DOWN`, `192.168.50.136:184` | the bridge runs and cannot open that address | on the rover: `ping 192.168.50.136`. No answer: the Teensy is not on the network (its power, its cable and the lamps of its socket on the switch, its firmware). It answers and the bridge still says this: the Teensy listens on another port, see below |
| `NO HEARTBEAT`, `ETHERNET OPEN` | connected, and the Teensy sends nothing | the Teensy's firmware |
| `ONE-WAY LINK` | the Teensy sends its heartbeat and does not answer the bridge's | the same |
| `CONNECTED`, `ETHERNET UP` | working: R arms | |
| `LINK LOST`, `BRIDGE NOT ANSWERING` | the bridge was there and is gone | the terminal of `start.sh` |

(`USB SERIAL` in place of `ETHERNET` with a bridge that reaches the Teensy over USB.)

**The Teensy's port is 184, not 8888.** VYOMI's firmware declares `constexpr uint8_t TCP_PORT = 8888;`
(`~/VYOMI/teensy/src/main.cpp` on the Jetson). 8888 does not fit in eight bits: what is left of it is 184, and
that is where the Teensy listens. On 2026-12-22 it refused connections to 8888 and answered on 184 with its `T`
lines, so [start.sh](../../start.sh) gives the bridge 184. The cure is in the firmware (`uint16_t`, flashed
again); after it, `TEENSY_PORT=8888 ./start.sh`, or the old number back in `start.sh`.

## Settings

Everything the rover's half can be told is in [config/rover.yaml](config/rover.yaml), one name per line with its
meaning. To change something, write a file with only the lines that differ and start with it:

```bash
ros2 launch rover_dashboard rover.launch.py config:=/home/rover/mine.yaml
```

A misspelt name or a value that cannot be used stops the start with a sentence that names it. A few settings
can be changed from the page while the rover runs (CONTROLS; video size, bitrate and rate, the rates of the
streams, the MAPPING pictures); they last until the rover's half is started again.

The base station has only command-line arguments: `--rover`, `--rover-port`, `--port`, `--video-port`,
`--jpeg-quality`, `--web-root` (`python3 -m rover_dashboard.base_server --help`).

## The page

Nine pages (keys 1 to 9): OVERVIEW, TRAVERSAL, CAMERA, MAPPING, DIAGNOSTICS, CONTROLS, RADO, ABEX, ARM. The
frontend (React, Vite, TypeScript) is built into [web/](web/) and needs nothing from the internet. To change it,
Node.js 22 on the computer where it is built:

```bash
cd ~/Rover_Dashboard/src/rover_dashboard/frontend && npm ci && npm run check && npm test && npm run build
```

A new build is picked up by reloading the page.

## Code

| File | Runs on | What it holds |
|---|---|---|
| [rover_node.py](rover_dashboard/rover_node.py) | rover | the ROS node: subscriptions, timers, the link's server, what is done with each request |
| [rover_streams.py](rover_dashboard/rover_streams.py) | rover | what each telemetry stream is made from: one `build_<stream>` function each |
| [rover_video.py](rover_dashboard/rover_video.py) | rover | the cameras: when each one's GStreamer program is started, stopped, started again |
| [rover_files.py](rover_dashboard/rover_files.py) | rover | the file port: downloads as plain HTTP |
| [gps_reader.py](rover_dashboard/gps_reader.py), [nmea.py](rover_dashboard/nmea.py), [airos.py](rover_dashboard/airos.py) | rover | the GNSS receiver as `NavSatFix`: from a serial port (NMEA sentences as plain values) or from the GPS inside the rover's airOS radio |
| [values.py](rover_dashboard/values.py) | rover | ROS messages as plain values |
| [config.py](rover_dashboard/config.py) | rover | reading and checking `rover.yaml`; what a browser may set |
| [base_server.py](rover_dashboard/base_server.py) | base | the link's client, the WebSocket, the video receivers, the page |
| [gst.py](rover_dashboard/gst.py) | both | every GStreamer pipeline as text, and the class that runs one as a program |
| [protocol.py](rover_dashboard/protocol.py) | both | frames, the link's framing, requests |
| [link_check.py](rover_dashboard/link_check.py) | base | the check tool |
| cameras, command_gate, depth_picture, drive, encoders, gps, health, manipulator, panorama, recon_files, science, system_stats | rover | one feature each, without ROS: recordings, the mode's lock and the audit trail, the depth picture, driving, picture and grid coding, GNSS track, topic states, the arm, panoramas, recon files, ABEx records, CPU and temperatures |

Threads on the rover: the ROS thread (callbacks only put the newest message aside; timers); per base station one
thread that reads requests and one that builds and sends frames; per camera the threads that read its GStreamer
program. The base station runs in one thread (asyncio); GStreamer's pictures are handed over to it.

GStreamer always runs as a program of its own (`gst-launch-1.0`), never inside either half: a failing pipeline
stops one camera and nothing else, the command in the log can be pasted into a terminal, and GStreamer's
libraries are never loaded into a ROS 2 process.

## Tests

```bash
source /opt/ros/humble/setup.bash && source ~/Rover_Motor_Driver/ros2_ws/install/setup.bash && source ~/Rover_Dashboard/install/setup.bash && cd ~/Rover_Dashboard/src/rover_dashboard && python3 -m pytest test
cd ~/Rover_Dashboard/src/rover_dashboard/frontend && npm run check && npm test
```

Without rover_control's workspace the driving tests are skipped; without GStreamer the video tests are.
The tests of the rover's half start the real node on ROS domain 93 with every topic under `/test_rover`.

### What was tested (2026-12-22)

**On the rover's Jetson, over the antenna** (Jetson Orin NX, JetPack 6.2.3, at bench distance from the base
station; the link carried 94 Mbit/s of TCP from the Jetson to the laptop, ping 1.5 ms):

| Test | Result |
|---|---|
| The drive camera, a Brio 100 at 1920 x 1080 MJPG, 30 a second | sent with the Jetson's **hardware** pipeline (`jetson`: `nvv4l2decoder`, `nvvidconv`, `nvv4l2h264enc`) as 720p at 3 Mbit/s: **30.0 pictures a second** decoded on the laptop and drawn in Chrome on TRAVERSAL. The same at 1280 x 720 from the camera. The camera's pictures were counted, not looked at |
| Load on the Jetson meanwhile | 3 % of its 8 cores in all; `rover_node` 23 % of one core; the camera's GStreamer program 12 % of one core |
| The link of the dashboard | round trip of a ping through it 1.7 to 2.4 ms; telemetry 180 to 225 kbit/s; the rover's half stopped and started twice while a browser watched: the base station was linked again within a second or two of it being up, and the video came back |
| A second `rover_node` on the base station (started there by mistake) | found by the rover's half and said: ROS 2 Error with the reason |
| `gps_reader` with the GPS of the rover's radio (192.168.50.185) | without a login file it said which file to write and asked the radio nothing; when the file was written, the running reader logged in without a restart, and the fix was on the map through the base station and on DIAGNOSTICS: `FIX: 3D fix, 7 satellites, DOP 1.7 ... (the radio 192.168.50.185)`. How far that fix was from the truth indoors: [GNSS](#gnss). A fix came every 1.2 s, not every second: the wait did not count the time the radio takes to answer. Put right since, and not measured on the radio again |
| The link to the Teensy | the Teensy came onto the network at 22:04, refused port 8888 and answered on 184 ([Driving](#driving-and-the-robot-arm)). With that port the bridge reported `B OK`, 2 heartbeats a second, and the Teensy's `T DISARMED` lines came on `/teensy/status`. By the bridge's count a heartbeat took 349 ms there and back, where a ping takes 0.15 ms: not looked into. Nothing was armed |
| `gps_reader` with `gps.port: auto` | no serial receiver was connected: it said `NO RECEIVER`, in its log and on DIAGNOSTICS, and published nothing |

**On the laptop, rover and base station on one computer:**

| Test | Result |
|---|---|
| Python tests | **245 passed** with rover_control's workspace sourced, 231 and 14 skipped without (flake8 clean). Among them: the real node with this test as the base station (greeting, rates, requests, AUTONOMOUS and the way out, made-up odometry, maps and GNSS fixes, a camera looked at, PHOTO, RECORD, the file port, a silent base station, an encoder that fails at once given up for the next one, a second node of its name); the rover driven over the link and **stopped and disarmed when the link breaks**; the base station against a stand-in rover (link down, link back, stream switches, answers only to the browser that asked, downloads); one run of the real video chain on loopback; `gps_reader` against a pseudo-terminal that sends NMEA as a receiver does (fix, lost fix, silence, back), and against a stand-in for the radio's web interface (login, session ended, fix, no fix, no login file) |
| Frontend | **55 tests passed**, TypeScript check clean |
| Video on loopback, x264 | the laptop's own camera, 1280 x 720 MJPG at 30: **30 pictures a second** decoded at the far end at 1.5 Mbit/s; a test picture at 480p, 15 a second; a made-up `sensor_msgs/Image` topic (1280 x 720, 15 Hz) as the D455's: 14.7 a second |
| Video with packets dropped on purpose (a relay on the same computer) | 1 %, 3 % and 10 % of the packets lost: 30 pictures a second decoded each time, longest gap between two pictures 0.12 s |
| Telemetry with the link held to a rate | see [Telemetry](#telemetry) |
| In headless Chrome 154 | all nine pages opened: no error or warning in the console (MAPPING, RADO, ABEX and ARM with nothing to show: nothing published their topics); with the rover's half stopped, the header read `NO ROVER LINK` with the reason; a change of KBIT/S and VIDEO from the page took effect with a gap of 0.1 s in the test picture; R and W pressed on TRAVERSAL: 108 moving messages on `/cmd_vel` up to 0.82 m/s, zero after the key was let go, and "stopped and disarmed" in the rover's log when the page closed |
| Stopping and starting | no GStreamer program left behind after Ctrl-C or `kill -9` of either half; two Ctrl-C in a row still give a clean stop |

### Not tested

- **The rover has not been driven through this chain.** On 2026-12-22 the Teensy was off the network until
  22:04 (the page read `TEENSY LINK NOT CONNECTED` until then, as it should), and the bridge reached it only
  minutes before the base station left the network: DRIVE was not looked at on the page with the Teensy
  linked, nothing was armed, no wheel turned. Driving was tested on the laptop only, without a Teensy. The
  first time on the rover: wheels off the ground, as VYOMI's checklist says.
- **The GNSS under an open sky.** The radio's GPS was read indoors only, where its fix wandered over 126 m
  ([GNSS](#gnss)): how good the position is outdoors, and whether the track and the course then follow the
  rover, is not known. No serial receiver was read: for NMEA, `gps_reader` has only read a stand-in.
- At range. The antenna was tried at bench distance only. Loss and a slow link were made up on one computer.
- On the Jetson, the pipelines `jetson-cpu-decode` and `x264` (the hardware one worked, so they were not
  reached); the fall-back from a failing pipeline was tested with one made to fail, on the laptop.
- The delay from camera to screen was not measured.
- The real D455 through `topic:` (none was connected; its driver needs the large-message DDS profile it is
  normally started with), more than one real camera at once, a second base station at the same time (the video
  goes to one).
- MAPPING, RADO, ABEX and ARM were opened in a browser but had nothing to show: their streams are built by the
  same code as before, which the tests of the real node exercise only for odometry, the costmap and the map.
  The depth picture, the detections, the object map and the ABEx records did not cross the new link with real
  data.
- The Jetson's clock was a day and three hours behind (no time source reaches it in the field). The dashboard
  does not depend on it; the names of recordings and the audit trail carry the Jetson's time.

## What changed in 0.2.0

| Before | Now |
|---|---|
| One process on the rover (`dashboard_node`): ROS, the web server, the page | Two: `rover_node` on the rover, `base_server` on the base station |
| Camera pictures as JPEG inside the WebSocket, inside a 2 Mbit/s budget: a 720p camera came at one or two pictures a second | H.264 over UDP by GStreamer: 720p at 30 a second in 1.5 Mbit/s |
| The cameras came from ROS topics of other nodes (`webcam_stream`, rover_bringup's `cameras`) | The rover's half opens the USB cameras itself; a ROS topic is still possible (`topic:`) |
| A budget shared out by a scheduler (`hub.py`, `streams.py`: sources, outlets, token bucket, urgency, link guard) | Each stream at its rate, in a fixed order, and the sending waits for the link |
| 140 ROS parameters declared from a table (`params.py`) | One YAML file; `mode` is the only ROS parameter |
| The page asked the rover's web server for downloads | The base station fetches them from the rover's file port |
| `dashboard_check` | `link_check`, and `python3 -m rover_dashboard.gst` for the video alone |

The frames, the requests and the documents of the streams are the same, so the page changed little: its header
shows the link to the rover, TRAVERSAL and CAMERA have a KBIT/S choice, DIAGNOSTICS a VIDEO panel.
