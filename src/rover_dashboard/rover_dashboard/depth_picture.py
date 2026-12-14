"""The dashboard's depth picture, made with the filters Intel recommends for its RealSense depth cameras.

The filters are librealsense's own post-processing blocks, ported to NumPy from its source (release 2.59.2,
src/proc: decimation-filter, disparity-transform, spatial-filter, temporal-filter, hole-filling-filter and
colorizer; Copyright RealSense, Inc., Apache License 2.0), with the SDK's default settings, in the order
Intel recommends:

    0 speckle       islands of depth smaller than `speckle_px` pixels are taken out and become holes: single
                    pixels and small groups that hang in the air, mostly in the band on the left that only
                    one of the two imagers sees and beside near things. Pixels side by side whose disparities
                    are less than one pixel apart belong together, so a surface seen at a slant stays whole
                    and an island is what is cut off from everything around it. Not one of the SDK's blocks
                    (the camera does its own speckle removal inside): OpenCV's filterSpeckles, the filter
                    stereo matchers use for this
    1 decimation    each 2 x 2 block becomes one pixel: the median of the depths in it, the lower one of the
                    two middle depths when there are four (holes do not count). 3 x 3 the same; larger
                    blocks take the mean
      to disparity  disparity = f B / depth, in 1/32 pixel of the decimated picture. The next two filters
                    work in disparity, whose noise is about the same at every distance
    2 spatial       edge-preserving smoothing (a domain transform): along every row, left to right and back,
                    then every column, down and up; twice. A pixel becomes alpha of itself and 1 - alpha of the
                    smoothed pixel before it, unless the two differ by delta or more (an edge) or one of them
                    has no depth: then it stays as it is
    3 temporal      a pixel becomes alpha of itself and 1 - alpha of the same pixel in the last picture, if
                    the two differ by less than delta; else it is shown as measured. A pixel without depth
                    takes the last depth it had if it had one in two of the last four pictures (persistence 3)
      to depth
    4 hole filling  a pixel still without depth takes the nearest depth among its neighbours above, to the
                    left and below (nearest from around). The SDK's default is farthest from around; on the
                    D455's recordings that paints a hand too close to measure (under about 0.35 m) in the
                    farthest colour, so the dashboard takes the nearest. Both fill the shadow on the left of
                    a near thing mostly from its far side, as neither looks to the right. A hole that
                    reaches the left edge of the picture is not filled: that is the band only the left of
                    the two imagers sees, and there is nothing to its left to fill it from. Filled from
                    above, as the SDK does it, one small patch of depth near the top of the band became a
                    bar down the whole picture (D455 on a table, 2026-12-11)
      colours       librealsense's colouriser: Jet, near blue and far dark red. dynamic (the RealSense
                    Viewer's default) spreads the colours over the depths in view by their histogram: every
                    colour is used, but a colour is no fixed distance. fixed: from min_m to max_m, linear

The picture is then scaled back to the camera's own size, at most `rows` high. Nothing here is published:
every other node works on the depth as the camera measured it.

Not as in the SDK: the speckle step (above); hole filling takes the nearest depth by default and leaves the
band on the left as it is (above); the picture is not padded to a
multiple of 4 pixels after decimation; f B comes from the D455's nominal field of view and baseline, not its
calibration (they only set what delta means); the temporal filter sees the pictures the dashboard sends
(every camera frame at 15 pictures a second, every third at 5) and starts afresh when two of them are more
than RESTART_S apart.
"""
import cv2
import numpy as np

# D455: focal length times baseline per pixel of image width. f = width / (2 tan(87 degrees / 2)) = 0.527 width,
# B = 0.095 m: disparity (px) = FB * width / depth (m)
FB = 0.0501
SUB = 32                # librealsense keeps disparity in 1/32 px (5 fractional bits)
MM = 0.001              # the filters work on 16-bit depth in millimetres, as the D455 sends it
SPECKLE_STEP = SUB      # disparities (1/32 px) this far apart or more do not belong to one island: one pixel
HISTORY = 8             # pictures the temporal filter remembers, one bit each
RESTART_S = 1.0         # pictures further apart than this start the temporal filter afresh
STEPS = 4000            # librealsense's colour maps are tables of STEPS + 1 colours
TICKS, BAR = 6, 9       # depths written on the legend, colours of its bar

