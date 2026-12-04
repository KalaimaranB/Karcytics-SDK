"""contrib.imaging: LZW-compressed TIFFs (Syngene, ImageJ) open without imagecodecs; RGB samples are named."""

import numpy as np
import pytest
from PIL import Image

from karcytics_sdk.contrib.imaging import read_image


def test_an_lzw_grey_tiff_opens_with_its_16_bits(tmp_path):
    pixels = (np.arange(60 * 80, dtype=np.uint32).reshape(60, 80) * 13 % 65536).astype(np.uint16)
    path = tmp_path / "chemi.tif"
    Image.fromarray(pixels).save(path, compression="tiff_lzw")
    image = read_image(path)
    assert image.dtype == np.uint16
    assert np.array_equal(image.plane(), pixels)


def test_an_lzw_rgba_tiff_opens_as_named_colours(tmp_path):
    rgba = np.zeros((40, 50, 4), np.uint8)
    rgba[..., 0], rgba[..., 3] = 200, 255
    path = tmp_path / "gbox.tif"
    Image.fromarray(rgba, mode="RGBA").save(path, compression="tiff_lzw")
    image = read_image(path)
    assert image.channel_names == ["Red", "Green", "Blue", "Alpha"]
    assert int(image.plane(c=0).max()) == 200


def test_an_uncompressed_rgb_tiff_names_its_colours(tmp_path):
    import tifffile

    path = tmp_path / "photo.tif"
    tifffile.imwrite(path, np.zeros((10, 12, 3), np.uint8), photometric="rgb")
    assert read_image(path).channel_names == ["Red", "Green", "Blue"]


def test_a_grey_tiff_keeps_its_default_name(tmp_path):
    import tifffile

    path = tmp_path / "grey.tif"
    tifffile.imwrite(path, np.zeros((10, 12), np.uint16))
    assert read_image(path).channel_names == ["grey"]
    with pytest.raises(FileNotFoundError):
        read_image(tmp_path / "missing.tif")
