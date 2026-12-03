"""A pair of impressions under a transform, pixel by pixel: the overlap zone
of the foregrounds, its ridge period, the band-passed images and their
normalised correlation. The constants are the conventions of the E0 image
pilot; `gt_pilot` writes them into its record.
"""
import numpy as np
from PIL import Image

from implementation.common import rigid
from implementation.extraction import templates

PERIOD_BAND = (1 / 20.0, 1 / 4.0)   # cycles/px searched for the ridge period
PERIOD_STEP = 0.0025                 # cycles/px: bin of the radial spectrum
RING_WIDTH = 0.25                    # sigma of the band-pass ring / ridge frequency
PATCH_PERIODS = 4                    # side of a patch, in ridge periods
PATCH_INSIDE = 0.8                   # least share of a patch inside the zone
ZONE_MIN_PIXELS = 400                # a smaller zone is skipped and counted
HALF_ANGLE_FACTOR = 0.5              # the gradient tensor gives twice the normal angle
FOREGROUND_LEVEL = 0.5               # a moved foreground pixel above it is inside


class Pair:
    """One pair under one transform, in the pixel frame of b."""

    def __init__(self, gray, image_pair, transform):
        """`gray`: the gray image of each name; `image_pair`: a
        transforms.ImagePair."""
        images, name_a, name_b = image_pair
        self.name_a, self.name_b, self.T = name_a, name_b, tuple(transform)
        self.gray_b, gray_a = gray[name_b], gray[name_a]
        self.height_a, self.shape = gray_a.shape[0], self.gray_b.shape
        self.foreground_a = build_pixel_foreground(images[name_a], gray_a.shape).astype(np.float32)
        self.foreground_b = build_pixel_foreground(images[name_b], self.shape)
        self.zone = self.compute_zone(self.T)
        self.ok = self.zone.sum() >= ZONE_MIN_PIXELS
        if not self.ok:
            return
        self.period = measure_ridge_period(self.gray_b, self.zone)
        self.bandpassed_b = apply_bandpass(self.gray_b, self.period)
        self.bandpassed_a = apply_bandpass(gray_a, self.period)
        self.moved = self._move(self.bandpassed_a, self.T, Image.BILINEAR)

    def compute_zone(self, transform):
        return self.foreground_b & (self._move(self.foreground_a, transform, Image.NEAREST)
                                    > FOREGROUND_LEVEL)

    def compute_correlation(self, transform=None):
        if transform is None:
            return compute_ncc(self.moved, self.bandpassed_b, self.zone)
        return compute_ncc(self._move(self.bandpassed_a, transform, Image.BILINEAR),
                           self.bandpassed_b, self.compute_zone(transform))

    def shift_by_one_period(self, sign=1):
        """The transform moved by one ridge period along the mean ridge
        normal; `sign` -1 moves it the other way."""
        normal_rad = compute_ridge_normal(self.bandpassed_b, self.zone)
        shift_x_px, shift_y_px = (sign * self.period * np.cos(normal_rad),
                                  -sign * self.period * np.sin(normal_rad))
        return (self.T[0], self.T[1] + shift_x_px, self.T[2] + shift_y_px)

    def cut_moved_patch(self, xyt):
        """The patch of moved a around a point of the .xyt frame of b, or None
        when too little of it lies in the zone."""
        window = self._find_patch_window(xyt)
        return None if window is None else self.moved[window]

    def cut_b_patch(self, xyt):
        """The patch of b around a point of the .xyt frame of b, or None when
        too little of it lies in the zone."""
        window = self._find_patch_window(xyt)
        return None if window is None else self.bandpassed_b[window]

    def _find_patch_window(self, xyt):
        """The window of the patch around a point of the .xyt frame of b, or
        None when it leaves the image or too little of it lies in the zone."""
        square_side_px = int(round(PATCH_PERIODS * self.period)) | 1
        half_side_px = square_side_px // 2
        pixel_column, pixel_row = int(round(xyt[0])), int(round(self.shape[0] - xyt[1]))
        if self._is_off_image(pixel_row, pixel_column, half_side_px):
            return None
        window = (slice(pixel_row - half_side_px, pixel_row + half_side_px + 1),
                  slice(pixel_column - half_side_px, pixel_column + half_side_px + 1))
        if self.zone[window].mean() < PATCH_INSIDE:
            return None
        return window

    def _is_off_image(self, pixel_row, pixel_column, half_side_px):
        """True when the square around the pixel leaves the image of b."""
        return (pixel_row - half_side_px < 0 or pixel_column - half_side_px < 0
                or pixel_row + half_side_px + 1 > self.shape[0]
                or pixel_column + half_side_px + 1 > self.shape[1])

    def _move(self, image, transform, resample):
        """An image of a under `transform`, in the pixel frame of b."""
        pil_image = Image.fromarray(np.asarray(image, np.float32), "F")
        out = pil_image.transform((self.shape[1], self.shape[0]), Image.AFFINE,
                                  compute_affine(transform, self.height_a, self.shape[0]),
                                  resample=resample, fillcolor=0.0)
        return np.array(out)


