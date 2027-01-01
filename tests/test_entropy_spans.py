"""Block-local AC spans retain exact byte stuffing and DC predictors."""
import random
from vlaptop import jpeg


def test_span_composition_matches_original_writer():
    rng=random.Random(578)
    original,spans=jpeg._Bits(),jpeg._Bits()
    for n in range(700):
        # Include aligned and unaligned spans, zero suffixes and forced 0xff.
        length=rng.randrange(1,2000)
        value=(1<<length)-1 if n%10==0 else rng.getrandbits(length)
        spans.put_span(value,length)
        remaining=length
        while remaining:
            part=min(13,remaining)
            remaining-=part
            original.put(value>>remaining,part)
        assert spans.n==original.n and spans.acc==original.acc
        assert spans.n<8 and spans.acc.bit_length()<=spans.n
        assert spans.buf==original.buf
    spans.flush();original.flush()
    assert spans.buf==original.buf


def test_compact_and_dense_fallback_exact_dc_ac():
    rng=random.Random(77541)
    # Long zero runs, EOB, negative magnitude, all amplitude sizes;
    # all-1023 AC blocks exercise the bounded raw-coefficient fallback.
    vectors=[
        [4]+[0]*63,
        [-8]+[0]*31+[-25]+[0]*30+[511],
        [7]+[1023]*63,
    ]
    for _ in range(120):
        vectors.append([rng.randrange(-1023,1024)]+[
            rng.randrange(-511,512) if rng.randrange(3)==0 else 0 for _ in range(63)])
    styles=set()
    old,new=jpeg._Bits(),jpeg._Bits()
    p,q=[0]*3,[0]*3
    for i in range(len(vectors)-2):
        tile=vectors[i]+vectors[i+1]+vectors[i+2]
        # Guarantee an all-dense tile as well, with a different DC predecessor.
        if i==2:tile=vectors[2]*3
        packed=jpeg._TILE_COEFF.pack(*tile)
        compiled=jpeg._compile_tile(packed)
        styles.add(len(compiled)==jpeg._TILE_COEFF.size)
        assert len(compiled)<=384
        jpeg._emit_tile(new,compiled,q)
        for channel in range(3):
            p[channel]=jpeg._emit_block(old,tile[channel*64:(channel+1)*64],p[channel],0 if channel==0 else 1)
        assert p==q and old.acc==new.acc and old.n==new.n and old.buf==new.buf
    assert styles=={True,False}
    old.flush();new.flush()
    assert old.buf==new.buf


def test_cache_raw_payload_budget_and_quality_transitions():
    r=random.Random(82316)
    e=jpeg.FrameJpegEncoder()
    for quality in [75,100,1,75]:
        data=r.randbytes(31*23*3)
        assert e.encode(data,31,23,quality=quality)==jpeg.encode_jpeg(data,31,23,quality=quality)
        assert all(len(entry)<=384 for entry in e._tiles.values())
        assert sum(map(len,e._tiles.values()))<=jpeg._MAX_CACHED_TILES*384
