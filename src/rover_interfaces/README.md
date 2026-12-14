# rover_interfaces

Messages of the perception software that no standard ROS message covers. `ament_cmake`, because messages
cannot be generated from a Python package.

| Message | Content | Published on |
|---|---|---|
| [Obstacle](msg/Obstacle.msg) | One geometric obstacle: its kind (something raised, or a drop), centroid with covariance, size, nearest and farthest distance, bearing, width, number of returns, and which sensor saw it | inside `ObstacleArray` |
| [ObstacleArray](msg/ObstacleArray.msg) | The obstacles of one measurement, with a `degraded` flag | `/perception/terrain/obstacles` (rover_depth_camera, Phase 4). Until 2026-12-10 also `/perception/lidar/obstacles` (rover_lidar) and `/perception/fused_obstacles` (rover_sensor_fusion), retired with the lidar |
| [MissionObject](msg/MissionObject.msg) | One mission object of the object map: its number in the run, class, confidence, position in the map frame with covariance, latitude and longitude (WGS 84) and how they were worked out, number of sightings, first and last time seen, path of its best photograph | inside `MissionObjectArray` |
| [MissionObjectArray](msg/MissionObjectArray.msg) | The confirmed objects of a run, with the run's name | `/perception/object_map` (rover_tracking, Phase 5) |
| [MissionMode](msg/MissionMode.msg) | The mission mode: `TELEOP` (0), `RECON` (1) or `AUTONOMOUS` (2), and who set it | `/mission/mode`, published by the mission software when there is one; read by rover_dashboard (Phase 7) |

Every field is documented in the `.msg` file. An obstacle is anonymous: it carries no class, and its `id` is
only its number within one message.

`kind` was added in Phase 4. `KIND_RAISED` (0) is every step, slope or rough patch of the depth camera (and
was everything the retired lidar reported); `KIND_DROP` (1) is ground that is missing or falls away, which only the
depth camera reports. For a drop, `extent.z` is its depth where the camera sees the lower ground, else 0.
A node built against the message without `kind` has to be rebuilt.

`source` still has the values of the lidar and the fusion, `SOURCE_LIDAR` (1) and `SOURCE_BOTH` (3). Since the
lidar was taken off on 2026-12-10 nothing sets them, and every obstacle is `SOURCE_DEPTH` (2). They were left
in the message on purpose: taking them out changes nothing on the wire, but every package that uses the
message would have to be rebuilt, and the two numbers are not to be given another meaning.

`MissionObject` and `MissionObjectArray` were added in Phase 5. Three things to know when reading them:

- `latitude` and `longitude` are NaN when no position on the globe could be worked out. `geo_source` says
  which it was: `GEO_NONE` (0), `GEO_SERVICE` (1, the `toLL` service of robot_localization) or `GEO_DATUM`
  (2, an approximation from a configured datum). A dashboard should show the difference.
- `covariance` is the 3 x 3 covariance of the position, row by row, in m². It includes an allowance for
  the error of the map itself, so it does not shrink to nothing for an object seen many times.
- `id` starts at 1 and is never reused within a run; `snapshot_path` is empty until a photograph exists.

`MissionMode` was added in Phase 7. Nothing in this workspace publishes it yet: the dashboard listens for it
(reliable, transient local, so the last mode reaches a late starter) and locks its controls while the mode
is `AUTONOMOUS`. Until a mission node exists the mode is the dashboard's own parameter
([rover_dashboard](../rover_dashboard/README.md#mission-mode-and-command-lock)).

## Build and look at a message

```bash
cd ~/rover_ws && source /opt/ros/humble/setup.bash && colcon build --symlink-install --packages-select rover_interfaces
source ~/rover_ws/install/setup.bash && ros2 interface show rover_interfaces/msg/Obstacle
```

After a change to a `.msg` file, rebuild this package and every package that uses it, and restart the nodes.
