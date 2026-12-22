// What the JSON streams carry: see rover_dashboard/rover_node.py (the rover) and base_server.py (the base station).

export type State = 'connected' | 'warning' | 'error' | 'disconnected';
export type Mode = 'TELEOP' | 'RECON' | 'AUTONOMOUS';

export interface Hello {
  title: string;
  version: string;
  protocol: number;
  streams: Record<string, [number, number]>;
  switchable: string[];
  modes: Mode[];
  settings: Record<string, [number, number]>;
  remote: Record<string, [number, number, string]>;
  frames: { base_frame: string; odom_frame: string; map_frame: string; camera_frame: string };
  /** topics the TRAVERSAL and ABEX pages name */
  topics?: { drive_video: string; gps: string; cmd_vel: string };
  /** this browser as the rover knows it: the driver in the drive telemetry is one of these */
  you?: string;
  /** address:port of the rover's link, as the base station was started with it */
  rover?: string;
  /** the six tiles of the CAMERA page, in their order */
  cameras?: CameraTile[];
}

export interface CameraTile {
  stream: string;
  label: string;
  topic: string;
}

export interface TopicRow {
  key: string;
  topic: string;
  state: State;
  text: string;
  hz: number | null;
  expected: number;
  age: number | null;
  publishers: number;
  latency_ms: number | null;
  count: number;
}

export interface TransformRow {
  parent: string;
  child: string;
  needed_by: string;
  ok: boolean;
  age: number | null;
}

export interface Health {
  components: Record<string, { state: State; text: string }>;
  topics: TopicRow[];
  transforms: TransformRow[];
  remote: Record<string, number | null>;
  unheard?: string; // not empty: the backend receives nothing from the nodes that are there
}

/** One stream as this browser gets it. */
export interface OutletStatus {
  on: boolean;
  bps: number;
  fps: number;
  cap: number | null; // most frames per second the rover sends of it (its rate.<stream>); null for video
}

/** The base station's connection to the rover (base_server.py). */
export interface RoverLink {
  connected: boolean;
  address: string;
  text: string; // 'connected', or in words why not and what to look at
  attempts: number;
  connected_s: number | null;
  rtt_ms: number | null; // round trip of a ping to the rover
  status_age_s: number | null;
  bps: number; // telemetry arriving from the rover
}

/** One camera's video: what the rover says of it, and how it arrives at the base station. */
export interface VideoState {
  // the rover's half (absent while the rover is not heard)
  state?: 'off' | 'starting' | 'on' | 'failed' | 'waiting' | 'no camera';
  text?: string;
  source?: string;
  name?: string;
  encoder?: string;
  camera_fps?: number;
  camera_size?: [number, number] | null;
  height?: number | null;
  fps?: number | null;
  kbps?: number | null;
  to?: string;
  command?: string; // the GStreamer command the rover runs for it
  tried?: Record<string, string>; // encoders that did not work on the rover, and why
  // the base station's half
  port: number;
  receiving: boolean;
  rx_fps: number;
  rx_command: string;
  rx_text: string; // not empty: what is wrong, in words
}

export interface Status {
  time: number;
  mode: Mode;
  mode_source: string;
  mode_since: number;
  read_only: boolean;
  health: Health | null;
  link: {
    rover: RoverLink;
    clients: number;
    streams: Record<string, OutletStatus>;
  };
  settings: Record<string, number>;
  audit: { written: number; lost: number; problem: string };
  video: Record<string, VideoState>;
  rover?: { host: string; version: string; uptime_s: number; bases: string[]; telemetry_bps: number };
}

export interface NodeReport {
  name: string;
  level: number;
  message: string;
  age: number | null;
  values: [string, string][];
}

export interface Diagnostics {
  nodes: NodeReport[];
  inputs: { stream: string; subscribed: boolean; hz: number | null }[];
  system: {
    cpu: number;
    cores: number[];
    ram_used_mb: number;
    ram_total_mb: number;
    swap_used_mb: number;
    swap_total_mb: number;
    temperatures: Record<string, number>;
    gpu: { load: number; temperature?: number; memory_used_mb?: number; memory_total_mb?: number; source: string } | null;
    backend: { cpu: number; ram_mb: number };
    uptime_s: number;
  };
}

export type Planar = [number, number, number];
export interface Poses {
  base: string;
  base_in: Record<string, Planar | null>; // the rover in the fixed frames
  in_base: Record<string, [number, number, number, number] | null>; // the sensors on the rover: x, y, z, yaw
}

// x, y, z, size x, size y, size z, nearest range, bearing (deg), width, source, kind
export type ObstacleRow = [number, number, number, number, number, number, number, number, number, number, number];
export interface Closest {
  range: number;
  bearing: number;
  source: number;
  kind: number;
}
export interface ObstacleList {
  frame: string;
  degraded: boolean;
  rows: ObstacleRow[];
  closest: Closest | null;
}
export interface NoGo {
  frame: string;
  cell_m: number;
  cells_cm: number[]; // cell centres [x, y, x, y, ...] in centimetres
}
/** The depth camera's obstacles (rover_depth_camera) and the detector's no-go cells. */
export interface Obstacles {
  terrain: ObstacleList | null;
  no_go: NoGo | null;
}
export interface Costmap {
  grid: { frame: string; w: number; h: number; res: number; x: number; y: number; lethal: number; runs: number[] } | null;
}

