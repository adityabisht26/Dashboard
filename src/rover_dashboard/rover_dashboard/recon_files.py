"""The recon results of a run, read from the folder the object map writes (rover_tracking):

    <root>/<run_id>/objects.csv, objects.json, images/object_<id>_<class>.jpg

The backend only reads. It serves the table, a ZIP of the whole run, and small copies of the photographs.
A path is used only when it lies inside the recon folder, wherever it came from.

No ROS imports. Everything here touches the disk: call it from a worker thread, never from the event loop
or a ROS callback.
"""
import os
import tempfile
import zipfile

from rover_dashboard import encoders


class ReconError(Exception):
    pass


def inside(root, path):
    """The real path of `path` if it lies inside `root`, else None."""
    root, path = os.path.realpath(root), os.path.realpath(path)
    return path if path == root or path.startswith(root + os.sep) else None


def run_folder(root, run_id):
    """The folder of that run, or ReconError."""
    if not run_id or run_id != os.path.basename(run_id) or run_id.startswith('.'):
        raise ReconError('no run' if not run_id else 'run "%s" is not a folder name' % run_id[:60])
    folder = inside(os.path.expanduser(root), os.path.join(os.path.expanduser(root), run_id))
    if folder is None or not os.path.isdir(folder):
        raise ReconError('run "%s" has no folder in %s' % (run_id, root))
    return folder


def table(root, run_id):
    """objects.csv of the run as bytes."""
    path = os.path.join(run_folder(root, run_id), 'objects.csv')
    try:
        with open(path, 'rb') as source:
            return source.read()
    except OSError as exc:
        raise ReconError('objects.csv of run "%s": %s' % (run_id, exc.strerror or exc))


def members(folder):
    """The files of a run that go into the ZIP: (path, name in the ZIP), the lists first."""
    found = []
    for name in ('objects.csv', 'objects.json'):
        if os.path.isfile(os.path.join(folder, name)):
            found.append((os.path.join(folder, name), name))
    pictures = os.path.join(folder, 'images')
    if os.path.isdir(pictures):
        for name in sorted(os.listdir(pictures)):
            path = os.path.join(pictures, name)
            if name.lower().endswith(('.jpg', '.jpeg')) and os.path.isfile(path) and inside(folder, path):
                found.append((path, 'images/' + name))
    return found


def archive(root, run_id):
    """A ZIP of the run as an open temporary file, positioned at its start, and its size."""
    folder = run_folder(root, run_id)
    files = members(folder)
    if not files:
        raise ReconError('run "%s" has no files yet' % run_id)
    out = tempfile.TemporaryFile()
    with zipfile.ZipFile(out, 'w') as bundle:
        for path, name in files:
            pressed = zipfile.ZIP_STORED if name.startswith('images/') else zipfile.ZIP_DEFLATED
            bundle.write(path, '%s/%s' % (run_id, name), compress_type=pressed)
    size = out.tell()
    out.seek(0)
    return out, size


class Thumbnails:
    """Small copies of the photographs, made once per version of a file."""

    def __init__(self, side=320, quality=60):
        self.side, self.quality = side, quality
        self.made = {}                              # path: (time the file was written, JPEG, description)

    def version(self, root, path):
        """Time the photograph was last written, or None if it cannot be used."""
        real = inside(os.path.expanduser(root), path) if path else None
        try:
            return os.path.getmtime(real) if real else None
        except OSError:
            return None

    def get(self, root, path):
        """(version, JPEG bytes, description) or None."""
        real = inside(os.path.expanduser(root), path) if path else None
        if real is None:
            return None
        try:
            written = os.path.getmtime(real)
            if real in self.made and self.made[real][0] == written:
                return self.made[real]
            with open(real, 'rb') as source:
                data, description = encoders.thumbnail(source.read(), self.side, self.quality)
        except (OSError, ValueError):
            return None
        self.made[real] = (written, data, description)
        return self.made[real]