def compute_affine(transform, height_a, height_b):
    """PIL AFFINE coefficients: a pixel (col, row) of b to a pixel of a."""
    inverse_transform = rigid.invert_transform(transform)

    def map_to_a(pixel_column, pixel_row):
        x, y = rigid.apply_transform(inverse_transform, [[pixel_column, height_b - pixel_row]])[0]
        return x, height_a - y

    origin, step_x, step_y = map_to_a(0, 0), map_to_a(1, 0), map_to_a(0, 1)
    return (step_x[0] - origin[0], step_y[0] - origin[0], origin[0], step_x[1] - origin[1],
            step_y[1] - origin[1], origin[1])


def build_pixel_foreground(entry, shape):
    mask = np.kron(entry["fg"], np.ones((templates.BLOCK_PX, templates.BLOCK_PX), bool))
    return mask[:shape[0], :shape[1]]


def measure_ridge_period(image, mask):
    """The ridge period of `image` inside `mask`: the peak of the radial power
    spectrum inside `PERIOD_BAND`."""
    centred = np.where(mask, image - image[mask].mean(), 0.0)
    power = np.abs(np.fft.fft2(centred)) ** 2
    frequency = _compute_radial_frequency(image.shape)
    edges = np.arange(PERIOD_BAND[0], PERIOD_BAND[1] + PERIOD_STEP, PERIOD_STEP)
    means = [power[(frequency >= low) & (frequency < high)].mean()
             for low, high in zip(edges[:-1], edges[1:])]
    peak = int(np.argmax(means))
    return 2.0 / (edges[peak] + edges[peak + 1])


def apply_bandpass(image, period_px):
    ridge_frequency = 1.0 / period_px
    ring = np.exp(-(_compute_radial_frequency(image.shape) - ridge_frequency) ** 2
                  / (2 * (RING_WIDTH * ridge_frequency) ** 2))
    return np.real(np.fft.ifft2(np.fft.fft2(image - image.mean()) * ring))


def _compute_radial_frequency(shape):
    return np.hypot(np.fft.fftfreq(shape[0])[:, None], np.fft.fftfreq(shape[1])[None, :])


def compute_ncc(first, second, mask):
    if mask.sum() < 2:
        return None
    centred_first, centred_second = (first[mask] - first[mask].mean(),
                                     second[mask] - second[mask].mean())
    denominator = np.sqrt((centred_first * centred_first).sum()
                          * (centred_second * centred_second).sum())
    return float((centred_first * centred_second).sum() / denominator) if denominator > 0 else None


def compute_ridge_normal(image, mask):
    gradient_y, gradient_x = np.gradient(image)
    gradient_x_squared, gradient_y_squared, gradient_product = (
        (gradient_x * gradient_x)[mask].sum(), (gradient_y * gradient_y)[mask].sum(),
        (gradient_x * gradient_y)[mask].sum())
    return HALF_ANGLE_FACTOR * np.arctan2(2 * gradient_product,
                                          gradient_x_squared - gradient_y_squared)
