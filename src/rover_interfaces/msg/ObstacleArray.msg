# All obstacles found in one measurement of one sensor, or in one fusion step.

# Time of the measurement and the frame of all obstacles (the same as in each obstacle's own header).
std_msgs/Header header

# True when the result may be wrong or incomplete, for example a lidar scan taken while the rover was tilted
# beyond its limit, so that the scan plane may have hit the ground. The reason is in /diagnostics.
bool degraded

# The obstacles. Empty when the sensor saw none.
Obstacle[] obstacles
