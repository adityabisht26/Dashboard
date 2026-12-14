# The object map: every confirmed mission object of the current run.

# stamp: time this list was put together. frame_id: the map frame of all positions.
std_msgs/Header header

# Name of the run. The recon files of the run are in the folder of this name.
string run_id

# The confirmed objects, in the order of their ids. Empty while nothing has been confirmed.
MissionObject[] objects
