"""Exact row-band reuse only; synthetic local framebuffer fixtures."""
import random
import unittest
from unittest.mock import patch
from vlaptop import jpeg

class ExactBandReuseTest(unittest.TestCase):
    def test_one_changed_band_uses_only_its_tiles_and_preserves_scan(self):
        w,h=47,19
        rng=random.Random(71)
        first=rng.randbytes(w*h*3)
        mutable=bytearray(first)
        for y in range(8,11):
            for x in range(5,8):
                i=(y*w+x)*3
                mutable[i:i+3]=b'\x01\x02\x03'
        encoder=jpeg.FrameJpegEncoder()
        encoder.encode(first,w,h)
        with patch.object(jpeg,'_tile',wraps=jpeg._tile) as tile:
            result=encoder.encode(mutable,w,h)
            self.assertEqual(tile.call_count,(w+7)//8)
        self.assertEqual(result,jpeg.encode_jpeg(bytes(mutable),w,h))
        # Changing mutable caller storage never changes retained immutable basis.
        mutable[-1]^=1
        self.assertNotEqual(bytes(mutable),encoder._rgb)
        with patch.object(jpeg,'_tile',wraps=jpeg._tile) as tile:
            result=encoder.encode(mutable,w,h)
            self.assertEqual(tile.call_count,(w+7)//8)
        self.assertEqual(result,jpeg.encode_jpeg(bytes(mutable),w,h))
    def test_duplicate_tile_references_and_geometry_quality_reset(self):
        encoder=jpeg.FrameJpegEncoder()
        w,h=320,184
        raw=bytes((18,22,46))*(w*h)
        encoder.encode(raw,w,h)
        pairs=[p for band in encoder._bands for p in band]
        self.assertEqual(len(pairs),920)
        self.assertEqual(len({id(pair) for pair in pairs}),1)
        self.assertEqual(len(encoder._tiles),1)
        with patch.object(jpeg,'_tile',wraps=jpeg._tile) as tile:
            encoder.encode(raw,w,h,quality=100)
            self.assertEqual(tile.call_count,920)
        self.assertEqual(encoder.encode(raw,w,h,quality=100),jpeg.encode_jpeg(raw,w,h,quality=100))
        encoder._clear()
        self.assertEqual(encoder._bands,())
        self.assertEqual(encoder._tiles,{})
        self.assertIsNone(encoder._rgb)
    def test_cache_bypass_clears_bands(self):
        encoder=jpeg.FrameJpegEncoder()
        encoder.encode(bytes((1,2,3))*64,8,8)
        with patch.object(jpeg,'encode_jpeg',return_value=b'fixture') as fallback:
            with patch.object(jpeg,'_MAX_CACHED_TILES',1):
                self.assertEqual(encoder.encode(bytes((1,2,3))*128,16,8),b'fixture')
                fallback.assert_called_once()
        self.assertEqual(encoder._bands,())
        self.assertEqual(encoder._tiles,{})
        self.assertIsNone(encoder._rgb)

if __name__=='__main__':unittest.main()
