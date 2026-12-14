"""A site panorama for the ABEx report (IRC 2027 rulebook 3.2): the pictures the drive camera took while the
rover turned on the spot, stitched into one with OpenCV's stitcher, cut to the part without black edges, and a
caption band below with what is known of the site: number and name, time, position in WGS 84 decimal degrees,
altitude, accuracy, and the height:width ratio the rulebook asks to be at least 1:3.

Cardinal directions and a scale are written only as far as they are known: a direction only when the operator
gave the heading of the first picture. The rest is for the report (the rulebook allows a scale to be added
after the picture was taken).

No ROS imports. stitch() takes seconds: call it from a worker thread.
"""
import cv2
import numpy as np

MIN_RATIO = 3.0                 # rulebook 3.2: a panorama of at least 1:3, height to width
FAILURES = {1: 'too few of the pictures could be matched (too little overlap, too little texture, or the camera '
               'did not turn): turn slower, take more of them, point at a scene with detail',
            2: 'no common features found between the pictures (a plain scene, or too little overlap)',
            3: 'the camera positions could not be worked out (the rover moved instead of turning on the spot?)'}
BAND = (8, 16, 18)              # colour of the caption band (BGR): the dashboard's background
INK = (214, 255, 250)


def inner_box(mask):
    """(x0, y0, x1, y1) of a large rectangle inside the non-zero part of a mask: the bounding box, then the side
    with the most empty pixels moved inwards until no side has any."""
    rows, cols = np.nonzero(mask)
    if not len(rows):
        return None
    y0, y1, x0, x1 = rows.min(), rows.max() + 1, cols.min(), cols.max() + 1
    filled = mask.astype(bool)
    while y1 - y0 > 2 and x1 - x0 > 2:
        empty = {'top': (~filled[y0, x0:x1]).sum(), 'bottom': (~filled[y1 - 1, x0:x1]).sum(),
                 'left': (~filled[y0:y1, x0]).sum(), 'right': (~filled[y0:y1, x1 - 1]).sum()}
        side = max(empty, key=empty.get)
        if not empty[side]:
            break
        if side == 'top':
            y0 += 1
        elif side == 'bottom':
            y1 -= 1
        elif side == 'left':
            x0 += 1
        else:
            x1 -= 1
    return int(x0), int(y0), int(x1), int(y1)


def crop(picture):
    """The stitched picture without the black edges the warping leaves."""
    mask = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY) > 0
    mask = cv2.erode(mask.astype(np.uint8), np.ones((3, 3), np.uint8))
    small = 4 if max(mask.shape) > 4000 else 2 if max(mask.shape) > 2000 else 1
    box = inner_box(mask[::small, ::small])
    if box is None:
        return picture
    x0, y0, x1, y1 = (value * small for value in box)
    return picture[y0:y1, x0:x1]


def caption(picture, lines):
    """The picture with a band of text below it, in a size that suits its width."""
    width = picture.shape[1]
    scale = max(0.45, min(1.6, width / 2400.0))
    thickness = 1 if scale < 0.9 else 2
    height = int(round(34 * scale))
    band = np.zeros((height * len(lines) + int(14 * scale), width, 3), np.uint8)
    band[:] = BAND
    for number, line in enumerate(lines):
        cv2.putText(band, line, (int(12 * scale), int(height * (number + 1))), cv2.FONT_HERSHEY_SIMPLEX, scale,
                    INK, thickness, cv2.LINE_AA)
    return np.vstack([picture, band])


def stitch(pictures, width=1280):
    """(panorama or None, message) from BGR pictures taken while turning. The pictures are first scaled to
    `width` pixels: that bounds the time and the memory it takes, and is above what a report page shows."""
    if len(pictures) < 2:
        return None, 'at least two pictures are needed, %d were taken' % len(pictures)
    scaled = []
    for picture in pictures:
        if picture.shape[1] > width:
            height = int(round(picture.shape[0] * width / picture.shape[1]))
            picture = cv2.resize(picture, (width, height), interpolation=cv2.INTER_AREA)
        scaled.append(picture)
    stitcher = cv2.Stitcher_create(cv2.Stitcher_PANORAMA)
    status, result = stitcher.stitch(scaled)
    if status != cv2.Stitcher_OK or result is None:
        return None, FAILURES.get(status, 'stitching failed (OpenCV status %d)' % status)
    result = crop(result)
    if result.shape[0] < 16 or result.shape[1] < 16:
        return None, 'stitching left nothing usable'
    return result, ''


def ratio_text(height, width):
    ratio = width / float(height)
    verdict = 'at least 1:3 as the rulebook asks' if ratio >= MIN_RATIO else 'NARROWER than the 1:3 the rulebook asks'
    return '1:%.1f (%s)' % (ratio, verdict)


def ascii_only(text):
    """OpenCV's fonts draw ASCII only."""
    return text.encode('ascii', 'replace').decode('ascii')
