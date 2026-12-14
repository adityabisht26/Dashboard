"""Pictures, grids, point clouds and the 3D map as they are sent. Synthetic arrays, for these tests only."""
import cv2
import numpy as np
import pytest

from rover_dashboard import encoders


@pytest.mark.parametrize('encoding, pixel, expected', [
    ('rgb8', [10, 20, 30], [30, 20, 10]), ('bgr8', [10, 20, 30], [10, 20, 30]),
    ('rgba8', [10, 20, 30, 255], [30, 20, 10]), ('bgra8', [10, 20, 30, 255], [10, 20, 30]),
])
def test_colour_images_become_bgr(encoding, pixel, expected):
    data = np.tile(np.array(pixel, dtype=np.uint8), (4, 6, 1))
    image = encoders.picture(4, 6, encoding, data.shape[1] * data.shape[2], data.tobytes())
    assert image.shape == (4, 6, 3) and image[2, 3].tolist() == expected


def test_a_depth_image_with_padded_rows_is_read():
    rows = np.zeros((3, 10), dtype=np.uint16)           # 8 pixels and 2 of padding per row
    rows[:, :8] = np.arange(8) * 100
    depth = encoders.picture(3, 8, '16UC1', 20, rows.tobytes())
    assert depth.shape == (3, 8) and depth[1].tolist() == [0, 100, 200, 300, 400, 500, 600, 700]
    with pytest.raises(ValueError, match='not handled'):
        encoders.picture(3, 8, 'yuv422', 16, rows.tobytes())


def test_a_picture_is_shrunk_to_the_height_and_never_enlarged():
    big = np.zeros((720, 1280, 3), dtype=np.uint8)
    data, description = encoders.jpeg(big, 480, 50)
    assert description == {'w': 854, 'h': 480} and encoders.jpeg_size(data) == (854, 480)
    small = np.zeros((240, 320, 3), dtype=np.uint8)
    assert encoders.jpeg(small, 480, 50)[1] == {'w': 320, 'h': 240}


