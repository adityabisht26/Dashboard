"""What each telemetry stream is made from: one function per stream, called by rover_node.py when the stream's
turn has come for a base station.

Each build_<stream>(node, link) returns (stamp, description, payload) or None when there is nothing (new) to
send. `node` is the RoverNode: node.newest holds the newest message of each topic, node.documents what the ROS
thread prepared (the documents that need TF or the ROS graph), node.cfg the settings. JSON streams are sent at
their rate whatever they hold; pictures, grids and clouds only when their topic brought a new message.
"""
import math
import socket
import time

import numpy as np

from rover_dashboard import config, encoders, protocol, values

VERSION = '0.2.0'


def fresh(node, key, limit_s=None):
    """(newest message of a topic, its stamp), or (None, 0.0) when there is none or it is too old."""
    entry = node.newest.get(key)
    limit_s = node.cfg['health.lost_s'] if limit_s is None else limit_s
    if entry is None or time.monotonic() - entry[2] > limit_s:
        return None, 0.0
    return entry[0], entry[1]


def unsent(node, link, stream, key, limit_s=None):
    """Like fresh(), but only a message this base station has not been sent for this stream yet."""
    entry = node.newest.get(key)
    if entry is None or link.sent_version.get(stream) == entry[2]:
        return None, 0.0
    message, stamp = fresh(node, key, limit_s)
    if message is not None:
        link.sent_version[stream] = entry[2]
    return message, stamp


def document(node, name):
    entry = node.documents.get(name)
    return None if entry is None else (entry[1], None, entry[0])


def build_status(node, link):
    cfg, now = node.cfg, time.monotonic()
    health_document = node.documents.get('health')
    return time.time(), None, {
        'time': round(time.time(), 3), 'mode': node.gate.mode, 'mode_source': node.gate.source,
        'mode_since': round(node.gate.since, 1), 'read_only': node.gate.read_only,
        'health': health_document[0] if health_document else None,
        'settings': {name: cfg[name] for name in config.SETTINGS},
        'audit': {'written': node.audit.written, 'lost': node.audit.lost, 'problem': node.audit.problem},
        'video': {stream: camera.report() for stream, camera in node.cameras.items()},
        'rover': {'host': socket.gethostname(), 'version': VERSION, 'uptime_s': round(now - node.started),
                  'bases': [other.peer for other in node.links],
                  'telemetry_bps': round(link.rate.read(now)[1])},
    }


def build_drive(node, link):
    return document(node, 'drive')


def build_manipulator(node, link):
    return document(node, 'manipulator')


def build_poses(node, link):
    return document(node, 'poses')


def build_mapping(node, link):
    return document(node, 'mapping')


def build_gps(node, link):
    return document(node, 'gps')


def build_science(node, link):
    return document(node, 'science')


def build_cameras(node, link):
    return document(node, 'cameras')


def build_diagnostics(node, link):
    return document(node, 'diagnostics')


def build_obstacles(node, link):
    """The depth camera's obstacles (raised ones, drops) and the no-go cells of the detector."""
    document = {'terrain': None, 'no_go': None}
    message, stamp = fresh(node, 'terrain_obstacles')
    if message is not None:
        document['terrain'] = {'frame': message.header.frame_id, 'degraded': bool(message.degraded),
                               'rows': values.obstacle_rows(message), 'closest': values.closest(message)}
    points, _ = fresh(node, 'no_go_points', node.cfg['health.stale_s'] + 1.0)
    if points is not None:
        cell = node.cfg['no_go.cell_m']
        document['no_go'] = {'frame': points.header.frame_id, 'cell_m': cell,
                             'cells_cm': encoders.cells(values.cloud_fields(points, ('x', 'y')), cell)}
    return stamp, None, document


