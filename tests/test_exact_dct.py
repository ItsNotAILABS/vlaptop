"""Independent original arithmetic expression oracle."""
import random
import unittest
from vlaptop.jpeg import _COS, _CK, _dct, _quantized, _quant_tables

def reference(block):
    tmp=[0.0]*64
    for y in range(8):
        row=block[y*8:(y+1)*8]
        for k in range(8):
            tmp[y*8+k]=0.5*_CK[k]*sum(row[n]*_COS[k][n] for n in range(8))
    out=[0.0]*64
    for x in range(8):
        for k in range(8):
            out[k*8+x]=0.5*_CK[k]*sum(tmp[n*8+x]*_COS[k][n] for n in range(8))
    return out

class ExactDCT(unittest.TestCase):
    def test_transform_exact(self):
        rng=random.Random(21918)
        blocks=[[x]*64 for x in [-128.0,-0.5,0.0,0.5,127.0]]
        blocks += [[float((i%2)*255-128) for i in range(64)]]
        blocks += [[rng.uniform(-128,127) for _ in range(64)] for _ in range(1000)]
        for block in blocks:
            self.assertEqual(_dct(block),reference(block))

    def test_quantization_at_multiple_quality_levels(self):
        from vlaptop.jpeg import _ZZ
        rng=random.Random(89)
        for quality in [1,25,50,75,100]:
            for _ in range(60):
                samples=[rng.uniform(0,255) for _ in range(64)]
                coeff=reference([v-128.0 for v in samples])
                for quant in _quant_tables(quality):
                    expected=[int(round(coeff[_ZZ[i]]/quant[i])) for i in range(64)]
                    self.assertEqual(_quantized(samples,quant),expected)
