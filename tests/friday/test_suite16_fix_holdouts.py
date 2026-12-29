"""Suite16 fix holdouts: sparse recall rescore is exact,
warmup covers the long-paste class, tokenize unchanged."""
import random

from friday.memory_brain.core import (
    _embed_tokens, _sparse_cosine, _sparse_embed_tokens,
    cosine, tokenize)
from friday.warmup import _PARSE_SHAPES


def test_sparse_cosine_bit_identical_to_dense():
    rng = random.Random(16)
    vocab = ["zebra", "quantum", "note", "topic3", "alpha1",
             "khaana", "mera", "chrome", "x", "report",
             "birthday", "cake", "dost", "pune", "volume"]
    cache = {}
    for _ in range(300):
        a = [rng.choice(vocab) for _ in range(rng.randint(0, 8))]
        b = [rng.choice(vocab) for _ in range(rng.randint(0, 8))]
        dense = cosine(_embed_tokens(a, cache),
                       _embed_tokens(b, cache))
        sparse = _sparse_cosine(
            _sparse_embed_tokens(a, cache),
            _sparse_embed_tokens(b, cache))
        assert sparse == dense, (a, b, sparse, dense)
        # No-cache path agrees too.
        assert _sparse_cosine(
            _sparse_embed_tokens(a),
            _sparse_embed_tokens(b)) == dense


def test_sparse_embed_matches_dense_components():
    tokens = ["zebra", "quantum", "zebra", "note"]
    dense = _embed_tokens(tokens)
    sparse = _sparse_embed_tokens(tokens)
    assert sparse == {i: v for i, v in enumerate(dense)
                      if v != 0.0}
    assert _sparse_embed_tokens([]) == {}
    assert _sparse_cosine({}, sparse) == 0.0


def test_warmup_covers_long_paste_class():
    lengths = [len(s) for s in _PARSE_SHAPES]
    assert max(lengths) >= 2400
    # Single-token and repeated-word shapes both present.
    assert any(len(s) >= 2000 and " " not in s
               for s in _PARSE_SHAPES)
    assert any(len(s) >= 2000 and s.count(" ") > 100
               for s in _PARSE_SHAPES)


def test_tokenize_zero_width_still_stripped():
    assert tokenize("ze\u200bbra qua\ufeffntum") == [
        "zebra", "quantum"]
    assert tokenize("Mera KHAANA") == ["mera", "khaana"]