def build_objects(node, link):
    document = {'map': None, 'markers': None, 'sightings': None}
    newest = 0.0
    message, stamp = fresh(node, 'object_map', 1e9)
    if message is not None:
        newest = stamp
        document['map'] = {'run': message.run_id, 'frame': message.header.frame_id, 'objects': [{
            'id': o.id, 'cls': o.class_name, 'conf': values.r2(o.confidence),
            'x': values.r2(o.position.x), 'y': values.r2(o.position.y), 'z': values.r2(o.position.z),
            'sigma': values.r2(math.sqrt(max(o.covariance[0], o.covariance[4], 0.0))),
            'lat': protocol.clean(o.latitude, 7), 'lon': protocol.clean(o.longitude, 7), 'geo': o.geo_source,
            'n': o.observation_count, 'first': round(values.seconds(o.first_seen), 1),
            'last': round(values.seconds(o.last_seen), 1), 'photo': bool(o.snapshot_path),
        } for o in message.objects]}
    for name, key in (('markers', 'markers'), ('sightings', 'objects_3d')):
        message, stamp = fresh(node, key, node.cfg['health.stale_s'] + 1.0)
        if message is not None:
            newest = max(newest, stamp)
            document[name] = values.detections_3d(message, node.sighting_places.get(message.header.frame_id))
    return newest, None, document


def build_costmap(node, link):
    message, stamp = fresh(node, 'local_costmap')
    if message is None:
        return stamp, None, {'grid': None}
    info = message.info
    cells = np.frombuffer(message.data, dtype=np.int8)
    return stamp, None, {'grid': {
        'frame': message.header.frame_id, 'w': info.width, 'h': info.height,
        'res': round(info.resolution, 4), 'x': round(info.origin.position.x, 3),
        'y': round(info.origin.position.y, 3), 'lethal': int((cells >= 100).sum()),
        'runs': encoders.runs(cells)}}


def build_terrain_grid(node, link):
    message, stamp = unsent(node, link, 'terrain_grid', 'terrain_grid')
    if message is None:
        return None
    info = message.info
    description = {'frame': message.header.frame_id, 'w': info.width, 'h': info.height,
                   'res': round(info.resolution, 4), 'x': round(info.origin.position.x, 3),
                   'y': round(info.origin.position.y, 3), 'unknown': encoders.UNKNOWN}
    return stamp, description, encoders.grid_png(message.data, info.width, info.height)


def build_grid(node, link, stream):
    """The map or the global costmap as a PNG of one byte per cell (255 unknown), at most
    mapping.max_cells a side. A map is not live video: an old one is sent all the same."""
    message, stamp = unsent(node, link, stream, stream, 1e9)
    if message is None:
        return None
    info = message.info
    cells, width, height, factor = encoders.coarser(np.frombuffer(message.data, dtype=np.int8), info.width,
                                                    info.height, node.cfg['mapping.max_cells'])
    description = {'frame': message.header.frame_id, 'w': width, 'h': height,
                   'res': round(info.resolution * factor, 4), 'x': round(info.origin.position.x, 3),
                   'y': round(info.origin.position.y, 3), 'unknown': encoders.UNKNOWN, 'factor': factor,
                   'of': [info.width, info.height], 'yaw': round(values.yaw_of(info.origin.orientation), 4)}
    return stamp, description, encoders.grid_png(cells, width, height)


def build_map_grid(node, link):
    return build_grid(node, link, 'map_grid')


def build_global_costmap(node, link):
    return build_grid(node, link, 'global_costmap')


def build_map_cloud(node, link):
    """RTAB-Map's 3D map, at most mapping.cloud_points of its points (an old one is sent all the same)."""
    message, stamp = unsent(node, link, 'map_cloud', 'map_cloud', 1e9)
    if message is None:
        return None
    points, description = encoders.map_points(values.cloud_fields(message, ('x', 'y', 'z')),
                                              node.cfg['mapping.cloud_points'])
    description.update({'frame': message.header.frame_id, 'axes': 'as the frame: x ahead, y left, z up'})
    return stamp, description, points.tobytes()


def build_detections(node, link):
    message, stamp = unsent(node, link, 'detections', 'detections_image')
    if message is None:
        return None
    data, description = encoders.jpeg_again(message.data, node.cfg['jpeg.height'], node.cfg['jpeg.quality'])
    return stamp, description, data


def build_rgb(node, link):
    message, stamp = unsent(node, link, 'rgb', 'colour_image')
    if message is None:
        return None
    image = encoders.picture(message.height, message.width, message.encoding, message.step, message.data)
    data, description = encoders.jpeg(image, node.cfg['jpeg.height'], node.cfg['jpeg.quality'])
    return stamp, description, data


