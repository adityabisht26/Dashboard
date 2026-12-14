"""The depth picture: librealsense's recommended filters, ported. Synthetic depth only.

The `literal_*` functions below are line-by-line translations of librealsense 2.59.2's C++ (src/proc), slow
but plain; the fast NumPy versions must give the same result on random pictures, pixel for pixel."""
import numpy as np
import pytest

from rover_dashboard import depth_picture as dp


# ---------------------------------------------------------------- literal translations of librealsense

def literal_decimate(z, n):
    """decimation-filter.cpp, decimate_depth: median of the non-zero values (its networks give the lower of
    the two middle ones for an even count) for n 2 and 3, integer mean above."""
    h, w = z.shape[0] // n, z.shape[1] // n
    out = np.zeros((h, w), np.uint16)
    for j in range(h):
        for i in range(w):
            values = [int(v) for v in z[j * n:(j + 1) * n, i * n:(i + 1) * n].ravel() if v]
            if values:
                out[j, i] = sorted(values)[(len(values) - 1) // 2] if n <= 3 else sum(values) // len(values)
    return out


def literal_horizontal(image, alpha, delta_z):
    """spatial-filter.cpp, recursive_filter_horizontal_fp: its states and jumps as written."""
    alpha, one = np.float32(alpha), np.float32(1.0)
    h, w = image.shape
    for v in range(h):
        for direction in (1, -1):
            row = image[v] if direction == 1 else image[v][::-1]
            state = row[0]
            previous = state
            k = 1
            innovation = row[k]
            u = w - 1
            valid = previous > 0
            while True:
                if valid:
                    if innovation > 0:
                        delta = previous - innovation
                        if delta < delta_z and delta > -delta_z:
                            filtered = innovation * alpha + state * (one - alpha)
                            row[k] = state = filtered
                        else:
                            state = innovation
                        u -= 1
                        if u <= 0:
                            break
                        previous = innovation
                        k += 1
                        innovation = row[k]
                    else:
                        u -= 1
                        if u <= 0:
                            break
                        previous = innovation
                        k += 1
                        innovation = row[k]
                        valid = False
                else:
                    u -= 1
                    if u <= 0:
                        break
                    if innovation > 0:
                        previous = state = innovation
                        k += 1
                        innovation = row[k]
                        valid = True
                    else:
                        k += 1
                        innovation = row[k]


def literal_spatial(d, alpha, delta, iterations):
    """spatial-filter.h, dxf_smooth on float disparity: horizontal, then vertical (the same on columns)."""
    image = d.astype(np.float32).copy()
    for _ in range(iterations):
        literal_horizontal(image, alpha, np.float32(delta))
        columns = np.ascontiguousarray(image.T)
        literal_horizontal(columns, alpha, np.float32(delta))
        image = np.ascontiguousarray(columns.T)
    return image


class LiteralTemporal:
    """temporal-filter.h, temp_jw_smooth, with recalc_persistence_map as written."""

    def __init__(self, shape, alpha, delta, persistence):
        self.alpha, self.delta = np.float32(alpha), np.float32(delta)
        self.last = np.zeros(shape, np.float32)
        self.history = np.zeros(shape, np.uint8)
        self.index = 0
        plain = [0] * 256
        for i in range(256):
            bits = [(i >> b) & 1 for b in range(8)]      # bits[0] = last_7 (old) .. bits[7] = lastFrame (new)
            last_7, last_6, last_5, last_4, last_3, last_2, last_1, last_frame = bits
            if persistence == 1:
                plain[i] = int(sum(bits) >= 8)
            elif persistence == 2:
                plain[i] = int(last_frame + last_1 + last_2 >= 2)
            elif persistence == 3:
                plain[i] = int(last_frame + last_1 + last_2 + last_3 >= 2)
            elif persistence == 4:
                plain[i] = int(sum(bits) >= 2)
            elif persistence == 5:
                plain[i] = int(last_frame + last_1 >= 1)
            elif persistence == 6:
                plain[i] = int(last_frame + last_1 + last_2 + last_3 + last_4 >= 1)
            elif persistence == 7:
                plain[i] = int(sum(bits) >= 1)
            elif persistence == 8:
                plain[i] = 1
        self.map = [0] * 256
        for phase in range(8):
            for i in range(256):
                if plain[((i << (8 - phase)) | (i >> phase)) & 0xFF]:
                    self.map[i] |= 1 << phase

    def __call__(self, frame):
        frame = frame.astype(np.float32).copy()
        mask = 1 << self.index
        one_minus_alpha = np.float32(1.0) - self.alpha
        flat, last, history = frame.reshape(-1), self.last.reshape(-1), self.history.reshape(-1)
        for i in range(flat.size):
            cur, prev = flat[i], last[i]
            if cur:
                if not prev:
                    last[i] = cur
                    history[i] = mask
                else:
                    if abs(cur - prev) < self.delta:
                        history[i] |= mask
                        filtered = self.alpha * cur + one_minus_alpha * prev
                        flat[i] = last[i] = filtered
                    else:
                        last[i] = cur
                        history[i] = mask
            else:
                if prev and self.map[int(history[i])] & mask:
                    flat[i] = prev
                history[i] &= ~mask & 0xFF
        self.index = (self.index + 1) % 8
        return frame


def literal_holes(z, mode):
    """hole-filling-filter.h: holes_fill_left, holes_fill_farest, holes_fill_nearest, in place, in raster
    order."""
    z = z.astype(np.int64)
    h, w = z.shape
    if mode == 'left':
        for j in range(h):
            for i in range(1, w):
                if not z[j, i]:
                    z[j, i] = z[j, i - 1]
        return z.astype(np.uint16)
    for j in range(1, h - 1):
        for i in range(1, w):
            if z[j, i]:
                continue
            tmp = z[j - 1, i]
            for q in (z[j - 1, i - 1], z[j, i - 1], z[j + 1, i - 1], z[j + 1, i]):
                if mode == 'farthest' and q > tmp:
                    tmp = q
                if mode == 'nearest' and q and q < tmp:
                    tmp = q
            z[j, i] = tmp
    return z.astype(np.uint16)


def random_depth(rng, shape, holes=0.3, low=300, high=9000):
    z = rng.integers(low, high, size=shape).astype(np.uint16)
    z[rng.random(shape) < holes] = 0
    return z


def random_disparity(rng, shape, holes=0.3):
    """Disparity with surfaces (small steps, which the filters smooth) and edges (large ones, which they
    keep), and holes."""
    d = np.repeat(rng.integers(200, 2000, size=(shape[0], 1)), shape[1], axis=1).astype(np.float32)
    d += rng.normal(0.0, 8.0, size=shape).astype(np.float32)
    d[:, shape[1] // 2:] += 300.0
    d[rng.random(shape) < holes] = 0.0
    return d.astype(np.float32)


# ---------------------------------------------------------------- the port gives what librealsense gives

@pytest.mark.parametrize('n', [2, 3, 4, 5])
def test_decimation_is_librealsense(n):
    rng = np.random.default_rng(n)
    for holes in (0.0, 0.3, 0.8):
        z = random_depth(rng, (37, 53), holes)
        assert np.array_equal(dp.decimate(z, n), literal_decimate(z, n))
    assert dp.decimate(z, 1) is z


@pytest.mark.parametrize('alpha,delta,iterations', [(0.5, 20.0, 2), (0.25, 50.0, 1), (0.8, 5.0, 3)])
def test_spatial_filter_is_librealsense(alpha, delta, iterations):
    rng = np.random.default_rng(int(delta))
    for holes in (0.0, 0.2, 0.6):
        d = random_disparity(rng, (19, 31), holes)
        ours = dp.spatial_filter(d, alpha, delta, iterations)
        assert ours.dtype == np.float32
        assert np.array_equal(ours, literal_spatial(d, alpha, delta, iterations))


@pytest.mark.parametrize('persistence', range(9))
def test_temporal_filter_is_librealsense(persistence):
    rng = np.random.default_rng(persistence)
    base = random_disparity(rng, (9, 13), 0.0)
    ours, literal = dp.Temporal(), LiteralTemporal(base.shape, 0.4, 20.0, persistence)
    for k in range(20):
        frame = base + rng.normal(0.0, 12.0, size=base.shape).astype(np.float32)
        frame[rng.random(base.shape) < 0.25 + 0.5 * (k % 3 == 2)] = 0.0
        if k == 10:
            frame[:, :4] += 400.0                    # a jump: starts that pixel's history anew
        frame = frame.astype(np.float32)
        assert np.array_equal(ours(frame, 0.1 * k, 0.4, 20.0, persistence), literal(frame)), k


@pytest.mark.parametrize('mode', ['left', 'farthest', 'nearest'])
def test_hole_filling_is_librealsense(mode):
    rng = np.random.default_rng(len(mode))
    for holes in (0.1, 0.5, 0.9):
        z = random_depth(rng, (23, 29), holes)
        assert np.array_equal(dp.fill_holes(z, mode), literal_holes(z, mode)), holes
    assert dp.fill_holes(z, 'off') is z


def test_colours_are_librealsense():
    """colorizer.cpp: histogram-equalised (dynamic) or value-cropped (fixed) Jet from a table of 4001
    colours; no depth is black."""
    rng = np.random.default_rng(7)
    z = random_depth(rng, (40, 60), 0.2)
    jet = dp.colour_table('jet')
    assert jet.shape == (4001, 3)
    assert tuple(jet[0][::-1]) == (0, 0, 255) and tuple(jet[1000][::-1]) == (0, 255, 255)
    assert tuple(jet[2000][::-1]) == (255, 255, 0) and tuple(jet[3000][::-1]) == (255, 0, 0)
    assert tuple(jet[4000][::-1]) == (50, 0, 0)
    off = dict(decimation=1, spatial=False, temporal=False, hole_filling='off')
    picture, _ = dp.DepthPicture().make(z, 0.001, 0.0, scale='dynamic', **off)
    histogram = np.zeros(0x10000, np.int64)
    for v in z.ravel():
        histogram[v] += 1
    for i in range(2, 0x10000):
        histogram[i] += histogram[i - 1]
    for (j, i), v in np.ndenumerate(z):
        expected = jet[int(np.float32(histogram[v]) / np.float32(histogram[0xFFFF]) * np.float32(4000))] if v else 0
        assert np.array_equal(picture[j, i], expected * np.ones(3, np.uint8)), (j, i)
    picture, _ = dp.DepthPicture().make(z, 0.001, 0.0, scale='fixed', min_m=0.5, max_m=6.0, **off)
    for (j, i), v in np.ndenumerate(z):
        t = (np.float32(v) * np.float32(0.001) - np.float32(0.5)) / np.float32(5.5)
        expected = jet[int(min(max(t, 0.0), 1.0) * np.float32(4000))] if v else 0
        assert np.array_equal(picture[j, i], expected * np.ones(3, np.uint8)), (j, i)


def test_disparity_and_back_gives_the_depth():
    z = np.arange(300, 20000, 7, dtype=np.uint16).reshape(1, -1)
    factor = dp.FB * 848 / 2.0 * dp.SUB / dp.MM
    back = dp.to_depth(dp.to_disparity(z, factor), factor)
    assert np.abs(back.astype(int) - z.astype(int)).max() <= 1
    assert dp.to_depth(np.zeros((2, 2), np.float32), factor).max() == 0


# ---------------------------------------------------------------- what the filters do to a picture

def test_spatial_filter_smooths_a_surface_and_keeps_its_edge():
    rng = np.random.default_rng(1)
    d = np.full((40, 80), 600.0, np.float32)
    d[:, 40:] = 1200.0                                   # a near thing beside a far wall: a step of 600 / 32 px
    noisy = (d + rng.normal(0.0, 6.0, d.shape)).astype(np.float32)
    smooth = dp.spatial_filter(noisy, 0.5, 20.0, 2)
    assert smooth[:, 5:35].std() < noisy[:, 5:35].std() / 2
    assert smooth[:, :40].max() < 650.0 and smooth[:, 40:].min() > 1150.0     # nothing smoothed across the edge


def test_temporal_filter_shows_a_moving_thing_where_it_is_now():
    temporal = dp.Temporal()
    for k in range(10):
        d = np.full((20, 60), 400.0, np.float32)
        d[5:15, 5 + 4 * k:15 + 4 * k] = 1500.0           # a near box moving right
        out = temporal(d, 0.066 * k, 0.4, 20.0, 3)
        assert np.allclose(out[5:15, 5 + 4 * k:15 + 4 * k], 1500.0, atol=0.01)
        assert out[5:15, :5 + 4 * k].max() < 400.01      # no trail behind it


def test_temporal_filter_holds_a_lost_depth_only_as_long_as_persistence_says():
    temporal = dp.Temporal()
    d = np.full((4, 4), 800.0, np.float32)
    for k in range(4):
        temporal(d, 0.066 * k, 0.4, 20.0, 3)
    held = [temporal(np.zeros_like(d), 0.066 * (4 + k), 0.4, 20.0, 3)[0, 0] for k in range(5)]
    assert held == pytest.approx([800.0, 800.0, 800.0, 0.0, 0.0])     # valid in two of the last four


def test_temporal_filter_starts_afresh_after_a_gap_or_new_settings():
    temporal = dp.Temporal()
    d = np.full((4, 4), 800.0, np.float32)
    for k in range(4):
        temporal(d, 0.066 * k, 0.4, 20.0, 3)
    assert temporal(np.zeros_like(d), 0.2 + dp.RESTART_S + 0.1, 0.4, 20.0, 3).max() == 0.0
    for k in range(4):
        temporal(d, 5.0 + 0.066 * k, 0.4, 20.0, 3)
    assert temporal(d + 10.0, 5.3, 0.4, 20.0, 3).max() == pytest.approx(804.0)   # smoothed with the last
    assert temporal(d + 10.0, 5.4, 0.5, 20.0, 3).max() == 810.0     # alpha changed: nothing old is used


def test_hole_filling_takes_the_far_side_of_a_shadow():
    z = np.full((10, 30), 3000, np.uint16)
    z[:, 18:] = 600                                      # near thing on the right
    z[2:8, 12:18] = 0                                    # its shadow on the left lies on the far wall
    filled = dp.fill_holes(z, 'farthest')
    assert (filled[2:8, 12:18] == 3000).all()


# ---------------------------------------------------------------- the picture

def test_the_picture_is_the_cameras_size_with_a_legend():
    rng = np.random.default_rng(3)
    z = random_depth(rng, (480, 848), 0.2, 400, 6000)
    maker = dp.DepthPicture()
    picture, description = maker.make(z, 0.001, 0.0)
    assert picture.shape == (480, 848, 3) and picture.dtype == np.uint8
    assert description['scale'] == 'dynamic' and abs(description['valid'] - 0.8) < 0.01
    ticks = description['ticks']
    assert len(ticks) == dp.TICKS and ticks == sorted(ticks) and 0.4 <= ticks[0] and ticks[-1] <= 6.0
    assert description['bar'][0] == '#0000ff' and description['bar'][-1] == '#320000'   # near blue, far dark red
    assert (description['near_m'], description['far_m']) == (ticks[0], ticks[-1])
    picture, description = maker.make(z, 0.001, 0.1, rows=240, scale='fixed', min_m=0.0, max_m=6.0)
    assert picture.shape == (240, 424, 3)
    assert description['ticks'] == [0.0, 1.2, 2.4, 3.6, 4.8, 6.0]


def test_simulated_float_depth_and_other_units():
    z = np.full((60, 80), 2.0, np.float32)
    z[0, :] = np.nan
    z[1, :] = np.inf
    z[2, :] = -1.0
    a, description = dp.DepthPicture().make(z, 0.001, 0.0, scale='fixed')
    assert abs(description['valid'] - 57 / 60.0) < 1e-6
    b, _ = dp.DepthPicture().make(np.full((60, 80), 20000, np.uint16), 0.0001, 0.0, scale='fixed')
    assert np.array_equal(a[20:], b[20:])                # 2 m either way


def test_filters_off_shows_the_depth_as_measured():
    rng = np.random.default_rng(5)
    z = random_depth(rng, (48, 64), 0.4)
    picture, _ = dp.DepthPicture().make(z, 0.001, 0.0, decimation=1, spatial=False, temporal=False,
                                        hole_filling='off', scale='fixed')
    assert ((picture.max(axis=2) == 0) == (z == 0)).all()


def test_no_depth_at_all_is_black_without_a_legend():
    picture, description = dp.DepthPicture().make(np.zeros((48, 64), np.uint16), 0.001, 0.0)
    assert picture.max() == 0 and description['valid'] == 0.0
    assert description['ticks'] == [] and description['bar'] == []


def test_unknown_settings_are_refused():
    z = np.ones((8, 8), np.uint16)
    maker = dp.DepthPicture()
    for wrong in ({'hole_filling': 'some'}, {'scale': 'log'}, {'colour_map': 'rainbow'},
                  {'scale': 'fixed', 'min_m': 3.0, 'max_m': 2.0}):
        with pytest.raises(ValueError):
            maker.make(z, 0.001, 0.0, **wrong)
    for name in dp.COLOUR_MAPS:
        assert maker.make(z, 0.001, 0.0, colour_map=name)[0].shape == (8, 8, 3)


def wall(shape=(120, 160), mm=2000):
    return np.full(shape, mm, np.uint16)


def test_speckle_takes_out_small_islands_and_nothing_else():
    """A few pixels of depth that hang in the air (far in front of everything around them) become holes; the
    surface around them, a larger thing in front of it and the holes that were there stay as they were."""
    z = wall()
    z[10:13, 20:23] = 700               # 9 pixels in front of the wall: speckle
    z[60:80, 90:110] = 700              # 400 pixels in front of the wall: a thing
    z[100:104, 5:9] = 0                 # a hole
    factor = dp.FB * z.shape[1] * dp.SUB / dp.MM
    cleaned = dp.remove_speckle(z, 20, factor)
    assert (cleaned[10:13, 20:23] == 0).all()
    assert (cleaned[60:80, 90:110] == 700).all()
    changed = cleaned != z
    assert int(changed.sum()) == 9 and cleaned.dtype == np.uint16
    assert (dp.remove_speckle(z, 0, factor) == z).all()                 # 0 = off
    assert (dp.remove_speckle(z, 5, factor) == z).all()                 # an island of 9 is no speckle of under 5


def test_speckle_keeps_a_surface_seen_at_a_slant_whole():
    """The ground runs from near to far across the picture: neighbouring pixels differ by a little depth each,
    by metres over the whole of it. It is one surface, not many islands."""
    rows = np.linspace(600.0, 6000.0, 120)
    ground = np.repeat(rows[:, None], 160, axis=1).astype(np.uint16)
    cleaned = dp.remove_speckle(ground, 200, dp.FB * 160 * dp.SUB / dp.MM)
    assert (cleaned == ground).all()


def test_the_band_on_the_left_is_not_filled_from_one_patch_of_depth():
    """The D455 on a table, 2026-12-11: the band at the left edge has no depth (only one imager sees it), but for
    a small patch near its top. The SDK's hole filling spread that patch down the whole picture as a bar. The
    band stays without depth; the patch itself and a hole inside the picture are treated as before."""
    z = wall((60, 80))
    z[:, :10] = 0                       # the band
    z[4:6, 3:5] = 2800                  # the patch in it
    z[30:33, 40:43] = 0                 # a hole inside the picture
    band = dp.left_band(z)
    assert band[:, :10].sum() == 600 - 4 and not band[:, 10:].any() and not band[4:6, 3:5].any()
    picture, _ = dp.DepthPicture().make(z, 0.001, 0.0, decimation=1, spatial=False, temporal=False,
                                        hole_filling='nearest', scale='fixed', rows=0)
    coloured = picture.sum(axis=2) > 0
    assert coloured[4:6, 3:5].all()                         # the patch is shown where it is
    assert int(coloured[:, :10].sum()) == 4                 # and nothing else in the band
    assert coloured[30:33, 40:43].all()                     # the hole inside is filled
    filled, _ = dp.DepthPicture().make(z, 0.001, 0.0, decimation=1, spatial=False, temporal=False,
                                       hole_filling='off', scale='fixed', rows=0)
    assert not (filled.sum(axis=2) > 0)[30:33, 40:43].any()


def test_a_picture_with_depth_to_its_left_edge_has_no_band():
    z = wall((20, 30))
    z[5:8, 10:14] = 0
    assert not dp.left_band(z).any()


def test_the_description_says_how_much_was_taken_out_as_speckle():
    z = wall()
    z[10:13, 20:23] = 700
    _, description = dp.DepthPicture().make(z, 0.001, 0.0, speckle_px=20)
    assert description['speckle'] == pytest.approx(9.0 / z.size, abs=1e-5) and description['valid'] == 1.0
    _, off = dp.DepthPicture().make(z, 0.001, 0.0)
    assert off['speckle'] == 0.0
