"""Exact amplitude and pre-shifted codebook contract."""
from vlaptop import jpeg
import random


def test_pre_shifted_prefix_matches_original_symbols():
    for table in (0,1):
        for symbol,(code,n) in jpeg._HUFF[(table,1)].items():
            size=symbol&15
            prefix,length=jpeg._AC_PREFIX[table][symbol]
            assert length==n+size and prefix==code<<size
            # Verify all magnitudes in every legal amplitude slot;
            # the bit fields must never overlap.
            for magnitude in range(1<<size):
                assert prefix|magnitude == (code<<size)+magnitude


def test_signed_amplitude_matches_original_for_every_baseline_value():
    for value in range(-2047,2048):
        size=abs(value).bit_length()
        magnitude=value if value>=0 else (1<<size)+value-1
        assert jpeg._amp(value)==(size,magnitude)


def test_dense_cache_exact_at_quality100_and_edge_reorder():
    rng=random.Random(123145)
    encoder=jpeg.FrameJpegEncoder()
    for w,h in [(8,8),(33,25),(64,56)]:
        rgb=rng.randbytes(w*h*3)
        for frame in (rgb,bytes(reversed(rgb)),rgb):
            assert encoder.encode(frame,w,h,quality=100)==jpeg.encode_jpeg(frame,w,h,quality=100)
            assert all(len(entry)<=384 for entry in encoder._tiles.values())