def build_depth(node, link):
    message, stamp = unsent(node, link, 'depth', 'depth_image')
    if message is None:
        return None
    cfg = node.cfg
    depth = encoders.picture(message.height, message.width, message.encoding, message.step, message.data)
    coloured, description = node.depth_picture.make(
        depth, cfg['depth.unit_m'], stamp if stamp > 0.0 else time.monotonic(),
        decimation=cfg['depth.decimation'], spatial=cfg['depth.spatial'],
        spatial_alpha=cfg['depth.spatial_alpha'], spatial_delta=cfg['depth.spatial_delta'],
        spatial_iterations=cfg['depth.spatial_iterations'], temporal=cfg['depth.temporal'],
        temporal_alpha=cfg['depth.temporal_alpha'], temporal_delta=cfg['depth.temporal_delta'],
        persistence=cfg['depth.temporal_persistence'], hole_filling=cfg['depth.hole_filling'],
        scale=cfg['depth.scale'], min_m=cfg['depth.min_m'], max_m=cfg['depth.max_m'],
        colour_map=cfg['depth.colour_map'], rows=cfg['jpeg.height'], speckle_px=cfg['depth.speckle_px'])
    data, size = encoders.jpeg(coloured, cfg['jpeg.height'], cfg['jpeg.quality'])
    description.update(size)
    return stamp, description, data


def build_cloud(node, link):
    message, stamp = fresh(node, 'depth_image')
    info, _ = fresh(node, 'depth_info')
    if message is None or info is None:
        return None
    depth = encoders.picture(message.height, message.width, message.encoding, message.step, message.data)
    points, description = encoders.cloud_points(depth, node.cfg['depth.unit_m'], info.k[0], info.k[4],
                                                info.k[2], info.k[5], node.cfg['cloud.points'])
    description.update({'frame': message.header.frame_id, 'axes': 'x ahead, y left, z up, from the lens'})
    return stamp, description, points.tobytes()


def build_photo(node, link):
    """The small copy of one mission object's photograph that this base station does not have yet."""
    now = time.monotonic()
    if now - node.photos_checked > 1.0:             # which objects have a photograph, and which version
        node.photos_checked = now
        entry = node.newest.get('object_map')
        run, index = '', {}
        if entry is not None:
            run = entry[0].run_id
            for item in entry[0].objects:
                version = node.thumbnails.version(node.cfg['recon.root'], item.snapshot_path)
                if version is not None:
                    index[item.id] = (version, item.snapshot_path)
        node.photo_run, node.photo_index = run, index
    for number, (version, path) in node.photo_index.items():
        if link.photos_sent.get((node.photo_run, number)) == version:
            continue
        link.photos_sent[(node.photo_run, number)] = version
        made = node.thumbnails.get(node.cfg['recon.root'], path)
        if made is None:
            continue
        return made[0], dict(made[2], id=number, run=node.photo_run, version=made[0]), made[1]
    return None


# stream: the function that makes its newest item
BUILDERS = {
    'status': build_status,
    'drive': build_drive,
    'manipulator': build_manipulator,
    'poses': build_poses,
    'mapping': build_mapping,
    'gps': build_gps,
    'science': build_science,
    'cameras': build_cameras,
    'diagnostics': build_diagnostics,
    'obstacles': build_obstacles,
    'objects': build_objects,
    'costmap': build_costmap,
    'terrain_grid': build_terrain_grid,
    'map_grid': build_map_grid,
    'global_costmap': build_global_costmap,
    'map_cloud': build_map_cloud,
    'detections': build_detections,
    'rgb': build_rgb,
    'depth': build_depth,
    'cloud': build_cloud,
    'photo': build_photo,
}


def build(node, stream, link):
    """The frame of the newest item of a stream for this base station, or None when there is nothing (new)
    to send. One bad message must not stop the stream: the fault is logged once and the stream goes on."""
    try:
        built = BUILDERS[stream](node, link)
        if built is None:
            return None
        node.problems.pop(stream, None)
        stamp, description, payload = built
        if protocol.STREAMS[stream][1] == protocol.KIND_JSON:
            return protocol.pack_json(stream, node.next_sequence(stream), stamp, payload)
        return protocol.pack(stream, node.next_sequence(stream), stamp, description, payload)
    except Exception as exc:        # noqa: B902
        if node.problems.get(stream) != repr(exc):
            node.problems[stream] = repr(exc)
            node.log.error('stream "%s" cannot be built: %r' % (stream, exc))
        return None