HOLE_FILLS = ('off', 'left', 'farthest', 'nearest')
SCALES = ('dynamic', 'fixed')
# librealsense's colour maps (RGB, near to far), all but Quantized and Pattern
COLOUR_MAPS = {
    'jet': ((0, 0, 255), (0, 255, 255), (255, 255, 0), (255, 0, 0), (50, 0, 0)),
    'classic': ((30, 77, 203), (25, 60, 192), (45, 117, 220), (204, 108, 191), (196, 57, 178), (198, 33, 24)),
    'white_to_black': ((255, 255, 255), (0, 0, 0)),
    'black_to_white': ((0, 0, 0), (255, 255, 255)),
    'bio': ((0, 0, 204), (204, 230, 255), (255, 255, 153), (170, 255, 128), (0, 153, 0), (230, 242, 255)),
    'cold': ((230, 247, 255), (0, 92, 230), (0, 179, 179), (0, 51, 153), (0, 5, 15)),
    'warm': ((255, 255, 230), (255, 204, 0), (255, 136, 77), (255, 51, 0), (128, 0, 0), (10, 0, 0)),
    'hue': ((255, 0, 0), (255, 255, 0), (0, 255, 0), (0, 255, 255), (0, 0, 255), (255, 0, 255), (255, 0, 0)),
}


def z16(depth, unit_m):
    """Depth as librealsense gets it from the camera: uint16 millimetres, 0 = none. Float depth (simulation)
    is in metres, and NaN, inf and anything not above 0 is none."""
    if np.issubdtype(depth.dtype, np.floating):
        z = depth.astype(np.float64)
        mm = np.where(np.isfinite(z) & (z > 0.0), z / MM, 0.0)
    elif depth.dtype == np.uint16 and abs(unit_m - MM) < 1e-12:
        return depth
    else:
        mm = depth.astype(np.float64) * (unit_m / MM)
    return np.clip(np.rint(mm), 0, 65535).astype(np.uint16)


def remove_speckle(z, speckle_px, factor):
    """Depth (uint16, mm) without its islands smaller than `speckle_px` pixels: they become holes (0). An
    island is a group of pixels with depth, side by side, each less than SPECKLE_STEP of disparity from its
    neighbour. `factor`: disparity (1/32 px) = factor / depth (mm). Nothing is added, moved or smoothed."""
    if speckle_px <= 0 or z.size == 0:
        return z
    has = z > 0
    disparity = np.zeros(z.shape, np.int16)
    disparity[has] = np.clip(np.rint(factor / z[has].astype(np.float64)), 1, 32767)
    cv2.filterSpeckles(disparity, 0, int(speckle_px), SPECKLE_STEP)
    return np.where(disparity > 0, z, 0).astype(np.uint16)


