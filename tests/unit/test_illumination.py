"""contrib.illumination: fit uneven lighting and divide it out."""

import numpy as np
import pytest

from karcytics_sdk.contrib.illumination import flatten, illumination


def _lit_field(h: int = 300, w: int = 400) -> tuple[np.ndarray, np.ndarray]:
    y, x = np.mgrid[0:h, 0:w]
    # a sideways ramp and a vignette darker towards the corners, plus camera noise
    light = 100.0 + 0.15 * x + 0.1 * y - 2.5e-4 * ((x - 220) ** 2 + (y - 140) ** 2)
    noise = np.random.default_rng(0).normal(0, 1.0, light.shape)
    return light, light + noise


def test_a_smooth_lighting_ramp_is_recovered():
    light, plane = _lit_field()
    surface = illumination(plane)
    assert surface.shape == plane.shape
    assert surface.dtype == np.float32
    assert np.abs(surface / light - 1).max() < 0.02


def test_objects_dark_or_bright_are_left_out_of_the_fit():
    light, plane = _lit_field()
    plane[50:110, 50:110] *= 3.0  # a bright object
    plane[180:260, 250:330] *= 0.2  # a dark one
    surface = illumination(plane)
    background = np.ones_like(plane, bool)
    background[40:120, 40:120] = False
    background[170:270, 240:340] = False
    assert np.abs(surface[background] / light[background] - 1).max() < 0.03


def test_flatten_makes_the_background_even_and_keeps_objects():
    light, plane = _lit_field()
    plane[50:110, 50:110] *= 3.0
    flat = flatten(plane)
    assert np.median(flat[200:280, 20:120]) == pytest.approx(1.0, abs=0.03)
    assert np.median(flat[60:100, 60:100]) == pytest.approx(3.0, rel=0.05)


def test_nan_pixels_are_ignored_and_stay_nan():
    light, plane = _lit_field()
    plane[:40, :60] = np.nan  # an empty corner after a rotation
    surface = illumination(plane)
    assert np.isfinite(surface).all()
    assert np.abs(surface[100:, 100:] / light[100:, 100:] - 1).max() < 0.03
    assert np.isnan(flatten(plane)[:40, :60]).all()


def test_the_surface_is_strictly_positive_and_needs_a_2d_plane():
    assert (illumination(np.zeros((50, 50))) > 0).all()
    assert (illumination(np.full((50, 50), np.nan)) == 1).all()
    with pytest.raises(ValueError):
        illumination(np.zeros((3, 50, 50)))