def test_a_jpeg_that_is_small_enough_is_passed_on_untouched():
    image = (np.random.default_rng(1).random((360, 640, 3)) * 255).astype(np.uint8)
    original = cv2.imencode('.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, 60])[1].tobytes()
    data, description = encoders.jpeg_again(original, 480, 50)
    assert data == original and description == {'w': 640, 'h': 360}
    data, description = encoders.jpeg_again(original, 180, 50)
    assert description == {'w': 320, 'h': 180} and len(data) < len(original)
    assert encoders.jpeg_size(b'not a jpeg') is None
    with pytest.raises(ValueError):
        encoders.jpeg_again(b'not a jpeg', 480, 50)


def test_quality_changes_the_size_of_a_picture():
    image = (np.random.default_rng(2).random((480, 640, 3)) * 255).astype(np.uint8)
    assert len(encoders.jpeg(image, 480, 30)[0]) < len(encoders.jpeg(image, 480, 80)[0])


def test_a_grid_becomes_a_png_with_plus_y_up_and_unknown_as_255():
    grid = np.zeros((3, 4), dtype=np.int8)              # 3 rows (y), 4 columns (x)
    grid[0, 0], grid[2, 3], grid[1, 1] = 100, 50, -1
    decoded = cv2.imdecode(np.frombuffer(encoders.grid_png(grid.ravel(), 4, 3), np.uint8), cv2.IMREAD_UNCHANGED)
    assert decoded.shape == (3, 4)
    assert decoded[2, 0] == 100 and decoded[0, 3] == 50 and decoded[1, 1] == encoders.UNKNOWN


def test_a_grid_that_fits_is_sent_as_it_is():
    grid = np.arange(12, dtype=np.int8) - 1
    cells, width, height, factor = encoders.coarser(grid, 4, 3, 4)
    assert (width, height, factor) == (4, 3, 1) and cells.tolist() == grid.tolist()


def test_a_large_grid_goes_coarser_and_keeps_every_obstacle():
    grid = np.full((25, 30), -1, dtype=np.int8)        # 25 rows (y), 30 columns (x)
    grid[:10, :12] = 0                                  # known free ground in the first corner
    grid[3, 4] = 100                                    # one obstacle cell
    grid[24, 29] = 60                                   # one cost in the last cell
    cells, width, height, factor = encoders.coarser(grid.ravel(), 30, 25, 10)
    assert factor == 3 and (width, height) == (10, 9)  # 30 / 3, 25 / 3 rounded up (the last block padded)
    coarse = cells.reshape(height, width)
    assert coarse[1, 1] == 100                          # the obstacle is in block (1, 1) and stays
    assert coarse[0, 0] == 0 and coarse[3, 3] == 0      # free where anything of the block is known free
    assert coarse[4, 5] == -1                           # unknown where nothing is known
    assert coarse[8, 9] == 60                           # the padded last block keeps its one known cell
    assert encoders.coarser(grid.ravel(), 30, 25, 30)[3] == 1


def test_the_numbers_of_a_grid_are_its_known_and_occupied_areas():
    grid = np.array([-1, -1, 0, 0, 0, 30, 65, 100], dtype=np.int8)
    numbers = encoders.grid_numbers(grid, 0.5)
    assert numbers == {'known': 6, 'occupied': 2, 'known_m2': 1.5, 'occupied_m2': 0.5}


def test_the_3d_map_is_thinned_evenly_and_sent_in_centimetres_when_it_is_small():
    xyz = np.stack((np.linspace(-10.0, 10.0, 1001), np.zeros(1001), np.linspace(0.0, 2.0, 1001)), axis=1)
    xyz[500] = np.nan                                   # a point without a place is left out
    points, description = encoders.map_points(xyz, 100)
    assert points.dtype == np.dtype('<i2') and points.shape == (100, 3) and description['scale_m'] == 0.01
    assert description['n'] == 100 and description['of'] == 1001
    assert points[0].tolist() == [-1000, 0, 0] and points[-1].tolist() == [1000, 0, 200]
    assert description['low'] == [-10.0, 0.0, 0.0] and description['high'] == [10.0, 0.0, 2.0]


def test_a_3d_map_wider_than_327_m_goes_in_larger_units_and_an_empty_one_is_sent_empty():
    points, description = encoders.map_points(np.array([[400.0, -5.0, 1.0], [0.0, 0.0, 0.0]]), 10)
    assert description['scale_m'] == 0.02 and points.tolist() == [[20000, -250, 50], [0, 0, 0]]
    empty, nothing = encoders.map_points(np.zeros((0, 3)), 10)
    assert empty.shape == (0, 3) and nothing == {'n': 0, 'of': 0, 'scale_m': 0.01}


def test_run_length_code_gives_back_the_grid():
    grid = np.zeros(240 * 240, dtype=np.int8)
    grid[1000:1040], grid[30000], grid[-1] = 100, 100, 37
    coded = encoders.runs(grid)
    assert len(coded) == 12 and coded[:4] == [0, 1000, 100, 40]
    values, counts = np.array(coded[0::2]), np.array(coded[1::2])
    assert np.array_equal(np.repeat(values, counts), grid)
    assert encoders.runs([]) == [] and encoders.runs([5]) == [5, 1]


def test_points_become_cells_once_each():
    points = np.array([[1.01, 2.02], [1.04, 2.06], [1.31, 2.02], [np.nan, 0.0]])
    assert encoders.cells(points, 0.1) == [105, 205, 135, 205]
    assert encoders.cells(np.zeros((0, 2)), 0.1) == []
    many = np.stack((np.arange(10000) * 0.1, np.zeros(10000)), axis=1)
    assert len(encoders.cells(many, 0.1, limit=3000)) // 2 <= 3000


def test_a_point_cloud_has_at_most_the_asked_number_of_points_in_body_axes():
    depth = np.full((480, 848), 2000, dtype=np.uint16)
    depth[:, :100] = 0                                  # no depth on the left edge
    points, description = encoders.cloud_points(depth, 0.001, 420.0, 420.0, 424.0, 240.0, limit=5000)
    assert 3000 < description['n'] <= 5000 and points.dtype == np.dtype('<i2') and points.shape[1] == 3
    assert set(points[:, 0].tolist()) == {200}          # 2 m ahead, in centimetres
    assert points[:, 1].max() > 100 and points[:, 1].min() < -150       # left is +y; the left edge is missing
    assert points[:, 2].max() > 80 and points[:, 2].min() < -80         # up is +z
    centre = np.zeros((480, 848), dtype=np.float32)
    centre[240, 424] = 3.0
    one, _ = encoders.cloud_points(centre, 0.001, 420.0, 420.0, 424.0, 240.0, limit=480 * 848)
    assert one.tolist() == [[300, 0, 0]]


def test_a_photograph_becomes_a_small_one():
    image = (np.random.default_rng(3).random((720, 1280, 3)) * 255).astype(np.uint8)
    original = cv2.imencode('.jpg', image)[1].tobytes()
    small, description = encoders.thumbnail(original, 320, 60)
    assert description == {'w': 320, 'h': 180} and encoders.jpeg_size(small) == (320, 180)
    with pytest.raises(ValueError):
        encoders.thumbnail(b'nothing', 320, 60)
