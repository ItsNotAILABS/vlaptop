"""Exact full JPEG output, bounded per-instance coefficient reuse."""
import random
from concurrent.futures import ThreadPoolExecutor
import pytest
from vlaptop import jpeg
from vlaptop.board import Board


@pytest.mark.parametrize("width,height", [(1, 1), (8, 8), (9, 13), (31, 17), (64, 64)])
@pytest.mark.parametrize("quality", [1, 50, 75, 100])
def test_frame_cache_exact_edges_and_quality(width, height, quality):
    rng = random.Random(width * 100 + height + quality)
    frame = rng.randbytes(width * height * 3)
    encoder = jpeg.FrameJpegEncoder()
    exact = jpeg.encode_jpeg(frame, width, height, quality=quality)
    assert encoder.encode(frame, width, height, quality=quality) == exact
    assert encoder.encode(frame, width, height, quality=quality) is encoder._jpeg
    changed = bytearray(frame)
    changed[-1] ^= 127
    assert encoder.encode(changed, width, height, quality=quality) == jpeg.encode_jpeg(changed, width, height, quality=quality)


def test_only_exact_tiles_reused_and_dc_predictors_rebuilt(monkeypatch):
    width, height = 24, 8
    a, b, c = bytes((255, 0, 0)) * 8, bytes((0, 255, 0)) * 8, bytes((0, 0, 255)) * 8
    frame = (a+b+c)*8
    reordered = (c+b+a)*8
    encoder = jpeg.FrameJpegEncoder()
    assert encoder.encode(frame, width, height) == jpeg.encode_jpeg(frame, width, height)
    called = []
    original = jpeg._tile_coefficients
    def count(tile, qy, qc):
        called.append(tile)
        return original(tile, qy, qc)
    monkeypatch.setattr(jpeg, "_tile_coefficients", count)
    assert encoder.encode(reordered, width, height) == jpeg.encode_jpeg(reordered, width, height)
    assert called == [], "all exact tiles reused even at new positions"
    revised = bytearray(reordered)
    revised[0] ^= 255
    assert encoder.encode(revised, width, height) == jpeg.encode_jpeg(revised, width, height)
    assert len(called) == 1
    # A quality transition cannot reuse old quantized coefficients.
    assert encoder.encode(revised, width, height, quality=100) == jpeg.encode_jpeg(revised, width, height, quality=100)
    assert len(called) == 4


def test_cache_retains_only_current_frame_and_fallback(monkeypatch):
    a, b = bytes((17, 18, 19))*64, bytes((200, 30, 40))*64
    encoder = jpeg.FrameJpegEncoder()
    encoder.encode(a, 8, 8)
    encoder.encode(b, 8, 8)
    assert set(encoder._tiles) == {b}
    assert encoder._rgb == b
    monkeypatch.setattr(jpeg, "_MAX_CACHED_TILES", 1)
    frame = a+b
    assert encoder.encode(frame, 8, 16) == jpeg.encode_jpeg(frame, 8, 16)
    assert encoder._tiles == {} and encoder._rgb is None and encoder._jpeg is None


def test_mutable_caller_and_independent_seats():
    first, second = jpeg.FrameJpegEncoder(), jpeg.FrameJpegEncoder()
    frame = bytearray(bytes((1, 2, 3))*64)
    first.encode(frame, 8, 8)
    frame[0] = 250
    expected = jpeg.encode_jpeg(frame, 8, 8)
    assert first.encode(frame, 8, 8) == expected
    assert second._tiles == {} and second._rgb is None
    assert second.encode(frame, 8, 8) == expected
    assert first._tiles is not second._tiles


def test_shared_encoder_serializes_independent_captures():
    rng = random.Random(77)
    frames = [rng.randbytes(9*13*3) for _ in range(10)]
    encoder = jpeg.FrameJpegEncoder()
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(lambda frame: encoder.encode(frame, 9, 13), frames)) == [
            jpeg.encode_jpeg(frame, 9, 13) for frame in frames
        ]


def test_bit_writer_retains_only_pending_suffix():
    bits = jpeg._Bits()
    for n in range(20000):
        bits.put(n, 13)
        assert bits.n < 8 and bits.acc.bit_length() <= bits.n
    bits.flush()
    assert bits.n == 0 and bits.acc == 0


def test_original_board_capture_exact_across_crops_and_mutations():
    board = Board()
    for box, scale in [(board.bounds(), 320), ({"x":11,"y":9,"w":71,"h":51}, 43),
                       ({"x":300,"y":170,"w":29,"h":23}, 29)]:
        for pointer in ((10, 10), (213, 123)):
            board.pointer = pointer
            board.paint()
            from vlaptop.board import _fit
            rgb, w, h = _fit(board._crop(box), box["w"], box["h"], scale)
            assert board.capture(box, max_w=scale) == jpeg.encode_jpeg(rgb, w, h)

@pytest.mark.parametrize("box",[
    {"x":0,"y":0,"w":13,"h":9},{"x":-5,"y":-3,"w":7,"h":6},
    {"x":8,"y":5,"w":13,"h":11},{"x":20,"y":0,"w":4,"h":8},
    {"x":0,"y":20,"w":10,"h":4},{"x":20,"y":20,"w":4,"h":3},
    {"x":2,"y":2,"w":0,"h":-1}])
def test_crop_row_copy_matches_original_clamp(box):
    board=Board(13,9)
    board.pixels[:]=random.Random(54).randbytes(13*9*3)
    x0,y0=max(0,int(box["x"])),max(0,int(box["y"]))
    w,h=max(1,int(box["w"])),max(1,int(box["h"]))
    expected=bytearray()
    for yy in range(h):
        for xx in range(w):
            sy,sx=min(board.h-1,y0+yy),min(board.w-1,x0+xx)
            start=(sy*board.w+sx)*3
            expected.extend(board.pixels[start:start+3])
    assert board._crop(box)==bytes(expected)
