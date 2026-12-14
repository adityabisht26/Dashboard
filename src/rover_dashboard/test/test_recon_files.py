"""The recon downloads: the table, the ZIP and the small photographs, and nothing outside the recon folder."""
import io
import os
import zipfile

import cv2
import numpy as np
import pytest

from rover_dashboard import encoders, recon_files


@pytest.fixture
def root(tmp_path):
    run = tmp_path / 'recon' / 'run_a'
    (run / 'images').mkdir(parents=True)
    (run / 'objects.csv').write_text('id,class\n1,hammer\n')
    (run / 'objects.json').write_text('{"objects": []}')
    picture = (np.random.default_rng(4).random((720, 1280, 3)) * 255).astype(np.uint8)
    cv2.imwrite(str(run / 'images' / 'object_001_hammer.jpg'), picture)
    (run / 'images' / 'notes.txt').write_text('not a photograph')
    (tmp_path / 'secret.csv').write_text('outside')
    return str(tmp_path / 'recon')


def test_the_table_of_a_run_is_read(root):
    assert recon_files.table(root, 'run_a') == b'id,class\n1,hammer\n'


@pytest.mark.parametrize('run', ['', '..', '../recon/run_a', 'run_a/images', '.hidden', 'no_such_run', '/etc'])
def test_a_run_that_is_not_a_folder_of_the_recon_root_is_refused(root, run):
    with pytest.raises(recon_files.ReconError):
        recon_files.table(root, run)


def test_a_link_out_of_the_recon_folder_is_not_followed(root, tmp_path):
    os.symlink(str(tmp_path), os.path.join(root, 'way_out'))
    with pytest.raises(recon_files.ReconError):
        recon_files.run_folder(root, 'way_out')
    assert recon_files.inside(root, os.path.join(root, 'way_out', 'secret.csv')) is None
    assert recon_files.inside(root, os.path.join(root, 'run_a', 'objects.csv'))


def test_the_zip_holds_the_lists_and_the_photographs(root):
    source, size = recon_files.archive(root, 'run_a')
    data = source.read()
    source.close()
    assert len(data) == size
    with zipfile.ZipFile(io.BytesIO(data)) as bundle:
        assert bundle.namelist() == ['run_a/objects.csv', 'run_a/objects.json',
                                     'run_a/images/object_001_hammer.jpg']
        assert bundle.read('run_a/objects.csv') == b'id,class\n1,hammer\n'
        assert bundle.testzip() is None


def test_a_run_without_files_gives_no_zip(root):
    os.mkdir(os.path.join(root, 'empty'))
    with pytest.raises(recon_files.ReconError, match='no files'):
        recon_files.archive(root, 'empty')


def test_a_small_photograph_is_made_once_per_version_of_the_file(root):
    path = os.path.join(root, 'run_a', 'images', 'object_001_hammer.jpg')
    made = recon_files.Thumbnails(side=320)
    version, data, description = made.get(root, path)
    assert description == {'w': 320, 'h': 180} and encoders.jpeg_size(data) == (320, 180)
    assert version == made.version(root, path)
    assert made.get(root, path)[1] is data              # the same bytes, not made again
    os.utime(path, (version + 5, version + 5))          # the object map wrote a better photograph
    assert made.get(root, path)[0] == version + 5 and made.get(root, path)[1] is not data


def test_a_photograph_outside_the_recon_folder_is_not_served(root, tmp_path):
    made = recon_files.Thumbnails()
    assert made.get(root, str(tmp_path / 'secret.csv')) is None
    assert made.version(root, '/etc/hostname') is None
    assert made.get(root, '') is None
    assert made.get(root, os.path.join(root, 'run_a', 'images', 'notes.txt')) is None    # not a picture
