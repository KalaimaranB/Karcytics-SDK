"""Uneven lighting: fit it and take it out.

A microscope field, a plate photo or a phone photo of a membrane is often
brighter in one place than another because of the light, not the sample.
`illumination(plane)` fits that lighting as a smooth polynomial surface to
the background (objects, dark or bright, are left out of the fit), and
`flatten(plane)` divides it out so the background reads the same everywhere.

Pixels that are not finite (NaN, for example the empty corners a rotation
adds) are ignored by the fit and stay NaN in `flatten`'s result.
"""

from __future__ import annotations

import numpy as np
from skimage.transform import resize

FIT_PX = 128  # the lighting is fitted on a copy this many pixels across
FIT_ORDER = 4  # polynomial order of the lighting surface
OUTLIER_SD = 2.5  # pixels this many robust SDs off the fit are objects, not background
_USABLE = 0.99  # a fitted pixel needs this share of finite source pixels

__all__ = ["FIT_ORDER", "FIT_PX", "OUTLIER_SD", "flatten", "illumination"]


def _powers(order: int) -> list[tuple[int, int]]:
    return [(i, j) for i in range(order + 1) for j in range(order + 1 - i)]


def _poly_terms(order: int) -> np.ndarray:
    axis = np.linspace(-1, 1, FIT_PX)
    y, x = np.meshgrid(axis, axis, indexing="ij")
    return np.stack([x**i * y**j for i, j in _powers(order)], axis=-1).reshape(-1, len(_powers(order)))


def _full_axis(n: int) -> np.ndarray:
    """Each full-size pixel's position on the fitted copy's [-1, 1] axis."""
    on_small = (np.arange(n) + 0.5) * FIT_PX / n - 0.5
    return -1.0 + 2.0 * on_small / (FIT_PX - 1)


def _evaluate(coef: np.ndarray, order: int, h: int, w: int) -> np.ndarray:
    """The fitted polynomial at every full-size pixel, one outer product per x power."""
    x, y = _full_axis(w), _full_axis(h)
    surface = np.zeros((h, w))
    for i in range(order + 1):
        column = sum(c * y**j for (pi, j), c in zip(_powers(order), coef, strict=True) if pi == i)
        surface += np.outer(column, x**i)
    return surface


def illumination(plane: np.ndarray, iterations: int = 5, *, order: int = FIT_ORDER) -> np.ndarray:
    """The image's lighting: a smooth polynomial surface fitted to the background.

    Fitted on a small copy; after each fit, pixels far from it (objects, dark
    or bright) are left out of the next one. Returns a float32 surface the
    shape of `plane`, strictly positive so it can be divided by.
    """
    data = np.asarray(plane, dtype=np.float64)
    if data.ndim != 2:  # noqa: PLR2004 - a plane is 2-D
        raise ValueError(f"illumination() needs a 2-D plane, got shape {data.shape}")
    h, w = data.shape
    finite = np.isfinite(data)
    if not finite.any():
        return np.ones((h, w), np.float32)
    filled = np.where(finite, data, float(np.median(data[finite])))
    small = resize(filled, (FIT_PX, FIT_PX), order=1, anti_aliasing=True, preserve_range=True)
    # a small pixel is trusted only if (nearly) all of it came from finite pixels
    usable = resize(finite.astype(np.float64), (FIT_PX, FIT_PX), order=1, anti_aliasing=True) > _USABLE
    terms = _poly_terms(order)
    values = small.ravel()
    usable = usable.ravel()
    keep = usable.copy()
    coef = np.zeros(terms.shape[1])
    coef[0] = float(np.median(values[usable])) if usable.any() else float(np.median(values))
    for _ in range(iterations):
        if keep.sum() < terms.shape[1]:
            break
        coef, *_ = np.linalg.lstsq(terms[keep], values[keep], rcond=None)
        residual = values - terms @ coef
        spread = 1.4826 * float(np.median(np.abs(residual[keep]))) or 1e-6
        keep = usable & (np.abs(residual) < OUTLIER_SD * spread)
    surface = _evaluate(coef, order, h, w).astype(np.float32)
    return np.maximum(surface, max(float(np.abs(surface).max()) * 1e-3, 1e-6))


def flatten(plane: np.ndarray, iterations: int = 5, *, order: int = FIT_ORDER) -> np.ndarray:
    """`plane` divided by its lighting, so the background reads ≈1 everywhere (float32)."""
    data = np.asarray(plane, dtype=np.float32)
    return data / illumination(data, iterations, order=order)
