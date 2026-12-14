# rover_dashboard

The mission dashboard: a web page served by the rover and opened in a browser on the base station. It shows
what the perception software sees (system overview, D455, terrain, map and costmaps, diagnostics, recon results), lets
the operator switch streams and a few thresholds, and exports the recon results. Phase 7 of the perception
project. Two pages added on 2026-12-08 at the team's request go beyond that: **TRAVERSAL** drives the rover
from the browser over the drive camera's video, with the read-outs of rover_control's dashboard and a GNSS
map ([Driving from the dashboard](#driving-from-the-dashboard)); **ABEX** keeps the records of the
Astrobiology Expedition, rulebook 3.2 ([ABEx records](#abex-records)). Since 2026-12-11 a ninth page, **ARM**,
moves the robot arm joint by joint once the arm is set up ([The ARM page](#the-arm-page-the-robot-arm)).

Changed on 2026-12-09, also at the team's request: the **CAMERA** page shows six cameras, each with EXPAND,
RECORD and PHOTO only ([The CAMERA page](#the-camera-page-six-cameras)), and what it showed before went to
the FUSION page (to MAPPING on 2026-12-10); TRAVERSAL is the second page; the overview has a MODE viewer (MANUAL or AUTONOMOUS); the launch
files open the page in a window of its own, maximised with its title bar, which Ctrl-C in the launch's
terminal closes; any page can be opened in a window of its own
([Windows and full screen](#windows-and-full-screen)).

Changed on 2026-12-10, at the team's request: the rover has **no lidar** any more and perceives with the
D455 alone. The LIDAR and FUSION pages went, and with them the scan and the fused obstacles. In their place
**MAPPING** shows RTAB-Map's map, 3D map, path and odometry, Nav2's local and global costmaps and the depth
camera's terrain ([The MAPPING page](#the-mapping-page)). RECON is now **RADO**, and the two mission timers
moved there from the overview. A section opened in a new tab or window shows that section alone, and EXIT
asks "Are you sure you want to exit?" first ([Windows and full screen](#windows-and-full-screen)).

One process on the rover, in two halves:

- the **ROS half** (`rclpy`) subscribes to the perception topics and reads TF and `/diagnostics`. It
  publishes its own status on `/diagnostics`, and, only while a browser drives from TRAVERSAL or ABEX and
  never in AUTONOMOUS, `geometry_msgs/Twist` on `/cmd_vel` and `std_msgs/Bool` on `/teensy/arm`. It writes
  the ABEx records and the CAMERA page's recordings and photos to disk;
- the **web half** (FastAPI, uvicorn) serves the built frontend as static files, one WebSocket, and the
  downloads: recon files, ABEx records, recordings and photos.

Only HTTP and one WebSocket cross the radio link; no ROS or DDS traffic does. The frontend (React, Vite,
TypeScript) is built into [web/](web/) and needs nothing from the internet: no CDN script, no web font, no
map tiles. No perception node knows the dashboard exists.

> **State on 2026-12-05.** FastAPI and uvicorn are installed on the laptop and the dashboard runs as it
> ships. It was tested with headless Chrome and the check tool, in simulation and on the real lidar and D455.
> See [Test results](#test-results). Not tested at all: a second computer, the real radio link, the Jetson.
>
> **2026-12-08.** TRAVERSAL and ABEX were tested with the drive camera node on the laptop's own camera and a
> simulated Teensy (`sim_teensy` of Rover_Motor_Driver), in a headless browser. Never with the real Teensy
> and motors, the Brio 100, a GNSS receiver or the science kit ([results](#traversal-and-abex-2026-12-08)).
>
> **2026-12-09.** The CAMERA page was tested with one real camera, the laptop's own as the drive camera, and
> with a preview that fed six made-up pictures straight into the web server. Never with six real cameras,
> with the D455 on that page or on the Jetson ([results](#camera-page-windows-and-mode-2026-12-09)). The
> dashboard's window was never opened on a desktop: Chrome ran headless with the launch's own command, and
> Ctrl-C typed into the launch's terminal closed it ([results](#window-close-and-ctrl-c-2026-12-09)).
>
> **2026-12-10.** MAPPING, RADO, the section windows and EXIT were tested in simulation with a headless
> browser. RTAB-Map is not installed and no costmap node runs, so **no map, 3D map, path or costmap has been
> shown from the real programs**: those parts were tested with made-up messages inside a unit test only
> ([results](#mapping-rado-sections-and-exit-2026-12-10)).

## Install

Three apt packages for the web half, on the laptop and later on the Jetson (system Python, no pip):

```bash
sudo apt install python3-fastapi python3-uvicorn python3-wsproto
```

On Ubuntu 22.04 this brings FastAPI 0.63, uvicorn 0.15, Starlette 0.18 and wsproto 1.0. `python3-psutil`,
`python3-opencv` and `python3-numpy` are already there.

wsproto carries the WebSocket. `python3-websockets` is not needed and not used: Ubuntu 22.04 offers its
version 9.1, which does not work with the same Ubuntu's Python 3.10, and uvicorn would pick it if left to
choose. The backend tells uvicorn to use wsproto, so it does no harm if `python3-websockets` is installed.

## Build

```bash
cd ~/rover_ws && source /opt/ros/humble/setup.bash && colcon build --symlink-install --packages-select rover_interfaces rover_dashboard rover_bringup
```

The built frontend lies in [web/](web/) in the source tree, so the Jetson needs no Node.js. To change the
frontend, Node.js 22 is needed on the computer where it is built (not on the rover):

```bash
cd ~/rover_ws/src/rover_dashboard/frontend && npm install          # once: 97 packages, 71 MB, from the npm registry
cd ~/rover_ws/src/rover_dashboard/frontend && npm run check        # type check and the frontend's tests
cd ~/rover_ws/src/rover_dashboard/frontend && npm run build        # writes ../web
```

A new build is picked up by reloading the page: the backend tells the browser not to keep old copies.

## Run

On the rover:

```bash
source /opt/ros/humble/setup.bash && source ~/rover_ws/install/setup.bash && ros2 launch rover_bringup dashboard.launch.py
```

On the base station, open `http://<rover-ip>:8080` in a browser (Chrome or Firefox); on the computer that
runs the dashboard itself, `http://127.0.0.1:8080`. **The dashboard is a web page: starting it opens no
window.** The terminal says where to open it.

Arguments of the launch file (each one optional; without it the value of
[config/dashboard.yaml](config/dashboard.yaml) stands): `port:=8090`, `mode:=RECON`,
`budget_bps:=1000000`, `picture_rate_hz:=15` (the cap of the rgb, depth and detections streams),
`title:=VYOMI`, `use_sim_time:=true`, `params_file:=/path/to.yaml`.

The dashboard starts no driver and no perception node. What does not run is shown as Disconnected.

For a look with the D455 on a table, one command starts the camera driver, the processing nodes, the USB
cameras and the dashboard together, and opens the page in a window of its own
(bench.launch.py); mapping, costmaps, object map and localisation
stay Disconnected there, which is right on a table. The browser is on the same computer there, not behind a radio
link, so the bench gives the dashboard 200 Mbit/s instead of 2 and the D455's pictures up to 15 a second
instead of 5 (`budget_bps:=2000000 picture_rate_hz:=5` for the rover's own). `cameras:=false` leaves the USB
cameras alone, `fullscreen:=true` starts the window on the whole screen, `browser:=false` opens nothing:

```bash
source /opt/ros/humble/setup.bash && source ~/rover_ws/install/setup.bash && ros2 launch rover_bringup bench.launch.py
```

For driving (TRAVERSAL and ABEX): the USB cameras, rover_control's Teensy bridge and the dashboard in one
terminal, and the page opened at TRAVERSAL in a window of its own
(traversal.launch.py). rover_control is in the
Rover_Motor_Driver workspace, which has to be sourced as well:

```bash
source /opt/ros/humble/setup.bash && source ~/Rover_Motor_Driver/ros2_ws/install/setup.bash && source ~/rover_ws/install/setup.bash && ros2 launch rover_bringup traversal.launch.py
```

Its arguments: `teensy_port:=/dev/ttyACM0`; `bridge:=false` when rover_control's `hardware.launch.py`
runs the bridge already; `camera_device:=Brio` for the drive camera (`auto`, the default, takes the first
camera that is not a RealSense); `more_cameras:=false` for the drive camera alone (by default every other
USB camera that is not a RealSense goes to the tiles 3 to 6 of the CAMERA page); `camera_width`,
`camera_height`, `camera_fps` (1920, 1080, 30, for every camera); `camera_steady_rate:=true`
(the USB cameras); `budget_bps` (200 Mbit/s there: a
browser on the same computer or on a cable); `port`, `mode`, `browser:=false`, `fullscreen:=true`,
`camera:=false` (no camera at all), `dashboard:=false`.

Each `ros2 launch` line holds its terminal until Ctrl-C, and Ctrl-C there stops everything the line
started, the dashboard's window included. Lines pasted together into one terminal run one after the other,
not side by side.

There is **no login**. Whoever reaches the port can see the dashboard and, outside AUTONOMOUS, change the
few settings it offers and **drive the rover** from TRAVERSAL and ABEX. Keep it on the rover's own radio
network.

## Pages

Keys 1 to 9 switch the page in the order of the tabs, except on TRAVERSAL, ABEX and ARM, where the digits set
the speed level (of the drive as in rover_control's dashboard, of the robot arm on ARM; click a tab to leave
those). The address names the page
(`.../#traversal`), so a link can open a given page; the small button beside each tab opens that page in a
window of its own ([Windows and full screen](#windows-and-full-screen)). The header always shows the
connection, the mission mode, the WebSocket round-trip time, what is arriving in this browser (bit/s), what
the rover sends against its budget, FULL SCREEN, and in a window of its own EXIT. A section opened alone
has a slimmer header: the title, the section's name, the connection, the mode, FULL SCREEN and EXIT.

| Page | What it shows |
|---|---|
| 1 Overview | MODE, first in the side column: MANUAL or AUTONOMOUS in large letters, the mode itself (TELEOP, RECON, AUTONOMOUS), who set it and for how long ([Mission mode](#mission-mode-and-command-lock)). A large camera picture with the detections drawn in; closest obstacle, mission objects, sightings, no-go cells; state of perception, D455, terrain, detection, mapping, costmaps, object map, localisation and ROS 2; every watched topic with rate and age of its last message; the link. (The mission timers moved to RADO on 2026-12-10.) |
| 2 Traversal | The drive camera as large as the page (F: the whole screen), up to 1920 x 1080 at 30 pictures a second. Over its right side the read-outs of rover_control's dashboard: Teensy link, the four motors with output and target, drive output, the keys' command, arming, speed level, uptime, age of the last motor command, keyboard, which browser drives. Over its lower left the [GNSS map](#gnss-map) (M: small, large, off). Video size and rate |
| 3 Camera | Six cameras, three by two: the drive camera, the D455's colour camera and four more USB cameras, each as large as the camera makes it (1920 x 1080 for the USB cameras). Each tile has three buttons and no more: EXPAND, RECORD, PHOTO. Below the tiles, the recordings and photos kept on the rover, to download. See [The CAMERA page](#the-camera-page-six-cameras) |
| 4 Mapping | Five views. MAP: from above, RTAB-Map's map, the global and the local costmap, the terrain grid, the depth camera's obstacles (drops dashed), no-go cells, the path, mission objects and delivery markers, each a layer; ROVER UP or MAP UP; 3 to 100 m. 3D MAP: RTAB-Map's 3D map coloured by height, dragged to turn. DEPTH: [the depth picture](#the-depth-picture). CLOUD: one point cloud on request. DETECTIONS: the annotated picture. Beside them: odometry, position, speed, the map's size and known area, the path, the 3D map; the costmaps; the terrain (closest obstacle, raised and drops, cells too high, too steep or too rough, no-go cells, the D455's rates); the switches of the rover's streams; the detections; the terrain grid. See [The MAPPING page](#the-mapping-page) |
| 5 Diagnostics | Per topic: publishers, rate, expected rate, age, latency, message count. Transforms the system needs and their age. Per stream: what this browser gets and what was held back. CPU, RAM, swap, GPU, temperatures, the backend's own load. Every node's `/diagnostics` with its values (dropped and invalid counts, synchronisation) on a click. Audit trail counters |
| 6 Controls | Mission mode; which streams the rover sends to this browser; budget, picture height and quality, rate cap of each stream; the detector's lowest score and annotated-picture rate; the answers to what this browser asked |
| 7 RADO | Called RECON until 2026-12-10. The mission timers, RECON 10 minutes and DELIVERY 15 minutes, each with START and RESET (moved here from the overview). One card per mission object: best photograph, class, confidence, latitude and longitude and where they come from, number of sightings, place in the map. CSV and ZIP export of a run |
| 8 ABEx | Drive camera with one line of drive read-outs, the GNSS map with the sites, the science kit's readings with a one-minute graph each, the sites (position, readings, close-up photos, panoramas stitched on the rover, a note), a checklist against rulebook 3.2, the expedition's ZIP. See [ABEx records](#abex-records) |
| 9 Arm | Since 2026-12-11: the robot arm. A camera of the operator's choice beside the joints; each joint moves while its key or button is held, at one of five speed levels, after ENABLE. Not set up until the arm's joints are named on the rover: then the page says what is missing and nothing is sent ([The ARM page](#the-arm-page-the-robot-arm)) |

States follow from rate and age: **Connected**; **Warning** below 80 % of the expected rate or when a node
reports WARN; **Error** when a topic has a publisher but no message, the last message is older than 1 s (or
three periods), or a node reports ERROR; **Disconnected** without a publisher or after 5 s of nothing.

Positions in the top-down views are placed through TF only. A layer whose frame TF cannot connect to the
rover is left out, and the view says which one and why; nothing is drawn at a guessed place. Without
`base_link` in TF (sensors on a bench) MAPPING's MAP view leaves out what it cannot place and says why; its
TERRAIN GRID panel works in the camera's own frame.

View switches (layers, range, which picture is shown, the page) stay in the browser and are remembered
there. The mission timers (on RADO) also live in the browser only: they survive a reload, but another browser has its
own.

## Windows and full screen

**What the launch files open** (bench and traversal, with
browser.py): with Chrome, Chromium, Edge or Brave installed, the
page opens in a window of its own, without tabs or address bar, **maximised and with its title bar**:
minimise, maximise and close are where every window has them. That window is a browser of its own, with its
own profile folder (`~/.cache/rover_dashboard/browser`): the switches that make such a window (`--app`,
`--start-maximized`) only take effect when a browser starts, and a browser that runs already, with your own
tabs, ignores them. Nothing of your own browser profile is read or changed. `fullscreen:=true` starts the
window on the whole screen instead; it then has no title bar, and only F11 takes it out of that full screen.
Without such a browser the page opens in the default browser as a tab; `browser:=false` opens nothing.
`dashboard.launch.py` opens no window: the dashboard on the rover is opened from the base station.

**Closing and minimising:**

- **Ctrl-C in the launch's terminal closes the window** with everything else the launch started: the launch
  starts that browser itself, so the terminal's Ctrl-C reaches it. Chrome's own messages (graphics, fonts,
  D-Bus) go to files of their own in the launch's log folder (`~/.ros/log/<the launch>/dashboard_window-*`),
  not to the terminal.
- **EXIT** in the header, in a window of its own (the launch's, one opened from the page, or a section opened
  alone): it asks **"Are you sure you want to exit?"** in a box in the middle of the window, with YES and NO.
  NO has the focus, so Enter or Space keep the window; Esc and a click beside the box are NO as well. YES
  closes the window. Keys are not taken from the page while the box is open: a drive key let go still reaches
  the drive. Closing the window stops nothing on the rover; Ctrl-C in the terminal does. A browser lets a
  page close only a window that a page opened or one that has shown nothing else; should it refuse, the box
  says so: Ctrl+W closes a tab, Alt+F4 a window. The whole dashboard in an ordinary browser tab has no EXIT:
  it has the browser's own close. (Until 2026-12-10 the button was CLOSE, which asked by changing to CLICK
  AGAIN TO CLOSE for 3 s.)
- **Minimise:** the title bar's minimise button, or Super+H. A web page cannot minimise its window. In full
  screen there is no title bar: leave full screen first (Esc or LEAVE FULL SCREEN; F11 in a window started
  with `fullscreen:=true`).
- **A dashboard window from an earlier start that is still open** holds the profile folder. A new start then
  hands the page to that window, which the new launch did not start, so its Ctrl-C cannot close it. The launch
  says so: `A DASHBOARD WINDOW FROM AN EARLIER START IS STILL OPEN (process N)`. Close that window (Alt+F4)
  and start again.

**How it was until this change** (seen on 2026-12-09): the window started full screen as a browser window,
which has no title bar, and a web page cannot leave a full screen the browser was started in, only F11 can.
The launch also started it apart from itself, so Ctrl-C left it open. Before that, the launch files handed
the address to `xdg-open`, and a browser that ran already opened it as one more tab.

In the page:

- **FULL SCREEN** in the header puts the dashboard on the whole screen (Esc or LEAVE FULL SCREEN leaves it);
  a page may do that because the button is clicked. F11 does the same for the window. In a window started
  with `fullscreen:=true` the header says F11 LEAVES FULL SCREEN instead. On TRAVERSAL, F puts that page
  alone on the whole screen.
- **A page in a window of its own:** the small button beside each tab opens that page in a new window, one
  window per page: pressing the button again uses that window again. Such a window has EXIT as well. The
  tabs are links to their section alone (`.../?view=section#traversal`): Shift-click or "Open link in new
  window" opens that section in a new window, Ctrl-click or a middle click in a new tab, **without the other
  sections**: no tabs, the slim header, and the number keys do not change the section. (Until 2026-12-10 such
  a tab opened the whole dashboard again.) The old addresses still work: `#recon` opens RADO, `#fusion` and
  `#lidar` MAPPING. Each window is a connection of its own: it switches its own
  streams on and off, and all windows share the one budget.

The dock: Ubuntu's dock stayed over the left edge of the window that started full screen (seen on
2026-12-09; the dock is set to stay visible, `dock-fixed` true). A maximised window should lie beside such a
dock, as other maximised windows do; that was not seen on the desktop, and neither was whether the dock
leaves the page's full screen alone. The dock belongs to the desktop, and a web page has no say over it.
Ubuntu's Settings, Appearance, "Auto-hide the Dock" should free that edge (not tried).

## The MAPPING page

Since 2026-12-10 the rover has no lidar and perceives with the D455 alone. MAPPING took the place of the
LIDAR and FUSION pages. It shows what is known of the ground around the rover, from these programs:

| Part | Made by | Topic (parameter) |
|---|---|---|
| Odometry: tracking or lost, its rate, position, speed and turn | RTAB-Map's visual odometry from the D455 (`rgbd_odometry`; lost odometry comes with a covariance of 9999) | `/odom` (`odometry_topic`) |
| The map: an occupancy grid for navigation (occupied, free, unknown), its size, the known and the occupied area | RTAB-Map | `/map` (`map_topic`) |
| The path of the rover in the map | RTAB-Map | `/rtabmap/mapPath` (`map_path_topic`) |
| The 3D map, coloured by height, turned with the mouse | RTAB-Map | `/rtabmap/cloud_map` (`map_cloud_topic`) |
| The local costmap: a rolling window around the rover, in `odom` | Nav2's costmap node `local_costmap` | `/local_costmap/costmap` (`local_costmap_topic`) |
| The global costmap: the whole map, in `map` | Nav2's costmap node `global_costmap` | `/global_costmap/costmap` (`global_costmap_topic`) |
| Terrain: steps too high, ground too steep or too rough, drops; the no-go cells | rover_depth_camera, rover_object_detection | as before |

Since 2026-12-11 rover_bringup's `mapping.launch.py` starts the first six
(Mapping); the page has shown them from the
simulation ([test](#mapping-with-rtab-map-and-the-costmaps-running-2026-12-11)) and, on 2026-12-11, from the
real D455 standing on a table ([test](#map-view-arm-page-depth-picture-and-look-2026-12-11)); not yet from a
camera that moves or sits on the rover.
While a part does not run, the page says "not published" with the topic it waits for, and draws nothing in
its place.

The MAP view is drawn as a map (since 2026-12-11; before, it had range rings around the rover, which read as
a lidar's scope): a metre grid that lies in the map's frame, so it stays on the ground while the rover moves,
a scale bar, a cross where the map began, and the rover's mark. Drag moves the view, the wheel zooms (1 to
200 m; RANGE has the round steps from 3 to 100 m), a double click goes back to the rover. The map is bright
where occupied, a solid dark teal where free, and the page's own colour where nothing was seen. The costmaps
lie over it as a tint, red where the rover would touch an obstacle (costs 99 and 100) and orange, fading out,
in the margin around it, and the map's occupied cells are drawn once more on top, so walls stay sharp: in a
room, the margin of a rover 1.35 m long covers nearly all free ground, and a solid red hid the map. Each
layer can be switched off and the choice stays in the browser. ROVER UP turns the view so that ahead is up;
MAP UP so that the x axis of `map` (or, without a map, of `odom`) is up, and the rover's mark turns instead.

What the page says instead of drawing nothing:

| When | The page shows |
|---|---|
| RTAB-Map does not run (no odometry, nobody publishes the map or the 3D map) and no costmap or terrain grid has come | a card over the map: NO MAP YET, what makes the map, and the two commands that start it (`bench.launch.py` for a camera on a table, `mapping.launch.py` on the rover). The dashboard alone starts no camera and no mapping |
| RTAB-Map runs and its map has not arrived yet | "RTAB-Map runs: waiting for its map" |
| The map has one place | a line above the map: this is a single view from where mapping started; the map grows and gets cleaned as the camera moves |
| The odometry is lost | a red line above the map with how long, and what to do: point the camera back at a place it has seen, move slower |

The 3D MAP view is seen from above and behind; drag turns it, the wheel zooms, a double click gives the first
view. Near points cover far ones and far ones are darker, each point is drawn as large as a cell of the map,
a metre grid lies on the floor of the map's box, and a bar gives the heights of the colours. The DEPTH view
has two switches of its own: DETAIL (HALF: the picture from every 2 x 2 pixels, FULL: from every pixel,
`depth.decimation` 2 or 1) and SPECKLE FILTER (`depth.speckle_px` 20 or 0), see
[The depth picture](#the-depth-picture).

The maps travel slowly and only while they are looked at: the map and the global costmap as PNG pictures
at most every 2 s (`rate.map_grid`, `rate.global_costmap` 0.5), with at most
`mapping.max_cells` (800) cells a side; a larger map goes coarser, each cell the highest cost of its block, so
that no obstacle is lost, and the page says by how much. The 3D map comes at most every 5 s
(`rate.map_cloud` 0.2), thinned to `mapping.cloud_points` (20 000) points. A 20 000-point 3D map is about
120 kB, so on the radio link look at it now and then, not all the time.

## The CAMERA page: six cameras

Since 2026-12-11 a bar above the tiles, PICTURES SENT, sets the height at which all six cameras' pictures
are sent: 1080p, 720p or 480p (`cameras.height` and `drive_video.height` together; TRAVERSAL's own VIDEO
switch still sets the drive camera's alone, and the bar says so when the two differ). A taller picture is
shrunk on the rover, which is what saves the link; a camera that takes smaller pictures is sent as it is
(nothing is enlarged), and the cameras themselves, the recordings and the photos keep their own size. Not in
AUTONOMOUS.

| Tile | Camera | Topic (parameter) | Picture |
|---|---|---|---|
| 1 DRIVE CAMERA | the drive camera (the Brio 100 on the rover) | `/webcam/image_raw/compressed` (`drive_video_topic`) | the camera's own JPEG, 1920 x 1080 at 30 a second |
| 2 D455 COLOUR | the D455's colour camera, from its driver | `/camera/camera/color/image_raw` (`colour_topic`) | raw, made into JPEG on the rover: 1280 x 720 at 15 a second as d455.yaml starts it |
| 3 to 6 CAMERA 3 .. 6 | further USB cameras, from rover_bringup's `cameras` node | `/cameras/cam3/image_raw/compressed` .. `cam6` (`cam3_topic` .. `cam6_topic`) | the camera's own JPEG, 1920 x 1080 at 30 a second when the camera can |

**Size.** Every picture goes to the browser as large as the camera makes it, up to 1080 lines
(`cameras.height`; the drive camera's is `drive_video.height`, as on TRAVERSAL). A camera's own JPEG passes
through unchanged; the D455's raw pictures are encoded on the rover at `cameras.quality`. The D455's colour
camera cannot give 1920 x 1080: its largest picture is 1280 x 800. Changing its 1280 x 720 at 15 a second
in `d455.yaml` would change the picture the detector works on, so it is left as it is until the team
decides.

**A tile with no picture** says why: the D455 tile says what the dashboard knows of the camera (for
instance that its colour picture is not published); tile 1 asks whether the cameras node runs; tiles 3 to 6
wait for a camera ("the cameras node gives CAMERA 3 to the next USB camera it finds"). The tile's head names
the camera that feeds it, from the cameras node's `/diagnostics`.

Each tile has three buttons and no more:

- **EXPAND**: that camera alone on the page, the other five switched off for this browser so that it has
  the link to itself. BACK or Esc: all six again, switched on again.
- **RECORD / STOP**: records on the rover. Every picture of the camera that arrives goes into an AVI file of
  motion JPEG in `cameras.folder` (`~/rover_ws/recordings`), as the camera made it: nothing is decoded or
  encoded again (the D455's raw pictures are encoded once, at `cameras.record_quality`). AVI, because every
  player opens it (VLC, mpv, ffplay, Windows' own) and the rover needs no library to write it. While it
  records, the tile shows REC with the time and size. STOP answers with the file, duration, number of
  pictures and size. A recording goes on when the page is left or the browser closed (its camera stays
  subscribed); it ends with STOP, when the dashboard stops, or when the disk runs low.
- **PHOTO**: the camera's newest picture, at most 1 s old, kept on the rover as a JPEG in the same folder;
  a copy downloads into the browser at once.

Below the tiles, ON THE ROVER: the folder, the number and size of the files there, the free disk, and the
newest files as download links. A file still being recorded is shown but cannot be downloaded.

Names, in UTC: `drive_20261209_101530_007Z.avi`, `photo_cam3_20261209_101602_118Z.jpg`.

| Recording | |
|---|---|
| A file grows past 1 GiB | it is closed and the next one begun (`_2`, `_3` ...): some players read no further in this kind of AVI |
| The dashboard is killed while recording | the file's header is rewritten every 2 s with what it holds, so the file plays without its index, up to the last pictures written |
| The disk is slower than the camera | a thread of its own writes; it keeps up to 64 MB of pictures waiting and then drops the oldest, counted and shown on the tile. The ROS callbacks are never held up |
| The disk is nearly full | below `cameras.min_free_gb` (2 GB) a recording does not start, and one under way stops by itself; the tile says so |
| The camera's rate changes | an AVI has one frame rate: the mean rate of the recording is written, so where the camera slowed down the video plays a little fast |

Downloads: `GET /api/cameras/file?name=<file>` gives a recording or a photo of that folder and nothing else
(the name must be one of the patterns above), refuses a file still being recorded, is paced by
`export.share` of the budget and is written to the audit trail, like the other downloads.

**AUTONOMOUS.** The rover takes no request then (rulebook 3.3.2), so RECORD and STOP are disabled; a
recording started before goes on. PHOTO still works, but in the browser alone: it saves the picture the tile
shows, as large as it arrived (`photo_drive_<UTC>_browser.jpg` among the browser's downloads), and asks
nothing of the rover. EXPAND only changes the page: it switches no stream off. A browser opened while the
rover is in AUTONOMOUS gets the streams of `streams.on_at_start` and can switch on no other, so it shows no
camera ([Mission mode](#mission-mode-and-command-lock)).

**Bandwidth.** One 1920 x 1080 camera at 30 pictures a second is about 40 Mbit/s (laptop camera: 155 to
186 kB a picture, 38 to 43 Mbit/s, depending on the scene). All six tiles at once may want more than the
200 Mbit/s the launch files give the dashboard: the budget then shares it out and every tile comes a little
slower. On this computer or a cable, `budget_bps:=300000000` lets them all through. Over the rover's
radio (2 Mbit/s) not even one fits at full size, and the budget sends each picture less often: there,
EXPAND one camera and make its pictures smaller, with `cameras.height` (controls page or `ros2 param set`)
or, for the drive camera, TRAVERSAL's VIDEO. Shrinking costs the rover's CPU.

**USB.** Several 1080p cameras on one USB 2 controller may not all deliver: the controller reserves bandwidth
for each camera, and a camera that gets none gives no picture. Plug them into different controllers, or use
smaller pictures (the cameras node).

## Driving from the dashboard

**This changes a rule of the brief at the team's request.** The brief said "Controls never start or stop
hardware drivers and never touch motors". The TRAVERSAL and ABEX pages now drive: the dashboard publishes
`/cmd_vel` and `/teensy/arm` while a browser drives. It still starts and stops no driver: the Teensy bridge
is rover_control's own, started by the launch file or by `hardware.launch.py`.

[drive.py](rover_dashboard/drive.py) drives the way rover_control's Qt dashboard does, with its own code:
the vehicle model (`vehicle.py` with `drive_limits.py`: speeds, ramps, turn limits), the parser of the
Teensy's status lines (`teensy_link.py`) and the read-outs (`dashboard/model.py`). Same keys, same speeds,
same words. Without rover_control (its workspace not sourced) the pages say "CANNOT DRIVE" and why, and
show video and map only.

| Key | Does |
|---|---|
| W A S D or the arrows | drive; read by their place on the keyboard, so the keyboard layout does not matter |
| Shift | full power |
| R | arm or disarm |
| Space | disarm |
| Q / E, 1 to 5 | speed level down / up, or a given level (level n = n / 5 of full speed) |
| F | the TRAVERSAL page on the whole screen |
| M | map small, large, off |

A browser at the end of a radio link is not a keyboard on the rover. What is added for that:

- **one driver**: keys from a second browser are refused while the first one's are fresh ("keys refused:
  another browser drives");
- **dead man**: the page repeats the keys it holds 10 times a second. When none have come for `drive.hold_s`
  (0.5 s), the rover is stopped at once instead of rolling out: a stalled link, a frozen tab or a closed
  laptop stop it;
- **going away**: when the browser that drove or armed last goes away (closed, or not heard for 10 s), the
  rover is stopped and disarmed, as closing rover_control's dashboard does. The page itself lets go of all
  keys when it loses the keyboard (another window, another tab, another page);
- **quiet**: `/cmd_vel` is published only while the rover is driven or still moving, then five stops, then
  nothing, so that another program may drive when nobody drives here;
- **AUTONOMOUS**: no key, arming, disarming or speed request is taken (rulebook 3.3.2: in autonomous mode
  the team "may monitor video and telemetry information sent from the rover but may not transmit any
  commands"). Entering AUTONOMOUS stops a drive that is under way and leaves the arming as it is. The stop
  in AUTONOMOUS is the runners' kill switch.

Do not run rover_control's own dashboard at the same time: both drive on `/cmd_vel`, and both nodes are
called `rover_dashboard`.

The key reports are in the [audit trail](#audit-trail) once per change, with the number of identical
reports before it (`"repeats"`): ten lines a second of the same keys would bury everything else.

### The video

The drive camera comes from rover_bringup's `cameras` node,
which the launch files start (or its `drive_camera` node
for that camera alone): the camera's own JPEG pictures on `/webcam/image_raw/compressed` (the topic
rover_control's `webcam_stream` uses), without decoding them. The dashboard passes them on unchanged when
they are no taller than `drive_video.height`, and shrinks taller ones on the rover (decoding and encoding
cost CPU there). The page draws every picture off its main thread and skips those it cannot draw in time,
so the video never lags behind.

| What | Bandwidth |
|---|---|
| 1920 x 1080 at 30 a second, the camera's own JPEG | measured with the laptop's camera: 155 to 186 kB a picture, **38 to 43 Mbit/s** (2026-12-08 and 12-09, depending on the scene) |
| over the rover's radio budget of 2 Mbit/s | not measured. Pick VIDEO 480 and RATE 5 on the page and watch the budget bar |

1080p at 30 a second fits on this computer or a cable, not on a radio link: the design report gives 24
Mbit/s at 50 m and 14 at 100 m. Over the radio, start the launch with `budget_bps:=` what the link carries.

## The ARM page: the robot arm

Added on 2026-12-11 at the team's request. **The arm's hardware is not known to this project**: its joints,
its controller, the topic and message its driver takes, its limits and what it reports. So the page is
general and set up by parameters, and until `arm.joints` names the joints it publishes nothing and says THE
ARM IS NOT SET UP with what is missing. The word "arm" has two meanings here: arming the Teensy on TRAVERSAL
switches the wheel motors on (request `arm`); the robot arm's request and stream are called `manipulator`
([manipulator.py](rover_dashboard/manipulator.py)).

The page: a camera of the operator's choice on the left (any of the six of the CAMERA page; the choice
stays in the browser), on the right ENABLE or DISABLE, the speed level, who moves the arm, one row per joint
with a − and a + button and a bar for the share of full speed sent now, the joint's position if the arm
reports one, and the list of what protects the arm.

| Key | |
|---|---|
| Q W E R T Y U I O P | joints 1 to 10 the + way, while held |
| A S D F G H J K L ; | the same joints the − way |
| Enter | enable or disable |
| Space | disable: the joints stop |
| 1 to 5 | speed level: level n is n / 5 of each joint's full speed |

What is sent, once `arm.joints` is set (a proposal to agree with the arm's driver, not a fact about it):
`sensor_msgs/JointState` on `arm.command_topic` (`/arm/joint_jog`), `name` = the joints, `velocity` = for
each joint the share of its full speed, −1 to 1, 20 times a second (`arm.rate_hz`) while a joint is held;
a joint comes up to speed over `arm.ramp_s` (0.3 s) and stops at once; after the last motion five messages
of zeros, then nothing. The speeds are shares because no joint's speed is known. Joint positions are read
from `arm.state_topic` (`/arm/joint_states`, `sensor_msgs/JointState`) if the arm publishes them.

What stands between a browser at the end of a radio link and the arm, as for
[driving](#driving-from-the-dashboard):

- **hold to move**: a joint moves only while its key or button is held, and a joint held both ways stands
  still.
- **enabled first**: no motion is taken until ENABLE was pressed; DISABLE is taken from any browser.
- **dead man**: the page repeats what it holds 10 times a second. When nothing has come for `arm.hold_s`
  (0.5 s) the joints are stopped: a stalled link, a frozen tab or a closed laptop stop the arm. Leaving the
  page, another window or another tab lets everything go at once.
- **one operator**: motion from a second browser is refused while the first one's is fresh. When the
  browser that enabled or moved the arm last goes away, the arm is stopped and disabled.
- **AUTONOMOUS**: no `manipulator` request is taken; entering the mode stops a motion and disables the arm
  here.
- **audit trail**: every request is written down; what is held, as the drive keys, once per change with the
  number of repeats.
- **Not there: joint limits.** Nothing here knows where a joint ends. The arm's own controller has to stop
  it. The check tool never sends a `manipulator` request.

To set it up, in [config/dashboard.yaml](config/dashboard.yaml) (read at start):

```yaml
arm.joints: ['base', 'shoulder', 'elbow', 'wrist_pitch', 'wrist_roll', 'gripper']   # an example, not the rover's
arm.command_topic: '/arm/joint_jog'
arm.state_topic: '/arm/joint_states'
```

## ABEx records

What rulebook 3.2 asks for at each site, and what the ABEX page does for it:

| Rulebook 3.2 | ABEX page |
|---|---|
| GPS coordinates, elevation and accuracy of the site | NEW SITE and LOCATE AGAIN take the GNSS fix of that moment: latitude and longitude (WGS 84 decimal degrees), altitude **as the receiver reports it** (`NavSatFix` defines it above the ellipsoid; some drivers give height above sea level), accuracy as 1 sigma from the covariance. Without a fix the site has no position, and the reason is written down: nothing is made up |
| Panorama of at least 1:3 (height:width) with cardinal directions, scale, coordinates, elevation, accuracy | START PANORAMA, then turn the rover slowly on the spot (A or D at a low speed level), then STOP AND STITCH. One picture a second (`science.panorama_interval_s`), at most 36 (`science.panorama_frames`), ends by itself after 180 s. Stitched on the rover in a thread of its own (OpenCV's stitcher, panorama mode, at 1280 pixels wide). A caption band gives site, time, position, altitude, accuracy, the height:width ratio and, if one was typed in before START, the heading of the first picture. **Not done:** N, E, S, W marks on the picture, and a scale |
| Close-up photo with a scale (the scale may be added afterwards) | CLOSE-UP PHOTO keeps the drive camera's newest picture as the camera made it, with where and when |
| Sub-surface temperature, humidity, pH, atmospheric pressure | the channels of `science.channels`, with LOG READINGS writing one row of every channel's newest value for the site |
| Sample of at least 10 g from 10 cm or deeper | shown when channels `sample_depth` and `sample_mass` report |
| Life-detection assay | not measured here: write its result in the site's note |
| AbEx Mission Report within 30 minutes, at most 5 pages | DOWNLOAD ZIP: everything below, to write it from |

A stitch fails honestly: "too few of the pictures could be matched (too little overlap, too little texture,
or the camera did not turn)". The pictures stay in the site's folder, to be stitched again elsewhere.

The records, one folder per expedition (`science.folder`, `~/rover_ws/abex`; a new one with NEW EXPEDITION):

```
abex_20270129_145607/          UTC time of the first record
  sites.csv  readings.csv  abex.json
  site_01/  photo_01.jpg  photo_01.json  panorama_01.jpg  panorama_01.json  panorama_01/frame_001.jpg ...
```

Channels are entries of `science.channels`, `key | label | topic | type | unit [| required]`. Types:
`temperature`, `humidity`, `pressure`, `illuminance`, `range` (the sensor_msgs messages), `float32`,
`float64` (std_msgs). Values are shown in the channel's unit: a humidity of 0 to 1 as %, a pressure in Pa as
hPa or kPa, a range in m as cm or mm. **The default topics (`/science/...`) are placeholders**: the science
kit's sensors and topics are not known yet. A channel that is not published reads "no messages".

Downloads: `GET /api/abex/export.zip` (the whole expedition) and `GET /api/abex/picture?name=site_01/panorama_01.jpg`
(a photo or panorama, nothing else of the folder). Both are reads: allowed in every mode, paced by
`export.share` of the budget, written to the audit trail. Recording itself is refused in AUTONOMOUS.

## GNSS map

The map of TRAVERSAL and ABEX reads `gps_topic` (`/gps/fix`, `sensor_msgs/NavSatFix`). North is up; the
scale is metres on the plane that touches the earth at the first fix. **Offline: no map tiles, nothing
fetched.** It draws the track (points at least `gps.spacing_m` apart, at most `gps.track_points`, the older
half thinned when full), the rover with its accuracy ring and its course over the ground (from the last
10 s, once it moved 2 m), the places of `map.targets` (`"name, latitude, longitude"`) with distance and
bearing, the ABEx sites, and the mission objects that have a latitude and longitude. A fix older than 2 s
is shown as old; status -1 (no fix) gives no position. No GNSS receiver was connected: the map was seen
with made-up positions only (a preview with no ROS topic), and on the rover it reads "NO GNSS · no messages
on /gps/fix".

## What it reads

Topics, all only read (names are parameters, `*_topic`):

| Topic | Type | Used for |
|---|---|---|
| `/perception/terrain/obstacles` | `rover_interfaces/ObstacleArray` | terrain obstacles: raised and drops |
| `/camera/camera/color/camera_info`, `/camera/camera/depth/camera_info` | `sensor_msgs/CameraInfo` | whether the camera delivers, and how fast (small messages instead of the pictures) |
| `/perception/detections_2d` | `vision_msgs/Detection2DArray` | rate of the detector |
| `/perception/objects_3d`, `/perception/markers` | `vision_msgs/Detection3DArray` | sightings, delivery markers |
| `/perception/no_go_points` | `sensor_msgs/PointCloud2` | no-go cells |
| `/odom` | `nav_msgs/Odometry` | MAPPING: the odometry, tracking or lost (RTAB-Map's odometry; lost = covariance 9999) |
| `/rtabmap/mapPath` | `nav_msgs/Path` | MAPPING: the path of the map |
| `/local_costmap/costmap` | `nav_msgs/OccupancyGrid` | the local costmap (Nav2) |
| `/perception/object_map` | `rover_interfaces/MissionObjectArray` | recon cards |
| `/diagnostics`, `/tf`, `/tf_static` | | diagnostics page, placing |
| `/mission/mode` | `rover_interfaces/MissionMode` | mission mode from the mission software, if it runs |

Subscribed to **only while a browser has the stream switched on, or while that camera is recorded** (given
up 3 s after the last one): `/perception/detections_image/compressed`, `/camera/camera/color/image_raw` (the
colour picture and the CAMERA page's D455 tile), `/camera/camera/depth/image_rect_raw` (the depth picture and
the point cloud), `/perception/terrain/grid`, `/webcam/image_raw/compressed` (the drive camera) and
`/cameras/cam3/image_raw/compressed` to `/cameras/cam6/image_raw/compressed` (the further USB cameras), and
MAPPING's maps: `/map` (`nav_msgs/OccupancyGrid`, RTAB-Map's map), `/global_costmap/costmap`
(`nav_msgs/OccupancyGrid`, Nav2) and `/rtabmap/cloud_map` (`sensor_msgs/PointCloud2`, RTAB-Map's 3D map). All
subscriptions are best effort with a queue of one, except the object map and the mode (reliable, kept for
late joiners) and the three maps, which take the publisher's own settings (reliable and kept when every
publisher offers that, so that a map published once still arrives). TRAVERSAL and ABEX also read `/teensy/status`, `/gps/fix` and the science kit's channels
([Driving](#driving-from-the-dashboard), [GNSS map](#gnss-map), [ABEx records](#abex-records)).

Services called, only when the operator presses SET on the controls page: `set_parameters` of the detector
node, for `confidence` and `annotated.rate_hz`, each inside fixed limits. The backend starts and stops no
driver. It publishes its own status on `/diagnostics`, and `/cmd_vel` and `/teensy/arm` only while a browser
drives from TRAVERSAL or ABEX, never in AUTONOMOUS ([Driving from the dashboard](#driving-from-the-dashboard)).

Files read: `<recon.root>/<run>/objects.csv`, `objects.json`, `images/*.jpg`, as
rover_tracking writes them. Files written: the audit trail, the ABEx records
(`science.folder`), the CAMERA page's recordings and photos (`cameras.folder`).

## The link

### Frames

Rover to browser: binary WebSocket frames.

```
byte 0      protocol version (1)
byte 1      stream number
byte 2      kind of payload: 0 JSON, 1 JPEG, 2 PNG, 4 points (int16: centimetres, or the description's scale_m)
byte 3      0
bytes 4-7   sequence number of the item (uint32, little endian)
bytes 8-15  time stamp of the data in seconds (float64)
bytes 16-17 length of the description (uint16)
then        the description (JSON, may be empty) and the payload
```

Browser to rover: small JSON text messages, at most 4096 characters: `ping` (every 0.5 s, with the number
of bytes that have arrived), `streams`, `setting`, `parameter`, `mode`, `cloud`, `drive`, `arm`, `speed`,
`science`, `camera`. Each gets an answer: accepted, or rejected with the reason.

| Stream | Content | Rate cap | Size measured on the real sensors |
|---|---|---|---|
| status | components, topics, link, mode, settings | 2 /s, always sent | 4.9 kB |
| diagnostics | every node's `/diagnostics`, computer load | 1 /s | 5.8 kB |
| poses | rover in `odom` and `map`, sensors on the rover, from TF | 5 /s | 0.1 kB |
| objects | object map, delivery markers, sightings | 2 /s | 0.4 kB (bench, no map) |
| obstacles | obstacles of the depth camera (raised, drops) and the no-go cells | 5 /s | not measured since 2026-12-10 (1.5 kB with the lidar's) |
| costmap | Nav2's local costmap, run-length coded | 2 /s | 2.4 kB (simulation, the retired fusion's costmap) |
| terrain_grid | terrain grid as a PNG | 2 /s | 2.0 kB |
| photo | small copy (320 px) of an object's best photograph, once per version | 2 /s | 4 kB (simulation) |
| detections | the detector's annotated JPEG, passed on | 5 /s | 27 kB (640 x 360; the detector draws 5 /s) |
| rgb | colour picture, JPEG 480 lines, quality 50 | 5 /s | 32 kB |
| depth | [the depth picture](#the-depth-picture), JPEG 480 lines, quality 50 | 5 /s | 20 kB (848 x 480, recorded D455 frames) |
| cloud | one point cloud of at most 5000 points, **only on request** | one per 2 s | 20 kB |
| drive | driving: what the Teensy reports, what the keys ask, arming | 10 /s | not measured |
| drive_video | the drive camera, its own JPEG while no taller than `drive_video.height` | 30 /s | 155 to 186 kB (laptop camera, 1920 x 1080) |
| gps | GNSS fix, track and targets for the map | 1 /s | not measured (no receiver) |
| science | the science kit's readings and the ABEx records | 2 /s | not measured |
| d455_video | CAMERA page: the D455's colour camera at its own size, JPEG at `cameras.quality` | 30 /s (the camera gives 15) | not measured (D455 not running in the test) |
| cam3 .. cam6 | CAMERA page: further USB cameras, their own JPEG while no taller than `cameras.height` | 30 /s | not measured with real cameras |
| cameras | CAMERA page: which camera feeds each tile, recordings, photos, the files on the rover | 1 /s | not measured |
| mapping | MAPPING: odometry, the path, what is known of each map and costmap | 2 /s | not measured |
| map_grid | RTAB-Map's map as a PNG, at most `mapping.max_cells` cells a side | 0.5 /s | not measured (RTAB-Map not running) |
| global_costmap | Nav2's global costmap as a PNG, as the map | 0.5 /s | not measured (no costmap node running) |
| map_cloud | RTAB-Map's 3D map, at most `mapping.cloud_points` points, int16 at `scale_m` (1 cm; more for a map wider than 327 m) | 0.2 /s | not measured (RTAB-Map not running) |

Stream numbers 3 (the lidar's ranges), 7 (fused obstacles) and 10 (the scan) were retired on 2026-12-10 with
the lidar and are not given to anything else, so that an older page cannot mistake a new stream for them.

The point cloud is never streamed. The status is always sent. Switched on for a new browser
(`streams.on_at_start`): `diagnostics`, `poses`, `objects`, `obstacles`, `costmap`, `photo`, `detections`
and `mapping`. The others are switched on by the page that shows them (TRAVERSAL, ABEX, CAMERA, MAPPING) or by
the switches on MAPPING; the pages switch their camera streams off again when they are left. MAPPING asks for
the map and the global costmap while its MAP view shows them, for the 3D map only in the 3D MAP view and for
the depth picture only in the DEPTH view, and lets them go when the view or the page is left.

A rate cap is a cap, kept on a schedule: turns come every 1 / rate, and a frame that went out late in its
turn lets the next one go that much sooner, never sooner than half a turn after it. So a camera as fast as
the cap gets its frames through (15 a second of a 15 Hz camera capped at 15: 14.9 measured; it was 10.5
when the cap counted from the last frame sent), and over any while no more go out than the cap.

### The depth picture

Since the night of 2026-12-07, at the team's request, the depth picture is made the way Intel recommends for
its RealSense cameras: librealsense's own post-processing filters, ported to NumPy from its source (release
2.59.2, Apache License 2.0) in [depth_picture.py](rover_dashboard/depth_picture.py), with the SDK's default
settings, in the order Intel gives. Every step can be changed while the dashboard runs (`ros2 param set`):

| Step | What it does | Parameters |
|---|---|---|
| decimation | each 2 x 2 block becomes one pixel: the median of its depths; holes do not count | `depth.decimation` 2 |
| to disparity | disparity = f B / depth. Its noise is about the same at every distance, so the next two filters work on it | |
| spatial | edge-preserving smoothing along every row and every column, both ways, twice. A pixel moves towards its smoothed neighbour, unless the two differ by delta or more (an edge) or one of them has no depth | `depth.spatial`, `depth.spatial_alpha` 0.5, `depth.spatial_delta` 20, `depth.spatial_iterations` 2 |
| temporal | a pixel moves towards the same pixel of the last picture if the two differ by less than delta, else it is shown as measured. A pixel without depth takes its last one only if it had depth in two of the last four pictures | `depth.temporal`, `depth.temporal_alpha` 0.4, `depth.temporal_delta` 20, `depth.temporal_persistence` 3 |
| to depth | | |
| hole filling | a pixel still without depth takes the nearest depth among its neighbours above, to the left and below | `depth.hole_filling` `nearest` |
| colours | librealsense's colouriser: Jet, near blue and far dark red. `dynamic` (the RealSense Viewer's default) spreads the colours over the depths in view by their histogram: every colour is used, but a colour is no fixed distance. `fixed` runs linearly from `depth.min_m` to `depth.max_m` | `depth.scale` `dynamic`, `depth.colour_map` `jet` |

The picture is then scaled back to the camera's own size (848 x 480 as `d455.yaml` starts it), at most
`jpeg.height` lines, with a legend in metres beside it.

Where it differs from the SDK: hole filling takes the nearest depth, not the farthest, because on the D455's
recordings `farthest` painted a hand too close to measure (under about 0.35 m) in the farthest colour. The
picture is not padded to a multiple of 4 pixels after decimation. f B comes from the D455's nominal field of
view and baseline, not its calibration; it only sets what a delta means. The temporal filter sees the
pictures the dashboard sends (every camera frame at 15 a second, every third at 5) and starts afresh after a
gap of more than 1 s. The other colour maps: `classic`, `white_to_black`, `black_to_white`, `bio`, `cold`,
`warm`, `hue`.

Nothing is published and no topic changes: the terrain and detector nodes get the depth as
the camera measured it. librealsense's filters can also run inside the camera driver (`spatial_filter`,
`temporal_filter`, `hole_filling_filter`, `decimation_filter` of `realsense2_camera`). They would then change
the depth every node works on, which is a decision about perception, not about this picture, and is not
made here.

Cost, measured on the laptop with D455 frames recorded on the bench: 19.5 ms a picture in the median
(20.2 ms at the 90th percentile) with `nearest`, 14.1 ms with the SDK's `farthest`; the filling alone takes
8.3 and 3.2 ms. Played back to a test dashboard: 848 x 480 at 12 to 14 pictures a second, about 20 kB each.
Not measured on the Jetson.

Two things were added on 2026-12-11, after a look at the real D455 on a table
(measurements):

- **Speckle, before the other steps** (`depth.speckle_px` 20, 0 = off): islands of depth smaller than 20
  pixels become holes: stray pixels that hang in the air. Pixels side by side whose disparities are less
  than one pixel apart belong together, so the ground seen at a slant stays whole. It is OpenCV's
  `filterSpeckles`, the filter stereo matchers use, not one of the SDK's blocks. A thing smaller than 20
  pixels in the picture (5 cm across at 4 m) is taken out as well: this is the operator's picture, nothing
  else reads it. On the recorded frames it took out 132 pixels a picture (0.03 %) in 3 ms.
- **The band on the left is not filled.** The left 50 or so columns have no depth: only one of the two
  imagers sees them. The SDK's hole filling fills a hole from above, and one patch of depth near the top of
  that band (a few pixels of a far wall, there in some frames and not in others) became a dark red bar down
  the whole picture. A hole that reaches the left edge now stays without depth; holes inside the picture are
  filled as before.

With both, the same frames give a picture with depth in 94 % of its pixels (81.5 % as measured), 4 mm of
noise over time at 2 to 3 m (11 mm as measured) and no bar. A picture takes 22 ms at HALF detail and 56 ms
at FULL on the laptop; at FULL the test dashboard made 8 pictures a second instead of 13. Not measured on
the Jetson: keep HALF there until it is.

Three earlier versions (2026-12-05 to 2026-12-07) were replaced: the first coloured evenly from 0.3 to 8 m
and showed every pixel as measured; the second fitted its colours to the view and smeared holes; the third
used fixed colours on a log scale and filled holes from the camera's geometry, and was replaced the same
night by Intel's pipeline. The troubleshooting rows about the depth picture describe the first two.

### Latest only

Nothing queues. Of each stream the backend holds only the newest item. When a stream's turn comes, the
newest item goes out and whatever arrived in between is never sent. A frame is built once per item, however
many browsers want it, in a worker thread; no ROS callback encodes a picture or touches the disk.

### The budget

`budget_bps` (2 Mbit/s at the start) is what all browsers together may be sent, counted in WebSocket
payload bytes and kept by a token bucket of half a second. The header and the overview page show the bit/s
actually sent and arriving.

- The status, the answers and the pings always go (and are counted).
- Of the rest, the most overdue stream goes first, and while it waits for the budget nothing behind it is
  sent. "Overdue" is counted in the stream's own turns and divided by a weight: 1 for small data, 2 for the
  costmaps, the map, the terrain grid and photographs, 4 for pictures and point clouds. **When the budget is short every
  stream slows down, pictures most, and none stops.**
- A picture is not even encoded when the budget has no room for one of the last size.
- A download of the recon files is paced to `export.share` (half) of the budget.

With real pictures the colour and annotated pictures together want more than 2 Mbit/s at 5 a second each
(see the results): the budget then shares it out and every picture comes slower. Switch on the pictures
that are needed.

The overview alone needs about 80 kbit/s at its two frames a second. For a link much below 300 kbit/s lower
`rate.status` and the other caps on the controls page.

### A link slower than the budget

The browser reports with every ping how many bytes have arrived. While a frame that was sent more than
`link.backlog_s` (1.5 s) ago is not reported as arrived, the rover sends that browser the overview only.
So a slow link shows an older picture for a moment, never an ever older one, and the overview page says
"the link is slower than what is sent". The diagnostics page counts what was held back, per stream, for the
budget and for the link.

This guard is a safety net, not a rate control: on such a link the pictures come in bursts (about a second
and a half of frames, then as long without). For a steady picture lower the budget on the controls page to
what the link carries; the budget then shares it out evenly.

The browser reconnects by itself (after 0.5 s, then more slowly, at most every 5 s), takes an open socket
that brings nothing for 4 s for dead, and asks again for the streams it had switched on. The rover closes a
connection from which it has heard nothing for 10 s (the page pings twice a second), so a browser that
vanished without a goodbye does not stay in the count.

## Mission mode and command lock

Modes: `TELEOP`, `RECON`, `AUTONOMOUS`.

In **AUTONOMOUS the backend acts on nothing but the ping**. Every other message is rejected with
"read-only: the rover is in AUTONOMOUS mode": stream switching, budget and picture settings, rate caps,
detector thresholds, a point-cloud request, a change of mode, driving (keys, arming and disarming, speed
level), ABEx records and the CAMERA page's RECORD and STOP. A consequence: a stream that is off when
AUTONOMOUS begins stays off, and a browser opened during AUTONOMOUS gets only the streams of
`streams.on_at_start`, none of which is a camera. Switch on the cameras that are needed before. The page
shows a read-only banner and disables the controls. Switches that only change what the browser shows
(layers, ranges, pages, timers) still work, and so do the downloads, which are reads, and PHOTO, which then
saves the picture the browser shows ([The CAMERA page](#the-camera-page-six-cameras)).

The **MODE** viewer on the overview shows MANUAL (TELEOP and RECON: the operators drive) or AUTONOMOUS (the
rover drives itself and the dashboard sends it no command), who set the mode (the parameter, a browser or
`/mission/mode`) and for how long. In AUTONOMOUS it reminds the team to tell the judges each time AUTONOMOUS
is entered (rulebook 3.3.2).

A browser can put the rover's dashboard into AUTONOMOUS, after a confirmation, but **cannot take it out**.
The way out is on the rover:

```bash
source /opt/ros/humble/setup.bash && ros2 param set /rover_dashboard mode TELEOP
```

or the mission software publishes the mode on `/mission/mode`
([MissionMode](../rover_interfaces/msg/MissionMode.msg), reliable, transient local). The parameter `mode`
always shows the mode in force.

This strictness is a choice made here, on the side of caution: the brief names parameters, thresholds and
rover-side stream settings, and switching a stream is one. The rulebook lets the team "monitor video and
telemetry information sent from the rover" in autonomous mode, so whether stream switching should stay
possible in AUTONOMOUS is the team's decision; `HARMLESS` in
[command_gate.py](rover_dashboard/command_gate.py) is the place.

Outside AUTONOMOUS a request is still checked: an unknown name, a value outside its limits (the limits of
the parameter table for the backend's own settings; 0.05 to 0.95 and 0.5 to 10 for the two detector
parameters) or a wrong type is rejected and changes nothing.

### Audit trail

Every inbound message is written with its time, sender, type, the decision and the reason, one JSON object
per line, to `~/rover_ws/dashboard_audit/audit_<date>.jsonl` (`audit.folder`; empty = none). Connections,
disconnections and downloads are noted too. The pings are in it as well: two lines a second per browser,
about 30 MB a day for one browser. A thread of its own writes the file; if the disk is slow, entries are
counted as lost instead of holding anything up, and the count is shown on the diagnostics page.

```
{"time":"2026-12-05T15:02:37.041","epoch":1796463157.041,"from":"127.0.0.1:45472","type":"setting","decision":"rejected","reason":"read-only: the rover is in AUTONOMOUS mode","message":"{\"t\": \"setting\", \"name\": \"jpeg.quality\", \"value\": 30, \"id\": 0}"}
```

## The check tool

`dashboard_check` connects like a browser and measures from where it runs. It needs Python 3 and nothing
else (no ROS, no package), so the one file [dashboard_check.py](rover_dashboard/dashboard_check.py) can be
copied to the base station and run with `python3 dashboard_check.py`. It asks for no compression, so what
it counts is what the budget counts.

```bash
source ~/rover_ws/install/setup.bash && ros2 run rover_dashboard dashboard_check --url ws://<rover-ip>:8080/ws --seconds 20
source ~/rover_ws/install/setup.bash && ros2 run rover_dashboard dashboard_check --url ws://<rover-ip>:8080/ws --seconds 20 --streams rgb,depth,terrain_grid
source ~/rover_ws/install/setup.bash && ros2 run rover_dashboard dashboard_check --url ws://<rover-ip>:8080/ws --writes --expect-read-only yes
```

The first prints bit/s and frames/s per stream, the total against the budget (PASS up to 10 % over, which
covers the half second the bucket starts with) and the round-trip time. `--streams` switches streams on
first. `--writes` sends one request of every kind that changes something, each asking for the value that is
already set, and reports whether the backend took it; with `--expect-read-only yes` every one must be
rejected, with `no` accepted. Exit status 0 = all passed, 1 = a check failed, 2 = no connection.

## Parameters

[config/dashboard.yaml](config/dashboard.yaml) holds all 140 with their defaults. Read at start only: the
address, the folders, the frames, the topics. The others can be changed while it runs, with
`ros2 param set` or (the ones marked B) from the controls page; a value outside its limits is refused.

| Parameter | Default | Meaning |
|---|---|---|
| `host`, `port` | `0.0.0.0`, 8080 | where the web server listens |
| `web_root` | empty | folder of the built frontend; empty = the one installed with the package |
| `title` | `VYOMI` | name at the top of the page |
| `mode` | `TELEOP` | mission mode at start; setting it on the rover is the way out of AUTONOMOUS |
| `mode_topic` | `/mission/mode` | mode from the mission software; empty = not listened to |
| `budget_bps` (B) | 2 000 000 | what all browsers together may be sent, 50 kbit/s to 1 Gbit/s |
| `link.backlog_s` | 1.5 | see [A link slower than the budget](#a-link-slower-than-the-budget); 1 to 10 |
| `export.share` | 0.5 | share of the budget a download may use |
| `streams.on_at_start` | `diagnostics`, `poses`, `objects`, `obstacles`, `costmap`, `photo`, `detections`, `mapping` | what a new browser gets without asking |
| `rate.<stream>` (B) | see the stream table | most frames per second, 0.1 to 30. B for all but the CAMERA page's own streams (`d455_video`, `cam3` to `cam6`, `cameras`) |
| `jpeg.height`, `jpeg.quality` (B) | 480, 50 | pictures sent; larger ones are shrunk |
| `depth.unit_m` | 0.001 | metres per count of a 16-bit depth image |
| `depth.speckle_px` (B) | 20 | [the depth picture](#the-depth-picture): islands of depth smaller than this many pixels are taken out; 0 = off |
| `depth.decimation` (B) | 2 | [the depth picture](#the-depth-picture): n x n pixels become one; 1 = off |
| `depth.spatial`, `depth.spatial_alpha`, `depth.spatial_delta`, `depth.spatial_iterations` | true, 0.5, 20, 2 | the spatial filter: on, weight of a pixel (0.25 to 1; 1 = no smoothing), edge in 1/32 px of disparity (1 to 50), passes (1 to 5) |
| `depth.temporal`, `depth.temporal_alpha`, `depth.temporal_delta`, `depth.temporal_persistence` | true, 0.4, 20, 3 | the temporal filter: on, weight of the new picture (0 to 1), change shown as measured in 1/32 px (1 to 100), when a lost depth is held (0 never ... 8 always; 3 = valid in 2 of the last 4) |
| `depth.hole_filling` | `nearest` | `off`, `left`, `nearest` or `farthest` (the SDK's default) |
| `depth.scale` | `dynamic` | `dynamic`: colours spread over the depths in view by their histogram; `fixed`: from `depth.min_m` to `depth.max_m` |
| `depth.min_m`, `depth.max_m` | 0.0, 6.0 | ends of the fixed scale (m) |
| `depth.colour_map` | `jet` | one of librealsense's: `jet`, `classic`, `white_to_black`, `black_to_white`, `bio`, `cold`, `warm`, `hue` |
| `cloud.points` | 5000 | most points of a cloud sent on request |
| `no_go.cell_m` | 0.1 | no-go points are sent as cells of this size |
| `mapping.max_cells` | 800 | the map and the global costmap are sent with at most this many cells a side (100 to 4000): a larger one goes coarser, each cell the highest cost of its block, so no obstacle is lost |
| `mapping.cloud_points` | 20000 | most points of the 3D map sent (1000 to 100 000); a larger map is thinned evenly |
| `mapping.path_points` | 400 | most points of the map's path sent (50 to 5000) |
| `photo.side` | 320 | longer side of the small photographs |
| `recon.root` | `~/rover_ws/recon` | where the object map writes its runs; only read |
| `audit.folder` | `~/rover_ws/dashboard_audit` | audit trail; empty = none |
| `detector_node` | `rover_object_detection` | node whose two thresholds the controls page sets |
| `base_frame`, `odom_frame`, `map_frame`, `camera_frame` | `base_link`, `odom`, `map`, `camera_link` | frames looked up in TF |
| `health.warn_share`, `health.stale_s`, `health.lost_s` | 0.8, 1.0, 5.0 | thresholds of Warning, Error, Disconnected |
| `expected_hz.<topic>` | 10 or 15 (5 markers, 1 object map) | expected rate of each watched topic; 0 = sent on change |
| `<name>_topic` | see [What it reads](#what-it-reads) | the 25 topic names (those of `drive.*` apart) |
| `drive.enabled` | true | false: TRAVERSAL and ABEX show video and map but cannot drive |
| `drive.file` | empty | rover_control's drive limits; empty = rover_description's `drive.yaml`, else rover_control's own (0.817 m/s) |
| `drive.cmd_vel_topic`, `drive.arm_topic`, `drive.status_topic` | `/cmd_vel`, `/teensy/arm`, `/teensy/status` | the Teensy bridge's topics |
| `drive.rate_hz` | 30 | steps of the vehicle model a second, 5 to 50 |
| `drive.hold_s` | 0.5 | the dead man: keys older than this stop the rover, 0.2 to 2 |
| `drive.speed`, `drive.curve`, `drive.accel`, `drive.coast`, `drive.brake` | 1.0, 0.65, 0.6, 0.5, 1.6 | rover_control's vehicle model, as its own dashboard's parameters |
| `drive_video_topic` | `/webcam/image_raw/compressed` | the drive camera |
| `drive_video.height`, `drive_video.quality` (B) | 1080, 70 | a taller picture is shrunk on the rover, at this JPEG quality |
| `gps_topic` | `/gps/fix` | the GNSS receiver's `NavSatFix` |
| `gps.spacing_m`, `gps.track_points` | 1.0, 600 | the track on the map |
| `map.targets` | none | places on the map, `"name, latitude, longitude"` in WGS 84 decimal degrees |
| `science.folder` | `~/rover_ws/abex` | the ABEx records |
| `science.channels` | the rulebook's four analyses and four more, placeholder topics | see [ABEx records](#abex-records) |
| `science.panorama_interval_s`, `science.panorama_frames`, `science.stitch_width` | 1.0, 36, 1280 | panorama pictures |
| `cameras.height` (B) | 1080 | CAMERA page: a picture of the D455 or of cameras 3 to 6 taller than this is shrunk on the rover (120 to 2160); the drive camera's is `drive_video.height` |
| `cameras.quality` | 80 | JPEG quality of a CAMERA page picture made or shrunk on the rover |
| `cameras.record_quality` | 90 | JPEG quality of the D455's raw pictures in recordings and photos; the other cameras' are kept as the camera made them |
| `cameras.folder` | `~/rover_ws/recordings` | the CAMERA page's recordings and photos |
| `cameras.min_free_gb` | 2.0 | below this much free disk (GB) a recording does not start, and one under way stops |
| `arm.enabled` | true | [the ARM page](#the-arm-page-the-robot-arm): false = it shows the arm and sends nothing |
| `arm.joints` | none | the robot arm's joints in order, by the names its driver knows them, at most 12. None = not set up: nothing is published |
| `arm.command_topic` | `/arm/joint_jog` | what the ARM page sends: `sensor_msgs/JointState`, velocity = share of full speed, −1 to 1 |
| `arm.state_topic` | `/arm/joint_states` | the arm's joint positions for the page; only read; empty = none |
| `arm.rate_hz` | 20 | arm commands per second while a joint is held, 5 to 50 |
| `arm.hold_s` | 0.5 | the dead man of the arm, 0.2 to 2 |
| `arm.ramp_s` | 0.3 | a joint reaches the speed asked for after this long; it stops at once |
| `arm.level` | 2 | speed level at the start, 1 to 5 |

## Simulation test

Everything the dashboard can show, from the simulated rover of `~/Rover_Perception`, without a window, on a
ROS domain and Gazebo partition of its own. The simulated rover has no lidar since 2026-12-10. Terminal 1,
the perception side:

```bash
export ROS_DOMAIN_ID=87 IGN_PARTITION=rover_test_87 && source /opt/ros/humble/setup.bash && source ~/Rover_Perception/ros2_ws/install/setup.bash && source ~/rover_ws/install/setup.bash && ros2 launch ~/rover_ws/src/rover_dashboard/test/sim/dashboard_sim.launch.py recon_root:=/tmp/recon_test
```

Terminal 2, the dashboard (the simulation has no `map` frame and publishes the depth image under another
name):

```bash
export ROS_DOMAIN_ID=87 && source /opt/ros/humble/setup.bash && source ~/rover_ws/install/setup.bash && ros2 run rover_dashboard dashboard_node --ros-args --params-file ~/rover_ws/install/rover_dashboard/share/rover_dashboard/config/dashboard.yaml -p use_sim_time:=true -p map_frame:=odom -p depth_topic:=/camera/camera/aligned_depth_to_color/image_raw -p depth_info_topic:=/camera/camera/color/camera_info -p recon.root:=/tmp/recon_test -p audit.folder:=/tmp/dashboard_audit_test
```

Then open `http://127.0.0.1:8080`. Expected: every component Connected but mapping and costmaps (RTAB-Map
and Nav2 do not run in this test), and with them perception; two "sample" boxes and a blue marker in the
picture and, on MAPPING, at 3.6 m, 5.0 m and 7 m ahead, with the red no-go area ahead to the right; MAPPING's
odometry "tracking", from the simulation's own `/odom` (Gazebo's wheel model, not RTAB-Map); three cards on
RADO. Terminal 3:

```bash
source ~/rover_ws/install/setup.bash && ros2 run rover_dashboard dashboard_check --seconds 15 --streams rgb,depth,terrain_grid
source ~/rover_ws/install/setup.bash && ros2 run rover_dashboard dashboard_check --writes --expect-read-only no
export ROS_DOMAIN_ID=87 && source /opt/ros/humble/setup.bash && ros2 param set /rover_dashboard mode AUTONOMOUS
source ~/rover_ws/install/setup.bash && ros2 run rover_dashboard dashboard_check --writes --expect-read-only yes
export ROS_DOMAIN_ID=87 && source /opt/ros/humble/setup.bash && ros2 param set /rover_dashboard mode TELEOP
```

Kill test, with a recorder of the silences on the perception topics (a stall shows as a silence, which an
average rate hides):

```bash
export ROS_DOMAIN_ID=87 && source /opt/ros/humble/setup.bash && source ~/rover_ws/install/setup.bash && python3 ~/rover_ws/src/rover_dashboard/test/tools/topic_gaps.py 40 /perception/terrain/obstacles /perception/detections_2d /perception/objects_3d
```

While it runs, end the dashboard with `kill -9 <its pid>`. Expected: no line marked `SILENCE`, and in the
last line no silence much longer than a period of the topic (0.1 s at 10 Hz). Then start the dashboard
again: the page reconnects by itself and shows its streams.

## Exit test on the rover

Only the team can do this one. Rover and base station on the radio link, perception running:

1. On the rover: `source /opt/ros/humble/setup.bash && source ~/rover_ws/install/setup.bash && ros2 launch rover_bringup dashboard.launch.py`
2. On the second laptop: open `http://<rover-ip>:8080`; note the round trip and "arriving" in the header at
   the distances of interest. Copy `dashboard_check.py` over and run
   `python3 dashboard_check.py --url ws://<rover-ip>:8080/ws --seconds 30 --streams rgb`: PASS means what
   arrived is inside the budget; the round-trip line is the link's.
3. If the header shows a round trip of a second or more, or the overview says the link is slower than what
   is sent, lower the budget on the controls page until it does not.
4. On the rover: start the recorder of the [simulation test](#simulation-test) on the rover's topics
   (`python3 ~/rover_ws/src/rover_dashboard/test/tools/topic_gaps.py 40 /perception/terrain/obstacles /perception/detections_2d`),
   then `kill -9` the dashboard: no `SILENCE` line. Start the dashboard again: the page comes back by
   itself. Should a red banner say that the dashboard receives nothing, stop it with Ctrl-C, start it once
   more and note that it happened (see [Hard kills](#hard-kills-of-the-dashboard)).
5. `python3 dashboard_check.py --url ws://<rover-ip>:8080/ws --writes --expect-read-only yes` after
   switching to AUTONOMOUS: every line PASS.

## Test results

All on the laptop (Intel i7-14700HX), 2026-12-05, with the dashboard as it ships: FastAPI 0.63,
uvicorn 0.15, wsproto 1.0. Nothing on the Jetson, nothing over a radio link.

### Unit tests

```bash
source /opt/ros/humble/setup.bash && source ~/Rover_Motor_Driver/ros2_ws/install/setup.bash && source ~/rover_ws/install/setup.bash && cd ~/rover_ws/src/rover_dashboard && python3 -m pytest test
cd ~/rover_ws/src/rover_dashboard/frontend && npm run check
```

rover_control's workspace is sourced as well: without it the driving tests are skipped.

| Suite | Result |
|---|---|
| Python, 149 tests (2026-12-05) | **149 passed, none skipped.** 10 of them ([test_server.py](test/test_server.py)) drive the FastAPI application through Starlette's test client; 5 ([test_server_live.py](test/test_server_live.py)) start uvicorn on a free port and talk to it over a real socket |
| Frontend, 21 tests (vitest) and the TypeScript check (2026-12-05) | **passed** |
| flake8 | clean |
| Since then (2026-12-09) | Python **234 passed**, frontend **40 passed**, flake8 clean |
| Since then (2026-12-10) | Python **243 passed**, frontend **44 passed** and the TypeScript check |
| Since then (2026-12-11) | Python **266 passed**, frontend **55 passed** and the TypeScript check, flake8 clean |

Covered without ROS running: frame packing and that the frontend decodes exactly what the backend packs
(shared fixture); latest-only delivery; the budget (kept within 5 %, shared between pictures, nothing stops
at a short budget, nothing held at a sufficient one); the rate caps' schedule; the link guard; JPEG,
grid and cloud coding; maps made coarser without losing an obstacle, their numbers, the 3D map's points; the depth picture (each of Intel's filters against a line-by-line
translation of librealsense's code, see [the results](#depth-picture-and-picture-rates-2026-12-07)); health
states and the rule for a backend that hears nothing; every request kind against the mode lock and the
limits; the audit trail; path safety of the recon files; a browser session
against the hub from greeting to disconnect; a browser that falls silent; pages, downloads and the
WebSocket of the real server, with a frame of 70 kB.

### In a browser

Headless Chrome 1600 x 1000, no window. Simulation on domain 87, real lidar and D455 on domain 88 (sensors
on a table: no fusion, no object map, no localisation, which the pages reported as such). Chrome asks for
WebSocket compression and gets it; the check tool asks for none.

| Check | Result |
|---|---|
| The pages render, no error or warning in the browser's console | **PASS.** Simulation: all seven. Real sensors: overview, lidar, camera, diagnostics |
| No request leaves for any other host | **PASS** (every request of the page watched) |
| Components and topics: 12 topics Connected at their rates in simulation; on the bench fusion, object map and localisation Disconnected with the reason | **PASS** |
| Camera page: annotated, colour and depth picture, terrain grid, point cloud on request | **PASS** |
| Fusion page: obstacles, costmap, no-go cells, mission objects and delivery markers at the places of the simulated world | **PASS** |
| Controls: JPEG quality changed from the page, accepted and shown in the list of requests; a value outside its limits cannot be sent | **PASS** |
| Recon: three cards with photographs; CSV identical to the object map's file; ZIP of 49 200 bytes complete (2 lists, 3 photographs), sent in 0.40 s = half the budget; three wrong run names (`../../etc`, one with `/../..`, an unknown one) answered 404 and noted in the audit trail; a path outside the frontend answered 404 | **PASS** |
| Red banner when nodes are there and nothing arrives from them (a test node that offers `/diagnostics` and stays silent): after 10 s the banner and "ROS 2: Error"; gone a second after its first report | **PASS** |

### Depth picture and picture rates (2026-12-07)

D455 frames recorded from the running bench (848 x 480, 16-bit, 15 Hz; a table and a wall, camera still)
played back at 15 Hz to a dashboard on a domain of its own (87), seen by the check tool and by headless
Chrome. The bench itself kept the laptop busy (load average 11 to 12). Results of the depth picture as it is
now, Intel's pipeline:

| Check | Result |
|---|---|
| Unit tests of the filters | every filter gives, pixel for pixel on random depth, what a line-by-line translation of librealsense's C++ gives (decimation; spatial, temporal and hole filling for several settings; the colour maps); a disparity round trip; a surface smoothed with its edge kept; a moving thing shown where it is now; a lost depth held only as long as the persistence says; a new start after a gap; the shadow beside a near thing filled from its far side; size and legend; simulated float depth; filters off; no depth at all; unknown settings refused: **pass** |
| Camera page, DEPTH (since 2026-12-09: FUSION, DEPTH) | caption `848 x 480 · 12.0 fps · 20 kB · depth in 82 % of pixels`; with `farthest` 14.0 fps and 81 %: **PASS** |
| Cost of one picture | median 19.5 ms with `nearest` (90th percentile 20.2), 14.1 ms with `farthest` |
| Depth stream at the bench's 15 a second | 12.3 to 13.6 a second, 1.9 to 2.3 Mbit/s; dashboard 46 % (`farthest`) and 52 % (`nearest`) of one core |
| Depth stream at the rover's 5 a second and 2 Mbit/s | 5.0 a second, 835 kbit/s; dashboard 21 % of one core (`farthest`) |
| No browser watching | dashboard 2 % of one core |
| `picture_rate_hz:=15 budget_bps:=20000000` of the launch file | `rate.rgb`, `rate.depth`, `rate.detections` 15.0; budget 20 000 kbit/s (the launch files give 200 Mbit/s since 2026-12-09) |
| The camera moving | **NOT TESTED** with the camera. A unit test moves a thing across the view: the temporal filter shows it where it is now |
| A person close to the camera | **NOT TESTED** with the camera: nobody was in front of it during the recording |

The playback itself first delivered 1.8 of its 15 frames a second: a depth image does not fit Fast DDS's
0.5 MB shared-memory segment. With the driver's profile (fastdds_large_data.xml)
it delivered 15.0. The real driver has always been started with that profile by `d455.launch.py`.

### Exit criteria of Phase 7

| Criterion | Result |
|---|---|
| Runs from a second laptop over the real radio link | **NOT TESTED.** Needs the rover's radio and a second computer |
| Inside the bandwidth budget | **PASS on the laptop** (loopback). Table below |
| Killing the dashboard leaves perception untouched | **PASS in ten hard kills, with one observation that is not explained.** See [Hard kills](#hard-kills-of-the-dashboard) |
| AUTONOMOUS rejects writes | **PASS**, simulation and real sensors. All 7 kinds of write rejected, each rejection in the audit trail; outside AUTONOMOUS the same 7 accepted. Entered and left by the parameter on the rover |

What arrived, measured by `dashboard_check` over 16 to 18 s:

| Case | Wanted | Budget | Arrived | Pictures |
|---|---|---|---|---|
| Real sensors, streams of a new browser | 0.61 Mbit/s | 2 Mbit/s | 0.61 Mbit/s | annotated 2.1 /s (0.35 Mbit/s of it) |
| Real sensors, every stream | more than the budget | 2 Mbit/s | 1.98 Mbit/s | annotated 2.1, colour 2.7, depth 2.6 /s; data streams 4.7 to 4.9 of their 5 /s |
| Simulation, streams of a new browser | 0.50 Mbit/s | 2 Mbit/s | 0.50 Mbit/s | annotated 2.0 /s |
| Simulation, every stream | 1.30 Mbit/s | 2 Mbit/s | 1.30 Mbit/s | colour and depth 4.5 to 5 /s, nothing held back |
| Simulation, every stream (*) | 1.28 Mbit/s | 300 kbit/s | 304 kbit/s | each picture 0.5 /s, obstacles 1.9 /s, scan 1.0 /s, overview 2.0 /s |
| Simulation, every stream (*) | 1.28 Mbit/s | 100 kbit/s | 104 kbit/s | everything about 0.1 /s, overview 2.0 /s |

(*) Measured earlier the same day through a stand-in web server written for the tests, before FastAPI was
installed, and not repeated with uvicorn. The sharing is done in [hub.py](rover_dashboard/hub.py), which is
the same in both cases, and is in the unit tests.

Round trip on loopback: 1 ms on average, 5 ms at most. With Chrome emulating a link of 600 kbit/s and 80 ms
while 1.3 Mbit/s was wanted: 568 kbit/s arrived, the round trip was 1.07 s after 25 s (the bound is 1.5 s),
each picture stream fell from 4.5 to 1.5 /s and came in bursts, the overview kept coming and the held-back
counters rose. That is an emulation inside the browser, not a radio.

Load of the backend, in per cent of one core of the laptop:

| | No browser | Streams of a new browser | Every stream | Memory |
|---|---|---|---|---|
| Real sensors | 10 % | 12 % | 23 % | 167 to 213 MB |
| Simulation | 30 % | 37 % | 46 % | 198 MB |

The simulation costs more because its clock arrives about 490 times a second and each tick is handled in
Python; the rover has no such topic. WebSocket compression cost nothing that could be measured: 44 % with it
(Chrome), 46 % without (check tool), every stream on. Not measured on the Jetson.

### Hard kills of the dashboard

`kill -9`, ten times: nine in simulation, one on the real sensors; six while a client was taking the colour
and depth pictures, three of those a browser.

Nine of the ten ran under the recorder [topic_gaps.py](test/tools/topic_gaps.py). Longest silence on each
topic over all of them, the kill included (a period is 100 ms at 10 Hz, 67 ms at 15 Hz):

| Topic | Simulation, 8 kills | Real sensors, 1 kill |
|---|---|---|
| `/scan` | 124 ms | 105 ms |
| `/perception/lidar/obstacles` | 124 ms | 106 ms |
| `/perception/terrain/obstacles` | 90 ms | 81 ms |
| `/perception/detections_2d` | 87 ms | 76 ms |
| `/perception/fused_obstacles` | 104 ms | not running |
| `/perception/local_costmap` | 104 ms | not running |
| `/camera/camera/color/image_raw` | 86 ms (recorded in 3 of the 8) | 74 ms |
| `/camera/camera/depth/image_rect_raw` | | 74 ms |

No new line in the log of any driver or perception node during these nine. After each of them the dashboard
was started again and had all its data when checked 8 s later; the browser showed "link lost, trying again" and came
back by itself with its picture streams.

**The tenth (the first one made) is the observation.** Simulation, a browser attached with colour and depth
on, the dashboard started again 18 s after the kill. Rates of six perception topics over the 10 s after the
kill were unchanged (9.89, 9.89, 15.00, 14.99, 10.00, 10.00 Hz against 9.88, 9.88, 14.98, 14.98, 10.00,
10.00 before). But:

- **The restarted dashboard received nothing from the perception nodes.** Its own status reached the
  browser; every topic read "no messages", while `ros2 topic hz` in another terminal showed the same topics
  at their rates. It stayed so for four minutes, until it was stopped with Ctrl-C and started again; then
  it had everything.
- In that time, 60 s after the kill and with no test tool running, the fusion node logged once
  `neither lidar nor camera obstacles are fresh: nothing is published`. Rates measured 40 s later were all
  nominal and the line did not come again.

Neither could be provoked again in the nine kills that followed, five of them with the same sequence of
commands. **The cause is not established.** A suspicion, not a finding: the shared-memory transport of Fast
DDS 2.6.12, which a process killed with -9 cannot tidy up. Whether the fusion line had anything to do with
the kill is not known either.

What was done about it: the backend now notices when other nodes are there for ROS and nothing arrives from
any of them for 10 s. It says so in a red banner on every page, as "ROS 2: Error" on the overview, in its
log and on `/diagnostics`, with the remedy (Ctrl-C and a new start). Before, such a dashboard showed every
sensor as Disconnected, which reads as if the perception had stopped.

### Traversal and ABEX (2026-12-08)

On the laptop, ROS domain 87, headless Chrome at 1920 x 1080, no window. **The camera's pictures were not
looked at: rates and sizes only.** The test's home folder pointed elsewhere, so no record, audit line or log
went into the real folders, and the test records with camera pictures were deleted.

| Test | Result |
|---|---|
| Unit tests | Python **218 passed** (drive: exact agreement with rover_control's vehicle model, dead man, roll-out, one driver, arming with and without a bridge, going away, AUTONOMOUS, quiet; GNSS track and targets; ABEx records, photos, a 14-picture panorama stitched to more than 1:3, a failed stitch, the ZIP, the picture route); frontend **31 passed**; flake8 clean |
| Drive camera, laptop's camera at 1920 x 1080 MJPG | 30.1 pictures a second on the topic, 155 to 160 kB each, 38 Mbit/s, passed through without decoding; 29.2 drawn a second in the browser |
| Simulated Teensy (`sim_teensy`, a pseudo terminal) with rover_control's `teensy_bridge`, keys sent by the browser | R: the Teensy reported ARMED. 2: level 2 (40 %). W: 0.33 m/s, `/cmd_vel` 30 times a second, wheels 45 % FORWARD. W+A+Shift: 0.20 m/s and 0.53 rad/s, FULL POWER. Space: DISARMED |
| Tab closed while W was held | `/cmd_vel` 0 within 0.05 s, disarm sent, publishing quiet after 0.18 s, Teensy DISARMED within 0.6 s |
| ABEX on the live system | site without GNSS: no position, reason written down; readings (no channel reports); close-up photo; panorama of 4 pictures failed as it should (the camera did not turn); ZIP of 796 kB; picture route; a wrong file name refused; keys drive from this page too |
| Layout | with a preview that feeds made-up data straight into the web server (no ROS topic): TRAVERSAL and ABEX at 1920 x 1080, a synthetic 14-picture panorama in the viewer |

Not verified: the real Teensy and motors, the Brio 100, a GNSS receiver, the science kit, the Jetson, a radio
link, Firefox.

### Camera page, windows and mode (2026-12-09)

On the laptop, ROS domain 87, `traversal.launch.py` with `bridge:=false` (no Teensy, not even a simulated
one), headless Chrome at 1920 x 1080, no window on the desktop, and a stand-in for Chrome that only wrote down
how it was started. **The camera's pictures were not looked at: rates and sizes only.** The screenshots were
taken with a preview that feeds made-up pictures and data straight into the web server (no ROS topic). The
test's home folder pointed elsewhere; its recordings, photos, downloads and browser profiles were deleted.

| Test | Result |
|---|---|
| Unit tests | Python **234 passed** (the AVI writer read back by OpenCV, a file cut short, segments, a slow disk, a full disk, the D455's pictures encoded once, photos, the file route, camera requests, the answer to STOP); frontend **39 passed**; rover_bringup **63 passed** (the cameras node: a camera keeps its tile across a replug, only the cameras asked for, an unplugged drive camera does not take a tile's camera; the browser command); flake8 clean |
| The launch opens the page | the stand-in received `--user-data-dir=<home>/.cache/rover_dashboard/browser --no-first-run --no-default-browser-check --start-fullscreen --app=http://127.0.0.1:8187/#traversal`: **PASS**. Changed the same day: the window now starts maximised ([Window, CLOSE and Ctrl-C](#window-close-and-ctrl-c-2026-12-09)) |
| Tabs, keys, windows | the tabs in the new order, nine window buttons; keys 1 and 4 open OVERVIEW and CAMERA; the window button opened `#traversal` in a new window while the first stayed where it was; FULL SCREEN entered and left full screen: **PASS** |
| CAMERA page, laptop camera as the drive camera | 1920 x 1080 MJPG at 29 pictures a second, 183 to 186 kB each, 42.5 Mbit/s, passed on without decoding; the tile drew 1920 x 1080 at about 29 a second. The D455 tile said the colour picture is not published (the D455 was not running); tiles 3 to 6 waited for a camera: **PASS** |
| RECORD, STOP | "SAVED on the rover ... 177 pictures · 33.8 MB"; the AVI read back with 177 pictures, 29.33 a second, 1920 x 1080, every picture decoded: **PASS** |
| PHOTO | 1920 x 1080, about 191 kB; the browser's download byte for byte the rover's file. PHOTO of the D455 tile refused with the reason: **PASS** |
| EXPAND and BACK | EXPAND switched the five other streams off (seen in the audit trail), BACK and Esc switched them on again: **PASS** |
| Bandwidth with six made-up 1080p feeds | CAMERA 114 Mbit/s; one camera expanded 21 Mbit/s; after leaving for OVERVIEW 38 kbit/s; CAMERA to TRAVERSAL without the drive video dropping out (24 Mbit/s): **PASS** |
| AUTONOMOUS | RECORD disabled and nothing asked of the rover; a recording started before went on, STOP disabled; PHOTO saved the browser's own picture (1920 x 1080): **PASS**. A browser opened during AUTONOMOUS showed no camera (its stream switches are refused, as for every stream) |
| MODE viewer | MANUAL and AUTONOMOUS with who set the mode and since when: **PASS** |
| FUSION | the five views and the panels that moved from the CAMERA page: **PASS** |
| Load, one 1080p camera at 30 a second watched | dashboard 18.8 % of one core, cameras node 1.2 % |

Found and fixed during the test: stopping a recording broke the browser's connection (the answer to STOP
carried a `reason` of its own, which clashed with the answer's); streams switched back on just before a page
was left stayed on, and the drive video dropped out for a moment between CAMERA and TRAVERSAL. Found while
writing this: the change of 2026-12-09 had taken `rate.drive_video` out of what a browser may set, so
TRAVERSAL's RATE choice was refused; put back, with a test that sends RATE and VIDEO over the WebSocket of
the server (it fails on the code before the fix); not tried in a browser.

Not verified: six real cameras at once, the D455 on the CAMERA page, the Brio 100, the dashboard's window on
a real desktop (headless only) and the dock, `bench.launch.py` as changed (it starts the D455 driver), the
Jetson.

### Window, CLOSE and Ctrl-C (2026-12-09)

After the report that the window had no minimise or close button and that Ctrl-C left it open. On the
laptop, ROS domain 87, the test's home folder elsewhere, no window on the desktop: Chrome 154 ran headless,
started by the launch with the launch's own command (a small wrapper added `--headless=new`), with its
profile folder in the test's home folder.

| Test | Result |
|---|---|
| Unit tests | Python **234 passed**; frontend **40 passed** (the address of a window opened from the page; which windows offer CLOSE); rover_bringup **68 passed** (the window's command, maximised or full screen; the window that holds the profile, found from Chrome's rewritten command line; the launch starts the window itself and sends its messages to files of their own); flake8 clean |
| Ctrl-C typed into the launch's terminal: `traversal.launch.py bridge:=false camera:=false` on a pseudo-terminal, so that ros2 launch behaves as in a terminal | Chrome and the dashboard were in the terminal's foreground process group. After ^C Chrome ended 0.05 s later and the launch with exit code 0 ("process has finished cleanly" for both); no process left, the profile's lock gone, the profile marked as shut down normally (Chrome offers no "restore pages" at the next start): **PASS**, in both runs |
| SIGINT to the launch alone, no terminal | the launch passed SIGINT on to Chrome, which ended 0.05 s later; the same clean end: **PASS** |
| Chrome's messages | 72 lines in `dashboard_window-2-stderr.log` in the launch's log folder; in the terminal only the launch's own two lines about the window (started, finished cleanly): **PASS** |
| CLOSE | The launch's window (`?window=app`): FULL SCREEN and CLOSE; one click showed CLICK AGAIN TO CLOSE, back to CLOSE 3 s later; after two page switches the second click closed the window. A window opened with the button beside LIDAR (`?window=popup#lidar`): CLOSE closed it, and the window it came from stayed open. A plain tab: no CLOSE. A window that had shown another address first: not closed, the button said ALT+F4 CLOSES THIS WINDOW. No error in the pages: **PASS** |
| Ctrl-C to the dashboard itself, 30 times (no browser; during a browser's streams; after one) | 30 clean ends, exit code 0: **PASS**. Before the fix below, 3 of 26 ended with `terminate called without an active exception` (exit code 134) |

Found and fixed during the test:

- **The dashboard sometimes aborted on Ctrl-C** with `terminate called without an active exception` (exit code
  134; under a launch "process has died [exit code -6]"): its ROS thread could still be inside rclpy's C++
  code when Python ended. Now the executor is stopped and the thread waited for before anything else is shut
  down ([dashboard_node.py](rover_dashboard/dashboard_node.py)).
- Chrome's messages filled the launch's terminal (ros2 launch shows a child's error output on the screen
  unless told otherwise): they now go to files of their own.
- A test of the audit trail failed about once in fifteen runs: it compared a time rounded to the millisecond
  with a clock read less than half a millisecond later. The test now allows for the rounding.

Not verified: the window on a real desktop (title bar, maximised beside the dock, minimise, Super+H, Alt+F4,
FULL SCREEN); Chromium, Edge and Brave; closing the terminal instead of Ctrl-C.

### Mapping, RADO, sections and EXIT (2026-12-10)

On the laptop. The simulation on ROS domain 87 and its own Gazebo partition, without a window; the browser
headless Chrome 154 at 1600 x 1000. RTAB-Map and Nav2 did not run.

| Check | Result |
|---|---|
| Unit tests | Python **243 passed**, frontend **44 passed** and the TypeScript check, rover_bringup **62 passed**. New: maps made coarser keep every obstacle; the numbers of a map; the 3D map's points and their scale; odometry with lost odometry; the path thinned; the subscription settings matched to the publisher; no lidar left in the topics or settings; the frames of the 3D map decoded as the backend packs them; MAP UP's turn; the section addresses and the old page names. And the dashboard's real ROS node on a ROS domain of its own, fed made-up odometry, path, map, costmaps and 3D map by the test itself: the MAPPING document complete, a 250 x 120 map sent as 84 x 40 (three times coarser at `mapping.max_cells` 100), 1000 of 50 000 points of the 3D map, the lost odometry; and with nothing published every part reported as missing |
| The simulated rover without its lidar | no `/scan` and no lidar or fused topics; the robot description names the RPLidar only in a comment; depth at 15.2 Hz; `dashboard_check` PASS: mapping 2 /s, obstacles 5 /s, terrain grid 2 /s, detections 5 /s, 622 kbit/s, round trip 1 ms |
| MAPPING's document | odometry "tracking" from the simulation's own `/odom` (frame `odom`, `base_footprint`); map, global costmap, local costmap and 3D map "not published" (no publisher) |
| The tabs | 1 OVERVIEW, 2 TRAVERSAL, 3 CAMERA, 4 MAPPING, 5 DIAGNOSTICS, 6 CONTROLS, 7 RADO, 8 ABEX; no LIDAR, FUSION or RECON: **PASS** |
| MAPPING | MAP view with the no-go area and the objects at their places; MAP UP ("MAP UP: the x axis of odom is up"); 3D MAP "No 3D map: not published (/rtabmap/cloud_map)": **PASS**. Found and fixed: a long topic name in COSTMAPS ran out of its panel and gave the side column a sideways scroll bar; long values now wrap |
| A section alone (`?view=section#mapping`) | no tabs; the title `MAPPING · VYOMI`; the slim header with EXIT, without round trip and budget; key 1 left the section as it was. `#recon` opened RADO, `#fusion` and `#lidar` MAPPING; `#fusion` in the whole dashboard selected MAPPING's tab, and a plain tab had no EXIT: **PASS** |
| EXIT (`?window=app`) | the box "Are you sure you want to exit?" with YES and NO, NO focused; Esc closed the box, NO closed it; YES in a window the browser lets a page close: the window closed; YES in one it does not (a tab that had shown another page first): the box said "The browser did not let the page close this window: Ctrl+W closes a tab, Alt+F4 a window": **PASS** |
| RADO and OVERVIEW | RADO: RECON 10:00 and DELIVERY 15:00, each with START and RESET, and the three object cards; OVERVIEW: no timers, MAPPING and COSTMAPS among the components (Disconnected, with the reason), no lidar or fusion: **PASS** |

Not tested: a window on a real desktop; RTAB-Map and Nav2's costmaps (done the next day: below); the bench
with the D455 since this change.

### MAPPING with RTAB-Map and the costmaps running (2026-12-11)

On the laptop, in the simulation test of the mapping (rover_bringup,
its first run), ROS domain 87; the dashboard with simulated time and driving off, the browser headless
Chrome 154 at 1600 x 1000. Taken after the 22 m route. No dashboard code was changed for it.

| Check | Result |
|---|---|
| MAPPING panel | odometry "tracking", 15.0 Hz; map 348 x 291 cells of 5 cm, 159.5 m² known, 3.2 m² occupied; path 98 poses, 22.9 m; 3D map 83 004 points: **PASS** |
| COSTMAPS panel | LOCAL 200 x 200 cells of 5 cm, 1056 lethal; GLOBAL 348 x 291 cells, 0.3 s old, 50.9 m² occupied: **PASS** |
| MAP view, MAP UP and ROVER UP | RTAB-Map's map, both costmaps, the path and the rover's mark drawn together; the local costmap's 10 m window turned against the map by the odometry's heading error, as expected: **PASS** |
| 3D MAP | 20 000 of the 83 004 points, coloured by height, in frame `map`: **PASS** |
| Streams | the global costmap 72 kbit/s at one picture every 2 s; a 3D map about 120 kB (sent only while its view is open, at most one every 5 s); 1.2 to 1.7 Mbit/s arriving in all. The bench's budget was 200 Mbit/s: the rover's 2 Mbit/s was not tried with these streams |

Not tested: the real D455; the radio link; the Jetson.

### Map view, arm page, depth picture and look (2026-12-11)

After the team's report that MAPPING still looked like a lidar's scope and showed no map with the D455
connected, that the map's quality was poor, and the wish for a picture-size switch, an arm section, a cleaner
depth picture and a better look.

| Test | Result |
|---|---|
| Unit tests | Python **266 passed** with rover_control's workspace sourced (254, and 12 skipped, without it), frontend **55 passed** and the TypeScript check, rover_bringup **89 passed**, flake8 clean. New: the arm (16: set-up, enable first, hold to move, ramp, dead man, one operator, going away, AUTONOMOUS, the gate's checks), the hub with the arm (2), the speckle step and the left band of the depth picture (5), the map's colours with the walls drawn over the costmaps, its grid and scale bar, the arm's keys and what is held of it (7), the 3D map's drawing order (2) |
| ARM in a headless browser, a test backend alone on its own domain with six example joints | ENABLE, then two keys held: `/arm/joint_jog` rose over 0.3 s to 0.4 and −0.4 on the two joints (level 2 of 5) and held; one key let go: that joint 0 at once; the window losing the keyboard: all zero, five messages of zeros, then nothing published; 4 set the level, Space disabled. The audit trail has one line per change with the repeats (15 and 6). Without joints: THE ARM IS NOT SET UP, and no publisher on the topic |
| MAPPING with the real D455 on a table (`bench.launch.py`, own domain, no window) | odometry tracking at 15 Hz, the map (101 x 96 cells of 5 cm), both costmaps and the 3D map (4468 points) drawn in the camera's level frame; the line "one place in the map so far" shown; the depth picture at 848 x 480 with depth in 85 % of its pixels and no bar at the left edge. Looked at: the MAP, 3D MAP and DEPTH views only, never a colour picture |
| MAPPING with nothing running | the NO MAP YET card with the two start commands; no range rings |
| TRAVERSAL with the large map and no video | the "no picture" line stands above the map (it was hidden behind it); a long reason in the DRIVE panel wraps instead of running out of it |
| CAMERA | PICTURES SENT 720p set `cameras.height` and `drive_video.height` together; refused in AUTONOMOUS by the gate as every setting |

Not tested: the arm page against a real arm or its driver (none is known); a camera that moves (the map of
one place is all that was seen from the real D455); six real cameras at 480p and 720p; the new look on the
Jetson's screen or over the radio link.

### Not done

- **The robot arm has never moved from this page.** Its joints, driver, message and limits are not known; what
  the page sends is a proposal ([The ARM page](#the-arm-page-the-robot-arm)).
- **The map from a D455 that moves** was not seen on the page: the real camera stood still on a table.
- **No second computer, no radio.** Loss, range and the real round trip are unknown.
- Nothing on the Jetson: load, temperature, and whether its GPU numbers appear (the backend reads the
  Jetson's GPU load file; on the laptop it used `nvidia-smi`).
- **The cause of the dashboard that came back without data** ([Hard kills](#hard-kills-of-the-dashboard))
  was not found, and the one line of the fusion node in that time is not explained.
- Not repeated with uvicorn, only through the test stand-in earlier the same day: the two small budgets;
  the detector score changed from the page (0.35 to 0.5, confirmed with `ros2 param get` on both nodes);
  AUTONOMOUS entered from the browser and from `/mission/mode`; pages 4, 6 and 7 on the real sensors.
- Firefox was not tried; Chrome only (1600 x 1000, and 1920 x 1080 for TRAVERSAL and ABEX). No phone layout.
- **RTAB-Map and Nav2's costmaps ran with the dashboard in simulation only** (2026-12-11), never from the
  real D455 or over the rover's 2 Mbit/s budget.
- The object map and localisation were seen in simulation only: on the real rover they do not
  run yet (sensor mounting, localisation inputs).
- The optional `foxglove_bridge` launch was not made; the package is not installed.
- TRAVERSAL and ABEX: never with the real Teensy, the Brio 100, a GNSS receiver or the science kit. The
  team's rover may run its own Arduino driver over Ethernet instead of rover_control's firmware over USB
  serial: the pages then drive only if that driver takes `/cmd_vel` and `/teensy/arm` and reports on
  `/teensy/status` as rover_control's bridge does. Not known yet.
- The CPU cost on the Jetson of shrinking 1080p pictures for a small video size was not measured.
- CAMERA page: one real camera only (the laptop's). Six cameras on the Jetson's USB controllers and its CPU
  with six 1080p streams were not tried; on the laptop the dashboard took about 19 % of one core per watched
  1080p camera.

### Limits to know

- No login and no encryption (plain HTTP). See [Run](#run).
- The budget counts WebSocket payload before compression. TCP, IP and radio overhead come on top (a few per
  cent); what the browser's compression saves on the data streams comes off.
- The budget is shared fairly inside one browser's connection. Two browsers each taking every stream share
  it roughly, not exactly.
- On a link slower than the budget the pictures come in bursts. Lower the budget to what the link carries.
- A connection that sends nothing for 10 s is closed. The page and the check tool ping twice a second; a
  program of your own that only listens must ping too.
- The detector draws its annotated picture at 640 pixels, quality 60, five times a second (ten with
  `bench.launch.py`; its parameters); the dashboard passes it on
  unchanged. Its rate can be changed from the controls page, at the cost of detector time and of 20 to
  27 kB per picture.
- The distance of a sighting is from the camera, as written into the picture; its bearing is in `base_link`
  when TF reaches it, else in the camera's body frame, and the page says which.
- PERCEPTION on the overview is the worst of terrain, detection, object map, mapping and costmaps: while
  RTAB-Map and the costmap nodes do not run it reads Disconnected, although the depth camera's terrain works.
  The reason is beside it.
- A map wider than `mapping.max_cells` cells arrives coarser (each cell the highest cost of its block), and
  MAPPING's MAP view says by how much.
- After `kill -9`, `ros2 node list` goes on naming `/rover_dashboard` for a while: discovery remembers it.
  Prefer Ctrl-C: once in ten hard kills the dashboard came back without data.
- 1080p at 30 pictures a second is about 38 to 43 Mbit/s: a cable or this computer, not the radio
  ([The video](#the-video)). Six such cameras may want more than the launch files' 200 Mbit/s.
- The D455's colour camera gives at most 1280 x 800, not 1920 x 1080; it runs at 1280 x 720 at 15 a second.
- A recording is stopped from a browser only outside AUTONOMOUS. A recording started before AUTONOMOUS goes
  on until it is stopped afterwards, the dashboard stops or the disk runs low.
- The panorama's caption gives the first picture's heading only if the operator typed it in; there are no
  N, E, S, W marks on the picture and no scale. A plain scene (smooth sand) may not stitch.
- A second SIGINT while the dashboard stops (Ctrl-C pressed twice, or a launch without a terminal that passes
  one on after its whole group got one) makes uvicorn stop at once and print a `CancelledError` traceback of
  its lifespan task; the dashboard still finishes cleanly. One Ctrl-C in a terminal printed none (2026-12-09).

## Troubleshooting

Failures actually met while building this:

| What was seen | Cause and remedy |
|---|---|
| The dashboard was started and nothing appeared on the screen | It is a web page and opens no window. Open `http://127.0.0.1:8080` in a browser on the same computer. `bench.launch.py` and `traversal.launch.py` now do that by themselves and print the address |
| The launch opened the dashboard as one more tab of the open browser, not full screen | `xdg-open` hands the address to the browser that runs, which opens a tab. Fixed: with Chrome, Chromium, Edge or Brave the page opens in a window of its own ([Windows and full screen](#windows-and-full-screen)) |
| The dashboard's window had no minimise or close button, and Ctrl-C in the launch's terminal left it open (2026-12-09) | It started full screen as a browser window, which has no title bar and which only F11 leaves, and the launch started it apart from itself. Fixed: maximised with its title bar, started by the launch, so Ctrl-C closes it; CLOSE in the header (EXIT since 2026-12-10). A window from before the fix is still such a window: close it with Alt+F4 |
| A section opened in a new tab showed the whole dashboard again (2026-12-10) | The tabs linked to the whole dashboard. Fixed: a tab's link opens its section alone (`?view=section`) |
| MAPPING says `not published (/map)` (or another of its topics) | RTAB-Map or the costmap node does not run, or publishes under another name: set `map_topic`, `global_costmap_topic`, `local_costmap_topic`, `map_cloud_topic`, `map_path_topic` or `odometry_topic` |
| "MAP UP needs the rover's pose in map or odom: shown ahead up" | TF does not connect `map` or `odom` to `base_link`: the odometry or the mapping does not run |
| The launch prints `A DASHBOARD WINDOW FROM AN EARLIER START IS STILL OPEN`, and Ctrl-C leaves the window open | A window from an earlier start holds the profile folder and got the page. Close it (Alt+F4) and start again |
| `terminate called without an active exception` after Ctrl-C; the dashboard's exit code 134 (under a launch "process has died [exit code -6]") | Its ROS thread was still inside rclpy's C++ code when Python ended, about once in nine stops. Fixed: the thread is waited for |
| Chrome's own messages (graphics, D-Bus) among the rover's in the launch's terminal | ros2 launch shows a child's error output on the screen unless told otherwise. Fixed: they go to `dashboard_window-*` files in the launch's log folder |
| Stopping a recording made the page reconnect (`Hub.answer() got multiple values for argument 'reason'` in the log) | The recording's summary has a `reason` of its own. Fixed: the summary goes under `recording` in the answer |
| Picture streams stayed on after a page was left quickly, or the drive video dropped out for a moment going from CAMERA to TRAVERSAL | A page switched off on leaving what the next page had just asked for. Fixed: on leaving, a page switches off only what no page shown still wants |
| TRAVERSAL's RATE choice refused ("unknown setting") or shown empty | The change of 2026-12-09 had taken `rate.drive_video` out of the browser's settings. Fixed |
| The CAMERA page's D455 tile has no picture | The D455 driver does not run or does not publish its colour picture (`/camera/camera/color/image_raw`). `bench.launch.py` starts it |
| A CAMERA tile 3 to 6 keeps "Waiting for a camera" with a camera plugged in | The cameras node does not run (`traversal.launch.py` with `more_cameras:=false`, or `bench.launch.py` with `cameras:=false`), takes it for the drive camera, or the USB controller has no bandwidth left for it ("gives no picture" in the node's log) |
| `rover_dashboard cannot start: No module named 'uvicorn'` (or `fastapi`, `wsproto`) | The apt packages of [Install](#install) are missing |
| The page loads but the header stays on CONNECTING or DISCONNECTED; the dashboard's terminal shows `TypeError: As of 3.10, the *loop* parameter was removed from Lock()` | uvicorn chose `python3-websockets` 9.1, which does not work with Python 3.10: no WebSocket opens at all. Fixed: the backend tells uvicorn to use wsproto. A dashboard started from a build older than this fix has to be stopped and started again |
| `dashboard_check` ends with `FAIL` and the same `Lock()` text, exit status 2 | Same package, on the client's side. Fixed: the tool has its own small WebSocket client and needs no package |
| The 10 server tests passed and still no browser could connect | Starlette's test client opens no socket, so it never met the fault above. [test_server_live.py](test/test_server_live.py) starts the real server for that reason |
| "Browsers connected" stayed at 1 after the browser had gone | uvicorn's wsproto layer does not tell the application when a connection closes without a goodbye. Fixed: the rover closes a connection it has not heard from for 10 s |
| After `kill -9` and a new start every component reads Disconnected or "no messages", although `ros2 topic hz` shows the topics | Seen once in ten hard kills, cause not found ([Hard kills](#hard-kills-of-the-dashboard)). The page now shows a red banner. Stop the dashboard with Ctrl-C and start it again |
| The page answers "not found" although `web/index.html` exists | After `colcon build --symlink-install` the installed frontend is links into the source tree, and the static-file server serves nothing that leaves its folder through a link. Fixed: the backend hands it the folder the links lead to. If it returns, check `web_root` |
| "The backend runs, but the frontend is not built" | No `index.html`: run the frontend build, then `colcon build` |
| `Couldn't parse parameter override rule: '-p audit.folder:='` | An empty value cannot be given on the command line like this. Write `-p audit.folder:="''"`, or set it in the parameter file |
| Bearing of a detection far off (an object straight ahead at -158 degrees) | The detector reports in the camera's optical frame (z ahead). Fixed: positions are taken into `base_link` or the camera's body frame through TF; without a transform no bearing is shown |
| "not shown, no transform: ..." in a top-down view | TF does not connect that layer's frame to the rover. On a bench that is the truth; on the rover check the static transforms |
| With a small budget no picture ever arrived | A picture larger than the whole token bucket never found it full, because small frames kept emptying it. Fixed by the sharing rule of [The budget](#the-budget) |
| Pictures stop for a browser, overview goes on, "held: link" counts up | The link is slower than what is sent, or the browser tab is in the background and reports rarely. Lower the budget; bring the tab to the front |
| Depth picture all orange and red, full of black dots, flickering (first version, before 2026-12-07) | The colours ran evenly from 0.3 to 8 m, so nearly everything on the table was red and orange, and every pixel was shown as measured. Fixed: [the depth picture](#the-depth-picture) is cleaned and coloured on a log scale |
| Depth picture blotchy: a near person in bands of colour, smears and streaks, pixels dragging behind when the camera moved | The second version fitted its colours to the view, so most of them went to the 0.35 to 0.5 m of a person close to the camera and its noise became bands; it smeared holes at a quarter of the resolution; a pixel followed its past for 0.2 s and kept a lost depth for 0.5 s. Rewritten: fixed colours on a log scale, holes filled from the camera's geometry, measured pixels at full resolution, nothing held ([the depth picture](#the-depth-picture)) |
| Depth picture with a black "ghost" beside a near hand, a black band down the left side, jagged edges | The D455 measures from its left lens: on the left of a near thing lies a strip the right lens cannot see, and down the picture's left side a band that only one lens sees. Both have no depth and were left black, and the picture went out at 424 x 240. Fixed: the shadow takes the depth it hides, the band the depth beside it, and the picture goes out at 848 x 480 ([the depth picture](#the-depth-picture)) |
| Pictures choppy, 2 to 3 a second on the bench | Three pictures shared the 2 Mbit/s that is meant for the radio link, and the detector drew only 2 pictures a second. Fixed on the bench: 20 Mbit/s, 15 pictures a second, the detector 10 (5 on the rover); a depth picture is now 12 kB at 848 x 480 instead of 35. On the rover switch on only the pictures that are needed |
| A depth or picture publisher of your own (a playback, a test) delivered 2 of its 15 frames a second | Fast DDS's shared-memory segment of 0.5 MB is too small for an image. Start that publisher with `FASTRTPS_DEFAULT_PROFILES_FILE=~/rover_ws/install/rover_bringup/share/rover_bringup/config/fastdds_large_data.xml`, as `d455.launch.py` does for the driver |
| After a reconnect the colour and depth pictures were off | A new connection starts with the default streams. Fixed: the page asks again for what it had switched on |
| TRAVERSAL reads "CANNOT DRIVE · rover_control is not installed" | Source `~/Rover_Motor_Driver/ros2_ws/install/setup.bash` before this workspace, and start again |
| "keys refused: another browser drives (address)" | One browser drives at a time; the other's keys count again 0.5 s after its last report |
| Drive camera at 15 pictures a second although the camera offers 30 | With one V4L2 buffer the camera has nowhere to put the next picture while one is read, and every second one is lost. Fixed: two buffers |
| The camera's `exposure_dynamic_framerate` stayed off after Ctrl-C | A second Ctrl-C (ros2 launch passes one on) cut the node's clean-up short. Fixed: the setting is put back first and further signals are ignored while it cleans up; the node now leaves the setting alone unless `camera_steady_rate:=true`. After `kill -9`: `v4l2-ctl -d /dev/videoN -c exposure_dynamic_framerate=1` |
| Panorama FAILED, "too few of the pictures could be matched" | Turn slower or take more pictures, and point at a scene with detail. The pictures are kept |
| `pytest` collects 0 tests | A module-level `pytest.importorskip` skips the whole run on this machine. The tests use `pytest.mark.skipif` instead |
| `npx tsc`: `Uint8Array` is not a `BlobPart` | TypeScript 5.9 typing; pictures are copied into a fresh array before a `Blob` is made (`asBlob`) |
| Frontend test "agrees with the backend" fails after a protocol change | Regenerate the shared fixture: `source ~/rover_ws/install/setup.bash && cd ~/rover_ws/src/rover_dashboard && python3 test/test_frontend_agrees.py` |

## Code

| File | What it holds |
|---|---|
| [protocol.py](rover_dashboard/protocol.py) | frame layout, stream table, request parsing. No ROS |
| [streams.py](rover_dashboard/streams.py) | newest-item sources, token bucket, serving order, link guard. No ROS |
| [encoders.py](rover_dashboard/encoders.py) | JPEG, grid, maps made coarser, cloud and 3D map points, thumbnails. No ROS |
| [depth_picture.py](rover_dashboard/depth_picture.py) | the depth picture: librealsense's decimation, spatial, temporal and hole-filling filters and colouriser, the legend. No ROS |
| [cameras.py](rover_dashboard/cameras.py) | the CAMERA page's six tiles, recordings (the AVI writer), photos, the files on the rover. No ROS |
| [health.py](rover_dashboard/health.py) | Connected / Warning / Error / Disconnected from rate and age; the rule for "hears nothing". No ROS |
| [command_gate.py](rover_dashboard/command_gate.py) | mission mode, the lock, limits of requests, audit trail. No ROS |
| [recon_files.py](rover_dashboard/recon_files.py) | reading a run's files safely, the ZIP. No ROS |
| [system_stats.py](rover_dashboard/system_stats.py) | CPU, RAM, temperatures, GPU. No ROS |
| [drive.py](rover_dashboard/drive.py) | driving with rover_control's vehicle model: one driver, dead man, going away, quiet, read-outs. No ROS |
| [manipulator.py](rover_dashboard/manipulator.py) | the robot arm of the ARM page: joints named by parameter, enable, hold to move, one operator, the dead man. No ROS |
| [gps.py](rover_dashboard/gps.py) | the track, course, accuracy, targets of the map. No ROS |
| [science.py](rover_dashboard/science.py) | ABEx channels, sites, readings, photos, panoramas, the records and their ZIP. No ROS |
| [panorama.py](rover_dashboard/panorama.py) | stitching, cropping, the caption band. No ROS |
| [ros_side.py](rover_dashboard/ros_side.py) | the node: subscriptions, TF, parameters, what each stream is built from |
| [hub.py](rover_dashboard/hub.py) | per browser: receiving, checking, sending, letting go of a silent one. Needs no web server |
| [server.py](rover_dashboard/server.py) | FastAPI: static files, `/ws`, `/api/recon/...`, `/api/abex/...`, `/api/cameras/file`; the uvicorn server with wsproto |
| [dashboard_node.py](rover_dashboard/dashboard_node.py) | starts both halves, and stops them in order (the ROS thread is waited for) |
| [dashboard_check.py](rover_dashboard/dashboard_check.py) | the check tool |
| [frontend/src/](frontend/src/) | the page: `link/` (WebSocket, frames, store), `panels/` (the nine pages), `widgets/` (top-down view, pictures, cloud, timers, video, drive read-outs, GNSS map), `driving.ts` and `useDrive.ts` (the keys), `arm.ts` (the robot arm's keys and what is held of it), `geo.ts` (places on the globe), `cameras.ts` (the CAMERA page's names and downloads), `windows.ts` (windows, sections alone, full screen, EXIT), `pages.ts` (the pages and their former names), `mapping.ts` and `terrain.ts` (MAPPING's texts and map colours), `widgets/ExitDialog.tsx` (the question on EXIT) |
| [test/sim/dashboard_sim.launch.py](test/sim/dashboard_sim.launch.py) | the simulation test's perception side |
| [test/tools/topic_gaps.py](test/tools/topic_gaps.py) | the recorder of silences used for the kill test |
