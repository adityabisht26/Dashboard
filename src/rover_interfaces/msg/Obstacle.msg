# One geometric obstacle: a group of sensor returns that belong together.
# It says where something is and how large it looks from the sensor. It never says what the thing is.

uint8 SOURCE_LIDAR = 1          # seen by the 2D lidar only
uint8 SOURCE_DEPTH = 2          # seen by the depth camera only
uint8 SOURCE_BOTH = 3           # seen by both; set only by sensor fusion

uint8 KIND_RAISED = 0           # something stands in the way: a step, a wall, a rock, ground too steep or rough
uint8 KIND_DROP = 1             # the ground is missing or falls away: an edge, a ditch, ground the sensor
                                # should see and does not. Only the depth camera reports this kind.

# Time of the measurement and the frame of every position below (base_link on the rover).
std_msgs/Header header

# Number of this obstacle inside its ObstacleArray, counted from 0. It is not a track: the same physical
# obstacle can have another id in the next message.
uint32 id

# Which sensor measured it: one of the SOURCE_ constants.
uint8 source

# What kind of obstacle it is, by geometry alone: one of the KIND_ constants.
uint8 kind

# Mean position of the obstacle's points (m). This is the middle of the surface the sensor sees, which is
# the side facing the sensor, not the middle of the object.
geometry_msgs/Point centroid

# Covariance of the centroid (m^2), 3 x 3, row-major, axes x y z of header.frame_id. Sensor noise only: it
# does not include the error of the sensor's mounting or the part of the obstacle the sensor cannot see.
# A 2D lidar measures nothing at right angles to its scan plane, so its matrix has no spread in that direction
# and cannot be inverted: compare lidar obstacles with others in the horizontal plane only.
float64[9] covariance

# Size of the box around the points along the x, y and z axes of header.frame_id (m).
# A component the sensor cannot measure is 0: a 2D lidar reports extent.z = 0.
# For KIND_DROP, extent.z is how far the ground falls where the sensor sees the lower ground, and 0 where it
# does not (the drop is then at least as deep as the sensor can tell, and may be bottomless).
geometry_msgs/Vector3 extent

# Horizontal distance (in the x-y plane) from the origin of header.frame_id to the nearest and to the
# farthest point of the obstacle (m).
float32 min_range
float32 max_range

# Direction of the centroid seen from the origin of header.frame_id (rad): atan2(y, x).
# 0 is straight ahead, positive is to the left.
float32 bearing

# Size of the obstacle across that direction (m): the spread of its points at right angles to the bearing.
float32 width

# Number of sensor returns in the obstacle.
uint32 point_count
