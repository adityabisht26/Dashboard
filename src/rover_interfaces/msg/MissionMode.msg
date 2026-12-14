# The mode of the mission, as the rover's mission software (or the operator, before the autonomous stage)
# has set it. Whoever publishes it publishes it on change and keeps the last one for late subscribers
# (transient local).

uint8 TELEOP = 0                # the rover is driven by the operator
uint8 RECON = 1                 # stage 1: the operator drives, the rover collects the object map
uint8 AUTONOMOUS = 2            # stage 2: the rover acts by itself. The dashboard backend accepts nothing
                                # from the browser that would change anything on the rover.

# stamp: time the mode was set. frame_id: not used.
std_msgs/Header header

# One of the constants above.
uint8 mode

# Who set it, for the record: for example "mission_executive" or "operator".
string source
