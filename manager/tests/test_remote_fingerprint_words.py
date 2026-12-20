"""The fingerprint as words for the human comparison: the exact mapping, the integrity of the word list, bad input."""
import hashlib
import random
import re

import pytest

from utils.remote import identity as ident

VECTOR_FP = '1bf899b9895eaa5b48c3ef4b102894b8ae322ff4be06dae53615c21fa63c63de'     # SHA-256 of b'unitotem-test-vector'
VECTOR_WORDS = ['dimple', 'fridge', 'unmixable', 'passable', 'grab', 'daily', 'approve']
LIST_SHA256 = '6d557f0693958fb5e650b68b5bee585eb82cf4da32965505c789e924743bc522'    # eff_large_wordlist.txt, one word per line


def test_fixed_vector():
    assert hashlib.sha256(b'unitotem-test-vector').hexdigest() == VECTOR_FP
    assert ident.fingerprint_words(VECTOR_FP) == VECTOR_WORDS


def test_algorithm_spelled_out():
    """n = first 12 bytes big-endian; word i = list[(n // 7776**i) % 7776]"""
    words = ident._load_words()
    n = int(VECTOR_FP[:24], 16)
    assert VECTOR_WORDS == [words[(n // 7776 ** i) % 7776] for i in range(7)]


def test_colon_and_case_forms_give_the_same_words():
    assert ident.fingerprint_words(ident.format_fingerprint(VECTOR_FP)) == VECTOR_WORDS
    assert ident.fingerprint_words(VECTOR_FP.upper()) == VECTOR_WORDS


def test_seven_words_by_default_and_a_prefix_for_fewer():
    assert len(ident.fingerprint_words(VECTOR_FP)) == 7
    assert ident.fingerprint_words(VECTOR_FP, 3) == VECTOR_WORDS[:3]


def test_a_real_certificate_gives_seven_listed_words():
    cert, _ = ident.generate_identity()
    words = ident.fingerprint_words(ident.fingerprint(cert))
    assert len(words) == 7 and set(words) <= set(ident._load_words())


def test_no_collisions_over_a_sample_and_one_bit_changes_the_phrase():
    rnd = random.Random(1)
    seen = set()
    for _ in range(1000):
        digest = hashlib.sha256(rnd.randbytes(16)).hexdigest()
        phrase = tuple(ident.fingerprint_words(digest))
        assert phrase not in seen
        seen.add(phrase)
        flipped = format(int(digest, 16) ^ (1 << (255 - rnd.randrange(96))), '064x')    # a bit inside the used 96
        assert tuple(ident.fingerprint_words(flipped)) != phrase


def test_word_list_integrity():
    words = ident._load_words()
    assert len(words) == 7776 == len(set(words))
    assert all(re.fullmatch(r'[a-z-]+', w) for w in words)
    assert words[0] == 'abacus' and words[-1] == 'zoom'
    with open(ident.WORDLIST, 'rb') as f:
        assert hashlib.sha256(f.read()).hexdigest() == LIST_SHA256


def test_a_damaged_list_is_refused(tmp_path, monkeypatch):
    bad = tmp_path / 'list.txt'
    bad.write_text('abacus\nabacus\n')
    monkeypatch.setattr(ident, 'WORDLIST', str(bad))
    ident._load_words.cache_clear()
    try:
        with pytest.raises(RuntimeError):
            ident.fingerprint_words(VECTOR_FP)
    finally:
        monkeypatch.undo()
        ident._load_words.cache_clear()


@pytest.mark.parametrize('bad', ['', None, 'xyz', 'g' * 64, VECTOR_FP[:-1], VECTOR_FP + '0', 5, '12:34'])
def test_invalid_fingerprint_raises_value_error(bad):
    with pytest.raises(ValueError):
        ident.fingerprint_words(bad)


@pytest.mark.parametrize('count', [0, -1, 21, 'a', None])
def test_invalid_count_raises_value_error(count):
    with pytest.raises(ValueError):
        ident.fingerprint_words(VECTOR_FP, count)
