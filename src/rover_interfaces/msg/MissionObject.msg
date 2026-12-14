# One mission object on the object map: something the detector recognised (a tool, a container, a sample
# rock) or a colour marker, seen often enough to be believed, with its position on the map and on the globe.
# It is the same physical thing for the whole run: repeated sightings are merged into it.

uint8 GEO_NONE = 0              # latitude and longitude are not known; both are NaN
uint8 GEO_SERVICE = 1           # converted by the localisation (robot_localization, service toLL)
uint8 GEO_DATUM = 2             # approximation: flat-earth conversion around a datum given as a parameter

# stamp: time of the last sighting. frame_id: the map frame of `position`.
std_msgs/Header header

# Number of the object within its run, given when the object is confirmed, counted from 1. It never changes
# and is never reused in that run.
uint32 id

# Class as the detector names it, for example "hammer". Colour markers are "marker_<colour>".
string class_name

# Highest detector score among the sightings merged into this object, 0 .. 1.
float32 confidence

# Position in header.frame_id (m): the filtered mean of the sightings. It is the middle of the surface the
# camera saw, not the middle of the object.
geometry_msgs/Point position

# Covariance of the position (m^2), 3 x 3, row-major, axes x y z of header.frame_id. Camera noise only: it
# does not include the error of the localisation that placed the rover on the map.
float64[9] covariance

# WGS 84, decimal degrees. NaN when geo_source is GEO_NONE.
float64 latitude
float64 longitude

# Where latitude and longitude come from: one of the GEO_ constants.
uint8 geo_source

# Number of sightings merged into this object.
uint32 observation_count

# Time of the first and of the last sighting.
builtin_interfaces/Time first_seen
builtin_interfaces/Time last_seen

# Absolute path, on the computer that runs the object map, of the best photograph of the object.
# Empty while there is none.
string snapshot_path
