#!/usr/bin/env bash
# The rover's side of the dashboard, on the Jetson. Ctrl-C stops everything it started.
#
#   1. the bridge to the Teensy over Ethernet (VYOMI's teensy_bridge): /cmd_vel and /teensy/arm go to the
#      Teensy, its telemetry comes back on /teensy/status. It disarms the Teensy when it connects and never
#      arms by itself: arming is R on the page.
#   2. rover_node: telemetry on TCP port 5500, the cameras as H.264 video to the base station.
#   3. gps_reader: the GNSS receiver as /gps/fix. Which receiver, gps.port in the settings says: here the GPS
#      inside the rover's radio. It only reads.   GPS=0 ./start.sh leaves it out.
#
# Then, on the base station (the laptop):
#   source ~/Rover_Dashboard/install/setup.bash && ros2 launch rover_dashboard base.launch.py rover:=192.168.50.147
# and open http://127.0.0.1:8080 there.
#
# Each program runs with its own workspace sourced (VYOMI and Rover_Dashboard both hold rover_interfaces).
# The start script of the first dashboard (one program on the Jetson, v4l2_camera, USB Teensy) is start_old.sh.
set -Eeo pipefail
trap '' PIPE            # a closed terminal must not end this script before it has stopped its programs

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEENSY_HOST="${TEENSY_HOST:-192.168.50.136}"
# 184, not 8888. The Teensy's firmware (VYOMI, teensy/src/main.cpp) says `constexpr uint8_t TCP_PORT = 8888`,
# and 8888 does not fit in eight bits: what is left of it is 184, and that is the port the Teensy listens on
# (found on 2026-12-22: 8888 refused, 184 answered with the Teensy's "T" lines). Once the firmware says
# uint16_t and is flashed again, this goes back to 8888:  TEENSY_PORT=8888 ./start.sh
TEENSY_PORT="${TEENSY_PORT:-184}"
SETTINGS="${SETTINGS:-$HERE/rover_settings.yaml}"
children=()

stop_all() {
  trap - EXIT INT TERM HUP
  for pid in "${children[@]}"; do kill -INT "$pid" 2>/dev/null || true; done   # Ctrl-C to each, once: a clean stop
  for pid in "${children[@]}"; do wait "$pid" 2>/dev/null || true; done
  echo "all stopped" 2>/dev/null || true
}
trap stop_all EXIT INT TERM HUP

# setsid: Ctrl-C in this terminal reaches the programs through stop_all only, once each.
echo "+ Teensy bridge for $TEENSY_HOST:$TEENSY_PORT"
( source /opt/ros/humble/setup.bash
  source "$HOME/VYOMI/ros2_ws/install/setup.bash"
  exec setsid env --default-signal=INT,TERM "$HOME/VYOMI/ros2_ws/install/vyomi/lib/vyomi/teensy_bridge" \
    --ros-args -r __node:=vyomi_motor_bridge -p "host:=$TEENSY_HOST" -p "port:=$TEENSY_PORT" ) &
children+=("$!")

echo "+ rover_node with the settings of $SETTINGS"
( source /opt/ros/humble/setup.bash
  source "$HOME/Rover_Motor_Driver/ros2_ws/install/setup.bash"
  source "$HERE/install/setup.bash"
  exec setsid env --default-signal=INT,TERM "$HERE/install/rover_dashboard/lib/rover_dashboard/rover_node" \
    --config "$SETTINGS" --ros-args -r __node:=rover_dashboard ) &
children+=("$!")

if [[ "${GPS:-1}" == "1" ]]; then
  echo "+ gps_reader"
  ( source /opt/ros/humble/setup.bash
    source "$HERE/install/setup.bash"
    exec setsid env --default-signal=INT,TERM "$HERE/install/rover_dashboard/lib/rover_dashboard/gps_reader" \
      --config "$SETTINGS" --ros-args -r __node:=gps_reader ) &
  children+=("$!")
fi

wait -n "${children[@]}"
echo "one of the programs ended: stopping the others"