export interface MissionObject {
  id: number;
  cls: string;
  conf: number;
  x: number;
  y: number;
  z: number;
  sigma: number | null;
  lat: number | null;
  lon: number | null;
  geo: number;
  n: number;
  first: number;
  last: number;
  photo: boolean;
}
export interface Sighting {
  cls: string;
  score: number;
  x: number;
  y: number;
  z: number;
  range: number | null;
  bearing: number | null;
}
// frame: the frame x, y, z and the bearing are in (the rover's, or the camera's body frame on a bench);
// when TF has no way there it is reported_in itself and there is no bearing
export interface Sightings {
  frame: string;
  reported_in: string;
  rows: Sighting[];
}
export interface Objects {
  map: { run: string; frame: string; objects: MissionObject[] } | null;
  markers: Sightings | null;
  sightings: Sightings | null;
}

export interface GridDescription {
  frame: string;
  w: number;
  h: number;
  res: number;
  x: number;
  y: number;
  unknown: number;
  /** the map and the global costmap: cells of the grid as published per cell sent (1 = as published) */
  factor?: number;
  /** the map and the global costmap: width and height as published */
  of?: [number, number];
}
export interface PictureDescription {
  w: number;
  h: number;
  valid?: number;
  near_m?: number;
  far_m?: number;
  /** depth pictures: 'dynamic' (colours spread over the depths in view) or 'fixed' (depth.min_m .. depth.max_m) */
  scale?: string;
  /** depth pictures: depths (m) evenly along the colours, near first */
  ticks?: number[];
  /** depth pictures: colours of the bar, near first */
  bar?: string[];
}
export interface PhotoDescription {
  w: number;
  h: number;
  id: number;
  run: string;
  version: number;
}
export interface CloudDescription {
  n: number;
  scale_m: number;
  stride: number;
  frame: string;
}

// ---- the MAPPING page: RTAB-Map's odometry, map, path and 3D map, Nav2's costmaps ----

export interface MapCloudDescription {
  n: number;
  of: number; // points of the 3D map as published
  scale_m: number;
  low?: [number, number, number];
  high?: [number, number, number];
  frame: string;
}
export interface OdometryRow {
  frame: string;
  child: string;
  x: number;
  y: number;
  z: number;
  yaw: number; // degrees
  speed: number; // m/s ahead
  turn: number; // degrees per second, left positive
  lost: boolean; // RTAB-Map's odometry has lost track (it then sends zeros with a variance of 9999)
  lost_s?: number; // for how long
  age: number;
}
export interface GridSummary {
  frame: string;
  w: number;
  h: number;
  res: number;
  known: number;
  occupied: number;
  known_m2: number;
  occupied_m2: number;
}
export interface MapPart {
  topic: string;
  publishers: number;
  subscribed: boolean; // the map and the global costmap are read only while a browser wants them
  age: number | null; // s since the newest arrived; null = none has
  grid?: GridSummary | null;
  points?: number | null;
}
export interface Mapping {
  odometry: OdometryRow | null;
  path: { frame: string; n: number; length_m: number; points_cm: number[] } | null;
  maps: { map: MapPart; global: MapPart; local: MapPart; cloud: MapPart };
  topics: { odometry: string; path: string };
  frames: { odom: string; map: string };
}

export interface Reply {
  t: string;
  id: number | null;
  ok: boolean;
  reason: string;
  [more: string]: unknown;
}

// ---- driving (rover_dashboard/drive.py, after rover_control's dashboard/model.py) ----

export type Level = 'good' | 'warn' | 'bad' | 'off';
/** name (L1 front left, L2 rear left, R1, R2), output and target as a fraction of full speed (-1 .. 1, null =
 *  not known), and the word for it (FORWARD, REVERSE, STOPPED, NO DATA) */
export type WheelRow = [string, number | null, number | null, string];
export interface DriveOn {
  available: true;
  link: string; // CONNECTED, ONE-WAY LINK, NO HEARTBEAT, NOT CONNECTED, LINK LOST, NO BRIDGE
  link_level: Level;
  transport: string;
  port: string;
  updated_s: number | null;
  round_trip_ms: number | null;
  heartbeat_hz: number | null;
  live: boolean;
  wheels: WheelRow[];
  state: string; // the Teensy's own: DISARMED, ARMED, RUN; '' without telemetry
  v: number | null;
  w: number | null;
  command: string;
  armed: boolean;
  notice: string;
  speed_percent: number;
  speed_level: number;
  levels: number;
  uptime_s: number | null;
  command_age_s: number | null;
  keyboard_s: number | null;
  sent: [number, number];
  publishing: boolean;
  driver: string; // the browser whose keys are down now, '' if none
  owner: string; // the browser that drove or armed last
  hold_s: number;
  max_linear: number;
  max_angular: number;
}
export type Drive = DriveOn | { available: false; reason: string };

