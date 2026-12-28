"""Unit tests for Kruti Dev 010 and Softkey Chanakya → Unicode maps."""
from __future__ import annotations

import pytest

from app.services.ingestion.legacy_hindi_maps import chanakya_to_unicode, krutidev_to_unicode


def test_krutidev_known_phrases():
    assert krutidev_to_unicode("dkj[kkuksa dh la[;k") == "कारखानों की संख्या"
    assert "कार्यरत" in krutidev_to_unicode("dk;Zjr")


def test_krutidev_passthrough_empty():
    assert krutidev_to_unicode("") == ""


def test_chanakya_known_phrases():
    assert chanakya_to_unicode("ÖæÚUÌ") == "भारत"
    assert chanakya_to_unicode("ßæãUÙ ·¤æ Ùæ×") == "वाहन का नाम"
    assert chanakya_to_unicode("ç·¤âè") == "किसी"
    assert "दिल्ली" in chanakya_to_unicode("çÎËÜè")


def test_chanakya_empty():
    assert chanakya_to_unicode("") == ""


@pytest.mark.parametrize(
    ("chanakya", "unicode"),
    [
        # #162: v / w / { / } are glyphs in Chanakya text, not digits.
        ("·¤è â¢wØæ", "की संख्या"),
        ("¥æÅUæð çÚUvàææ°¢", "आटो रिक्शाएं"),
        ("ÅñUçvâØæ¢", "टैक्सियां"),
        ("âæÿæÚU ÃØçvÌ", "साक्षर व्यक्ति"),
        ("çâçv·¤×", "सिक्किम"),
        ("âU{Õç‹ÏÌ", "सम्बन्धित"),
        ("©U}æÚU ÂýÎðàæ", "उत्तर प्रदेश"),
    ],
)
def test_chanakya_half_letters_and_short_i_after_cluster(chanakya, unicode):
    assert chanakya_to_unicode(chanakya) == unicode


@pytest.mark.parametrize(
    ("kruti", "unicode"),
    [
        # Abbreviation mark typed with the 0 key (transport 10.2(ख)).
        ("flLVe fy0 dh", "सिस्टम लि॰ की"),
        ("flLVe fy0] fnYyh", "सिस्टम लि॰, दिल्ली"),
        # Numbers stay numbers.
        ("10-2¼[k½", "10.2(ख)"),
        ('o"kZ 2015', "वर्ष 2015"),
        ("2015&16", "2015-16"),
    ],
)
def test_krutidev_abbreviation_mark_not_numbers(kruti, unicode):
    assert krutidev_to_unicode(kruti) == unicode


@pytest.mark.parametrize(
    ("kruti", "unicode"),
    [
        ("d{kkvkas", "कक्षाओं"),  # ं keyed before े (chap11 table 11.3)
        ("d{kkvksa", "कक्षाओं"),
        ("vkSj", "और"),
        ("vkb", "आइ"),  # आ alone is unchanged
    ],
)
def test_krutidev_aa_plus_e_sign_is_o(kruti, unicode):
    assert krutidev_to_unicode(kruti) == unicode


def test_chanakya_abbreviation_mark():
    # ® is the 0 key in Chanakya; after a letter it is the abbreviation mark.
    assert chanakya_to_unicode("çÜ®") == "लि॰"
