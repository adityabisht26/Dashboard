"""From sensor data to the few bytes that cross the radio link.

    pictures        JPEG, shrunk to a set height
    depth           a picture like the others, made by depth_picture.py
    grids           PNG with one byte per cell (lossless and small), or run-length coded for JSON; a map larger
                    than a set number of cells a side is sent coarser, each cell the highest of those it covers
    point cloud     at most 5000 points of a depth image, int16 centimetres
    3D map          at most a set number of its points, int16 in units that fit the map's size

Vectorised NumPy and OpenCV, no loops over pixels or points, no ROS imports: the callers hand in arrays.
"""
import struct

import cv2
import numpy as np

UNKNOWN = 255                   # a grid cell without a value, in the PNG of a grid


def picture(height, width, encoding, step, data):
    """An image message as an array: BGR for colour, one channel for grey and depth (in its own unit)."""
    encoding = encoding.lower()
    kinds = {'rgb8': (np.uint8, 3), 'bgr8': (np.uint8, 3), 'rgba8': (np.uint8, 4), 'bgra8': (np.uint8, 4),
             'mono8': (np.uint8, 1), '8uc1': (np.uint8, 1), 'mono16': (np.uint16, 1), '16uc1': (np.uint16, 1),
             '32fc1': (np.float32, 1)}
    if encoding not in kinds:
        raise ValueError('image encoding "%s" is not handled' % encoding)
    kind, channels = kinds[encoding]
    item = np.dtype(kind).itemsize
    rows = np.frombuffer(data, dtype=kind).reshape(height, step // item)[:, :width * channels]
    if channels == 1:
        return rows
    image = rows.reshape(height, width, channels)
    if encoding == 'rgb8':
        return cv2.cvtColor(image, cv2.COLOR_RGB2BGR)
    if encoding == 'rgba8':
        return cv2.cvtColor(image, cv2.COLOR_RGBA2BGR)
    if encoding == 'bgra8':
        return cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    return image


def shrunk(image, height):
    """The image at that height, never enlarged."""
    if image.shape[0] <= height:
        return image
    width = max(2, int(round(image.shape[1] * height / image.shape[0] / 2.0)) * 2)
    return cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)