// ---- GNSS (rover_dashboard/gps.py) ----

export interface Fix {
  located: boolean;
  lat: number | null;
  lon: number | null;
  alt: number | null; // as the receiver reports it
  status: number; // sensor_msgs/NavSatStatus: -1 no fix, 0 fix, 1 SBAS, 2 GBAS
  status_text: string;
  service: number;
  accuracy_m: number | null; // horizontal, 1 sigma, from the covariance
  vertical_m: number | null;
  covariance: string;
  stamp: number | null;
  age_s: number;
}
export interface Target {
  name: string;
  lat: number;
  lon: number;
  distance_m: number | null;
  bearing_deg: number | null;
}
export interface Gps {
  topic: string;
  count: number;
  fix: Fix | null;
  origin: [number, number] | null;
  track: [number, number][]; // decimetres east and north of the origin
  course_deg: number | null;
  speed_mps: number | null;
  targets: Target[];
  sites: [number, string, number, number][]; // ABEx sites with a position: number, name, lat, lon
}

// ---- ABEx (rover_dashboard/science.py) ----

export interface ScienceChannel {
  key: string;
  label: string;
  unit: string;
  required: boolean;
  topic: string;
  type: string;
  count: number;
  value: number | null;
  age_s: number | null;
  invalid: boolean;
}
export interface Placed {
  lat: number | null;
  lon: number | null;
  alt: number | null;
  accuracy_m: number | null;
  fix: string;
  fix_note: string;
}
export interface PanoramaRecord extends Placed {
  number: number;
  state: 'taking' | 'stitching' | 'done' | 'failed' | 'cancelled';
  frames: number;
  file: string;
  size: [number, number] | null;
  ratio: number | null; // width / height
  message: string;
  heading_deg: number | null;
  started: string;
}
export interface Site extends Placed {
  number: number;
  name: string;
  time: string;
  epoch: number;
  note: string;
  photos: string[];
  panoramas: PanoramaRecord[];
  readings: number;
}
export interface Science {
  channels: ScienceChannel[];
  expedition: string;
  folder: string;
  sites: Site[];
  readings: number;
  taking: { site: number; number: number; frames: number; seconds: number; interval_s: number; most: number } | null;
  problem: string;
}

// ---- the CAMERA page (rover_dashboard/cameras.py) ----

export interface Recording {
  stream: string;
  file: string; // the first file; a long recording goes on in name_2.avi, name_3.avi ...
  files: string[];
  seconds: number;
  frames: number;
  bytes: number;
  dropped: number; // pictures the disk could not take in time
  broken: number;
  fps: number | null;
  started: number; // epoch s, the rover's clock
  reason: string; // why it stopped by itself, or ''
}
export interface CameraSource {
  name?: string; // the camera's own name, as the cameras node reports it
  device?: string;
  text?: string;
  level?: number | null; // diagnostic_msgs level: 0 ok, 1 warning, 2 error
  topic: string;
  hz: number | null; // pictures per second arriving at the dashboard
}
export interface CameraPhoto {
  file: string;
  bytes: number;
  w: number;
  h: number;
  time: number;
}
export interface CameraFile {
  name: string;
  bytes: number;
  time: number; // epoch s
  kind: 'photo' | 'video';
  camera: string;
  busy: boolean; // being recorded: not yet to be fetched
}
export interface CameraTileState {
  stream: string;
  label: string;
  kind: string;
  source: CameraSource | null;
  recording: Recording | null;
  last: Recording | null;
  photo: CameraPhoto | null;
}
export interface Cameras {
  folder: string;
  free_gb: number | null;
  min_free_gb: number;
  tiles: CameraTileState[];
  files: CameraFile[]; // the newest
  count: number;
  bytes: number;
}

// ---- ARM page: the robot arm (rover_dashboard/manipulator.py) ----------------------------------------------

/** name, share of full speed sent now (-1 .. 1), direction held (-1, 0, 1), position as the arm reports it */
export type JointRow = [string, number, number, number | null];
export interface ManipulatorOff {
  available: false;
  reason: string;
  command_topic: string;
  state_topic: string;
  max_joints: number;
}
export interface ManipulatorOn {
  available: true;
  enabled: boolean;
  level: number;
  levels: number;
  joints: JointRow[];
  operator: string; // the browser that moves the arm now, '' for none
  owner: string; // the browser that enabled or moved it last
  hold_s: number;
  publishing: boolean;
  notice: string;
  state: 'reported' | 'none';
  command_topic: string;
  state_topic: string;
}
export type Manipulator = ManipulatorOn | ManipulatorOff;
