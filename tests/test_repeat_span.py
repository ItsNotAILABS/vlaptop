"""Byte-exact consecutive compact tile reuse: local virtual RGB only."""
import random
import unittest
from vlaptop import jpeg

def stripe_frame(w, h, tick=0):
    colors = ((19, 31, 42), (112, 52, 29), (19, 31, 42), (0, 0, 0))
    buf = bytearray()
    for y in range(h):
        for x in range(w):
            rgb = colors[(x // 24 + y // 24) % len(colors)]
            if tick and 8 <= y < 11 and tick <= x < tick+3:
                rgb = (255, 255, 255)
            buf.extend(rgb)
    return bytes(buf)

class RepeatSpanTest(unittest.TestCase):
    def test_every_quality_and_edge_matches_full_encoder(self):
        for w,h in [(1,1),(8,8),(16,8),(47,17),(64,32),(81,55)]:
            for quality in (1,50,75,100):
                enc=jpeg.FrameJpegEncoder()
                for tick in (0,12,23,12):
                    rgb=stripe_frame(w,h,tick)
                    self.assertEqual(enc.encode(rgb,w,h,quality=quality),jpeg.encode_jpeg(rgb,w,h,quality=quality))
    def test_repeat_span_is_original_bit_writer_at_every_alignment(self):
        rng=random.Random(9)
        qy,qc=jpeg._quant_tables(75)
        tile=stripe_frame(8,8,4)
        entry=jpeg._compile_tile(jpeg._tile_coefficients(tile,qy,qc))
        self.assertLess(len(entry),jpeg._TILE_COEFF.size)
        span=jpeg._repeat_compact_span(entry)
        for n in range(8):
            a,b=jpeg._Bits(),jpeg._Bits()
            prefix=rng.randrange(1<<n) if n else 0
            if n:
                a.put(prefix,n);b.put(prefix,n)
            pa,pb=[23,-43,5],[23,-43,5]
            jpeg._emit_tile(a,entry,pa);jpeg._emit_tile(b,entry,pb)
            for _ in range(17):
                jpeg._emit_tile(a,entry,pa);b.put_span(*span)
            self.assertEqual(pa,pb)
            self.assertEqual((a.buf,a.acc,a.n),(b.buf,b.acc,b.n))
            a.flush();b.flush();self.assertEqual(a.buf,b.buf)
    def test_dense_and_quality_switch_retains_exact_fallback(self):
        rng=random.Random(55)
        e=jpeg.FrameJpegEncoder()
        raw=rng.randbytes(31*17*3)
        for quality in (75,100,50,100):
            for rgb in (raw,stripe_frame(31,17),raw):
                self.assertEqual(e.encode(rgb,31,17,quality=quality),jpeg.encode_jpeg(rgb,31,17,quality=quality))
        self.assertLessEqual(len(e._tiles),jpeg._MAX_CACHED_TILES)
        self.assertTrue(all(len(x)<=jpeg._TILE_COEFF.size for x in e._tiles.values()))

if __name__=="__main__": unittest.main()