def decimate(z, n):
    """Decimation filter: every n x n block one pixel. n 2 and 3: the median of the depths in it (the lower
    of the two middle ones for an even count), n 4 to 8: their mean; holes do not count."""
    if n <= 1:
        return z
    h, w = z.shape[0] // n, z.shape[1] // n
    if n == 2:      # a sorting network on the four pixels of each block: much faster than np.sort
        a, b, c, d = (z[i:2 * h:2, j:2 * w:2] for i in (0, 1) for j in (0, 1))
        count = (a > 0).astype(np.uint8) + (b > 0) + (c > 0) + (d > 0)
        a, b = np.minimum(a, b), np.maximum(a, b)
        c, d = np.minimum(c, d), np.maximum(c, d)
        a, c = np.minimum(a, c), np.maximum(a, c)
        b, d = np.minimum(b, d), np.maximum(b, d)
        b, c = np.minimum(b, c), np.maximum(b, c)
        # sorted a <= b <= c <= d, holes (0) first: 4 depths take b, 3 and 2 take c, 1 takes d
        return np.where(count == 4, b, np.where(count == 1, d, c))
    blocks = z[:h * n, :w * n].reshape(h, n, w, n).transpose(0, 2, 1, 3).reshape(h, w, n * n)
    count = np.count_nonzero(blocks, axis=2)
    if n == 3:
        ordered = np.sort(blocks, axis=2)
        pick = n * n - count + (count - 1) // 2
        return np.take_along_axis(ordered, pick[..., None], axis=2)[..., 0]
    total = blocks.sum(axis=2, dtype=np.int64)
    return np.where(count > 0, total // np.maximum(count, 1), 0).astype(np.uint16)


def to_disparity(z, factor):
    """Depth (mm) to disparity (1/32 px), 0 where there is no depth."""
    d = np.zeros(z.shape, np.float32)
    np.divide(np.float32(factor), z, out=d, where=z > 0, dtype=np.float32)
    return d


def to_depth(d, factor):
    """Disparity (1/32 px) to depth (mm, rounded), 0 where there is no disparity."""
    ok = np.isfinite(d) & (d >= np.finfo(np.float32).tiny)
    z = np.zeros(d.shape, np.float32)
    np.divide(np.float32(factor), d, out=z, where=ok)
    return np.where(ok, np.minimum(z + np.float32(0.5), np.float32(65535.0)), np.float32(0.0)).astype(np.uint16)


def recursive_pass(x, alpha, delta):
    """One pass of the spatial filter down axis 0 of x (float32), every column on its own: a pixel becomes
    alpha of itself and 1 - alpha of the result before it, if both have a disparity and their measured
    disparities differ by less than delta; else it stays as it is."""
    before, here = x[:-1], x[1:]
    step = before - here
    smooth = (before > 0.0) & (here > 0.0) & (step < delta) & (step > -delta)
    keep = np.where(smooth, np.float32(1.0) - np.float32(alpha), np.float32(0.0))
    own = np.where(smooth, here * np.float32(alpha), here)
    y = np.empty_like(x)
    y[0] = x[0]
    for k in range(1, x.shape[0]):
        np.multiply(keep[k - 1], y[k - 1], out=y[k])
        y[k] += own[k - 1]
    return y


def spatial_filter(d, alpha, delta, iterations):
    """Spatial filter (librealsense's domain transform) on disparity: rows left to right and back, then
    columns down and up, `iterations` times."""
    delta = np.float32(delta)
    columns = np.ascontiguousarray(d.T, dtype=np.float32)      # a row of `columns` is a column of d
    rows = d
    for i in range(iterations):
        columns = recursive_pass(columns, alpha, delta)                         # left to right
        columns = recursive_pass(columns[::-1], alpha, delta)[::-1]             # right to left
        rows = np.ascontiguousarray(columns.T)
        rows = recursive_pass(rows, alpha, delta)                               # top to bottom
        rows = recursive_pass(rows[::-1], alpha, delta)[::-1]                   # bottom to top
        if i + 1 < iterations:
            columns = np.ascontiguousarray(rows.T)
    return np.ascontiguousarray(rows)


def persistence_table(persistence):
    """librealsense's persistence map: for each 8-bit history and each phase of it (the bit of the newest
    picture), whether a pixel without depth may take its last depth."""
    need = {1: (8, 8), 2: (3, 2), 3: (4, 2), 4: (8, 2), 5: (2, 1), 6: (5, 1), 7: (8, 1)}  # (last pictures, valid in)
    plain = np.zeros(256, bool)
    for i in range(256):
        newest_first = [(i >> bit) & 1 for bit in range(7, -1, -1)]
        if persistence == 8:
            plain[i] = True
        elif persistence in need:
            frames, enough = need[persistence]
            plain[i] = sum(newest_first[:frames]) >= enough
    table = np.zeros(256, np.uint8)
    for phase in range(8):
        for i in range(256):
            if plain[((i << (8 - phase)) | (i >> phase)) & 0xFF]:
                table[i] |= 1 << phase
    return table


class Temporal:
    """librealsense's temporal filter on disparity. Keeps the last picture and an 8-picture history."""

    def __init__(self):
        self.tables = {}
        self.reset()

    def reset(self):
        self.last = self.history = self.at = self.settings = None
        self.index = 0

    def __call__(self, d, at, alpha, delta, persistence):
        settings = (float(alpha), float(delta), int(persistence))
        if (self.last is None or self.last.shape != d.shape or self.settings != settings
                or not 0.0 <= at - self.at <= RESTART_S):
            self.reset()
            self.last, self.history = np.zeros_like(d), np.zeros(d.shape, np.uint8)
        self.settings, self.at = settings, at
        if persistence not in self.tables:
            self.tables[persistence] = persistence_table(persistence)
        mask = np.uint8(1 << self.index)
        last, history = self.last, self.history
        now, before = d != 0.0, last != 0.0
        both = now & before
        agree = both & (np.abs(d - last) < np.float32(delta))
        filtered = np.float32(alpha) * d + (np.float32(1.0) - np.float32(alpha)) * last
        out = np.where(agree, filtered, d)
        credible = (self.tables[persistence][history] & mask) != 0
        out = np.where(~now & before & credible, last, out)
        self.last = np.where(agree, filtered, np.where(now, d, last)).astype(np.float32)
        new_history = np.where(now & ~agree, mask, history)              # a first depth or a jump: anew
        new_history = np.where(agree, history | mask, new_history)
        self.history = np.where(now, new_history, history & ~mask).astype(np.uint8)
        self.index = (self.index + 1) % HISTORY
        return out.astype(np.float32)


def fill_holes(z, mode):
    """librealsense's hole-filling filter on depth (uint16), in raster order as the SDK does it, so that a
    filled pixel fills the next. left: from the pixel to the left (every row from its second column).
    farthest / nearest: the farthest / nearest depth among the pixels above, above left, left, below left
    and below (every row but the first and last, from the second column); nearest takes nothing when the
    pixel above has no depth, as in the SDK."""
    if mode == 'off':
        return z
    z = z.copy()
    h, w = z.shape
    columns = np.arange(w)
    if mode == 'left':
        source = np.where((z > 0) | (columns == 0), columns, 0)
        return np.take_along_axis(z, np.maximum.accumulate(source, axis=1), axis=1)
    if h < 3 or w < 2:
        return z
    big = np.int32(65537)
    for j in range(1, h - 1):
        row = z[j]
        empty = row == 0
        empty[0] = False
        if not empty.any():
            continue
        up, down = z[j - 1].astype(np.int32), z[j + 1].astype(np.int32)
        here = row.astype(np.int32)
        if mode == 'farthest':
            around = np.zeros(w, np.int32)
            around[1:] = np.maximum(np.maximum(up[1:], up[:-1]), np.maximum(down[1:], down[:-1]))
            value = np.where(empty, around, here)
            start = ~empty
            segment = np.cumsum(start, dtype=np.int32)
            row[:] = np.maximum.accumulate(segment * big + value) - segment * big
        else:
            around = up.copy()
            for side in (np.r_[0, up[:-1]], np.r_[0, down[:-1]], down):
                around = np.where((side > 0) & (side < around), side, around)
            stuck = empty & (up == 0)               # nothing above: stays without depth, takes nothing on
            value = np.where(empty, np.where(stuck, 65536, around), here)
            value[0] = here[0] if here[0] > 0 else 65536
            start = ~empty | stuck
            start[0] = True
            segment = np.cumsum(start, dtype=np.int32)
            nearest = 65536 - (np.maximum.accumulate(segment * big + (65536 - value)) - segment * big)
            row[:] = np.where(stuck | (nearest >= 65536), 0, nearest)
    return z


def left_band(z):
    """Where the picture has no depth from its left edge inwards: the holes that hang together with a hole in
    the first column (side by side or one above the other)."""
    holes = (z == 0).astype(np.uint8)
    if not holes[:, 0].any():
        return np.zeros(z.shape, bool)
    count, labels = cv2.connectedComponents(holes, connectivity=4)
    at_edge = np.zeros(count, bool)
    at_edge[labels[:, 0][holes[:, 0] > 0]] = True
    return at_edge[labels]


def colour_table(name):
    """librealsense's colour map `name` as a table of STEPS + 1 BGR colours, near first."""
    stops = np.array(COLOUR_MAPS[name], np.float64)
    keys = np.arange(len(stops)) / float(len(stops) - 1)
    x = np.arange(STEPS + 1) / float(STEPS)
    rgb = np.stack([np.interp(x, keys, stops[:, c]) for c in range(3)], axis=1)
    return np.ascontiguousarray(np.clip(rgb, 0, 255).astype(np.uint8)[:, ::-1])


class DepthPicture:
    """Makes the depth picture. Keeps the temporal filter's state and the colour tables."""

    def __init__(self):
        self.temporal = Temporal()
        self.tables = {}

    def table(self, name):
        if name not in self.tables:
            self.tables[name] = colour_table(name)
        return self.tables[name]

    def make(self, depth, unit_m, at, decimation=2, spatial=True, spatial_alpha=0.5, spatial_delta=20.0,
             spatial_iterations=2, temporal=True, temporal_alpha=0.4, temporal_delta=20.0, persistence=3,
             hole_filling='nearest', scale='dynamic', min_m=0.0, max_m=6.0, colour_map='jet', rows=480,
             speckle_px=0):
        """(BGR picture, description) of a depth image (uint16 in unit_m, or float metres) taken at `at` (s).
        The picture is as large as the image, shrunk to `rows` if taller. The description has the share of
        pixels the camera measured (`valid`), the share taken out as speckle (`speckle`), the scale, the nearest
        and farthest depth of the colours, the depths written on the legend (near first, evenly along the
        colours) and the colours of its bar."""
        if hole_filling not in HOLE_FILLS or scale not in SCALES or colour_map not in COLOUR_MAPS:
            raise ValueError('depth picture: hole filling %s, scale %s, colour map %s: one is unknown'
                             % (hole_filling, scale, colour_map))
        if not 0.0 <= min_m < max_m:
            raise ValueError('depth picture: min_m %.2f and max_m %.2f do not make a scale' % (min_m, max_m))
        height, width = depth.shape[:2]
        z = z16(depth, unit_m)
        measured = int(np.count_nonzero(z))
        valid = float(measured) / z.size if z.size else 0.0
        z = remove_speckle(z, int(speckle_px), FB * width * SUB / MM)
        speckle = float(measured - int(np.count_nonzero(z))) / z.size if z.size else 0.0
        n = max(1, int(decimation))
        z = decimate(z, n)
        if z.size == 0:
            raise ValueError('depth picture: an image of %d x %d is too small' % (width, height))
        if spatial or temporal:
            factor = FB * width / float(n) * SUB / MM
            d = to_disparity(z, factor)
            if spatial:
                d = spatial_filter(d, spatial_alpha, spatial_delta, int(spatial_iterations))
            if temporal:
                d = self.temporal(d, at, temporal_alpha, temporal_delta, int(persistence))
            z = to_depth(d, factor)
        if not temporal:
            self.temporal.reset()
        if hole_filling != 'off':
            band = left_band(z)
            z = fill_holes(z, hole_filling)
            z[band] = 0
        colours = self.table(colour_map)
        if scale == 'dynamic':
            histogram = np.bincount(z.ravel(), minlength=65536)
            histogram[0] = 0
            cumulative = np.cumsum(histogram)
            total = int(cumulative[-1])
            share = cumulative[z].astype(np.float32) / np.float32(max(total, 1))
            if total:
                at_share = [int(np.searchsorted(cumulative, max(1.0, total * i / (TICKS - 1.0))))
                            for i in range(TICKS)]
                ticks = [round(mm * MM, 2) for mm in at_share]
            else:
                ticks = []
        else:
            share = ((z.astype(np.float32) * np.float32(MM) - np.float32(min_m))
                     / (np.float32(max_m) - np.float32(min_m)))
            ticks = [round(min_m + (max_m - min_m) * i / (TICKS - 1.0), 2) for i in range(TICKS)]
        index = (np.clip(share, 0.0, 1.0) * np.float32(STEPS)).astype(np.int32)
        picture = colours[index]
        picture[z == 0] = 0
        out_rows = min(height, int(rows)) if rows else height
        size = (max(1, int(round(width * out_rows / float(height)))), out_rows)
        if (picture.shape[1], picture.shape[0]) != size:
            picture = cv2.resize(picture, size, interpolation=cv2.INTER_LINEAR)
        bar = ['#%02x%02x%02x' % tuple(int(c) for c in colours[int(i * STEPS / (BAR - 1.0))][::-1])
               for i in range(BAR)] if ticks else []
        return picture, {'valid': round(valid, 4), 'speckle': round(speckle, 5), 'scale': scale, 'ticks': ticks,
                         'bar': bar, 'near_m': ticks[0] if ticks else None, 'far_m': ticks[-1] if ticks else None}