def jpeg(image, height, quality):
    """(JPEG bytes, description) of the image shrunk to that height."""
    small = shrunk(image, height)
    done, data = cv2.imencode('.jpg', small, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    if not done:
        raise ValueError('the picture could not be encoded')
    return data.tobytes(), {'w': int(small.shape[1]), 'h': int(small.shape[0])}


def jpeg_size(data):
    """(width, height) of a JPEG read from its header, or None. Nothing is decoded."""
    data = bytes(data[:65536]) if len(data) > 65536 else bytes(data)
    if data[:2] != b'\xff\xd8':
        return None
    position = 2
    while position + 9 < len(data):
        if data[position] != 0xff:
            return None
        marker = data[position + 1]
        if marker == 0xff:                          # fill byte
            position += 1
            continue
        if 0xd0 <= marker <= 0xd9 or marker == 0x01:        # markers without a length
            position += 2
            continue
        length = struct.unpack_from('>H', data, position + 2)[0]
        if 0xc0 <= marker <= 0xcf and marker not in (0xc4, 0xc8, 0xcc):
            height, width = struct.unpack_from('>HH', data, position + 5)
            return width, height
        position += 2 + length
    return None


def jpeg_again(data, height, quality):
    """A JPEG as it is when it is no taller than `height`, else decoded, shrunk and encoded again."""
    size = jpeg_size(data)
    if size is not None and size[1] <= height:
        return bytes(data), {'w': size[0], 'h': size[1]}
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError('the JPEG could not be read')
    return jpeg(image, height, quality)


def grid_bytes(data, width, height):
    """A grid of costs (-1 unknown, 0 .. 100) as uint8 rows with the far end at the top: the grid's last row
    comes first, so that a picture of it has +y up. Unknown becomes 255."""
    cells = np.asarray(data, dtype=np.int8).reshape(height, width)
    return np.where(cells < 0, UNKNOWN, cells).astype(np.uint8)[::-1]


def grid_png(data, width, height):
    """PNG bytes of a grid of costs, one grey byte per cell."""
    done, encoded = cv2.imencode('.png', grid_bytes(data, width, height), [cv2.IMWRITE_PNG_COMPRESSION, 6])
    if not done:
        raise ValueError('the grid could not be encoded')
    return encoded.tobytes()


def coarser(data, width, height, most):
    """(cells, width, height, factor) of a grid of costs (-1 unknown, 0 .. 100, row after row) made coarser by
    a whole factor until neither side has more than `most` cells. Each new cell takes the highest value of the
    cells it covers: an obstacle never disappears, and a cell is unknown only where nothing of it is known.
    The grid's first corner stays where it was (cells added to fill the last block are unknown)."""
    cells = np.asarray(data, dtype=np.int8).reshape(height, width)
    factor = max(1, -(-max(width, height) // int(most)))
    if factor == 1:
        return cells.ravel(), width, height, 1
    cells = np.pad(cells, ((0, (-height) % factor), (0, (-width) % factor)), constant_values=-1)
    rows, columns = cells.shape[0] // factor, cells.shape[1] // factor
    cells = cells.reshape(rows, factor, columns, factor).max(axis=(1, 3))
    return cells.ravel(), columns, rows, factor


def grid_numbers(data, resolution, occupied=65):
    """What a grid of costs holds: cells known and cells at or above `occupied`, and their areas (m2)."""
    cells = np.asarray(data, dtype=np.int8)
    known, taken = int((cells >= 0).sum()), int((cells >= occupied).sum())
    area = float(resolution) ** 2
    return {'known': known, 'occupied': taken, 'known_m2': round(known * area, 1),
            'occupied_m2': round(taken * area, 1)}


def runs(values):
    """Run-length code of a flat array of small integers: [value, count, value, count, ...]."""
    values = np.asarray(values).ravel()
    if not len(values):
        return []
    starts = np.concatenate(([0], np.nonzero(values[1:] != values[:-1])[0] + 1))
    lengths = np.diff(np.concatenate((starts, [len(values)])))
    return np.stack((values[starts].astype(np.int64), lengths), axis=1).ravel().tolist()


def cells(points_xy, cell_m, limit=3000):
    """The grid cells that hold at least one of the points, as a flat list of cell centres in centimetres
    [x, y, x, y, ...]. At most `limit` cells: beyond that every n-th is kept."""
    points_xy = np.asarray(points_xy, dtype=np.float64).reshape(-1, 2)
    points_xy = points_xy[np.isfinite(points_xy).all(axis=1)]
    if not len(points_xy):
        return []
    index = np.unique(np.floor(points_xy / cell_m).astype(np.int64), axis=0)
    if len(index) > limit:
        index = index[::int(np.ceil(len(index) / limit))]
    return np.rint((index + 0.5) * cell_m * 100.0).astype(np.int64).ravel().tolist()


def cloud_points(depth, unit_m, fx, fy, cx, cy, limit=5000, far_m=20.0):
    """(int16 centimetres (N, 3), description) from a depth image: at most `limit` points on a regular
    raster of pixels, in the camera's body axes (x ahead, y to the left, z up, origin at the lens)."""
    rows, columns = depth.shape
    stride = max(1, int(np.ceil(np.sqrt(rows * columns / float(limit)))))
    v, u = np.mgrid[stride // 2:rows:stride, stride // 2:columns:stride]
    z = depth[v, u].astype(np.float32) * (1.0 if depth.dtype == np.float32 else unit_m)
    keep = np.isfinite(z) & (z > 0.0) & (z <= far_m)
    z, u, v = z[keep], u[keep].astype(np.float32), v[keep].astype(np.float32)
    ahead, left, up = z, -(u - cx) * z / fx, -(v - cy) * z / fy
    points = np.clip(np.rint(np.stack((ahead, left, up), axis=1) * 100.0), -32767, 32767).astype('<i2')
    if len(points) > limit:
        points = points[:limit]
    return points, {'n': int(len(points)), 'scale_m': 0.01, 'stride': stride}


def map_points(xyz, limit):
    """(int16 points (N, 3), description) of the 3D map: at most `limit` of its points, evenly through the
    cloud, in units of 1 cm or, for a map more than 327 m across, as many centimetres as it takes."""
    xyz = np.asarray(xyz, dtype=np.float32).reshape(-1, 3)
    total = len(xyz)
    xyz = xyz[np.isfinite(xyz).all(axis=1)]
    if len(xyz) > limit:
        xyz = xyz[np.linspace(0, len(xyz) - 1, int(limit)).astype(np.int64)]
    reach = float(np.abs(xyz).max()) if len(xyz) else 0.0
    scale = max(1, int(np.ceil(reach / 327.67))) * 0.01
    points = np.clip(np.rint(xyz / scale), -32767, 32767).astype('<i2')
    description = {'n': int(len(points)), 'of': int(total), 'scale_m': round(scale, 2)}
    if len(xyz):
        description['low'] = [round(float(v), 2) for v in xyz.min(axis=0)]
        description['high'] = [round(float(v), 2) for v in xyz.max(axis=0)]
    return points, description


def thumbnail(data, side=320, quality=60):
    """A small JPEG of a JPEG: its longer side at most `side` pixels."""
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError('the photograph could not be read')
    scale = side / float(max(image.shape[:2]))
    if scale < 1.0:
        image = cv2.resize(image, (max(1, int(round(image.shape[1] * scale))),
                                   max(1, int(round(image.shape[0] * scale)))), interpolation=cv2.INTER_AREA)
    done, small = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    if not done:
        raise ValueError('the photograph could not be encoded')
    return small.tobytes(), {'w': int(image.shape[1]), 'h': int(image.shape[0])}
