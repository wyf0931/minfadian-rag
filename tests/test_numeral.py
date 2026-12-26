"""中文数字与条号直达识别。"""
from app.numeral import cn_to_int, extract_all_article_nos, extract_article_no


def test_cn_to_int_basic():
    assert cn_to_int("五百一十") == 510
    assert cn_to_int("一千一百二十七") == 1127
    assert cn_to_int("十") == 10
    assert cn_to_int("一千二百六十") == 1260
    assert cn_to_int("510") == 510


def test_cn_to_int_invalid():
    assert cn_to_int("") is None
    assert cn_to_int("abc") is None


def test_extract_article_no_chinese_and_arabic():
    assert extract_article_no("第五百一十条说了什么") == 510
    assert extract_article_no("第510条规定") == 510
    assert extract_article_no("第一千一百二十七条") == 1127
    assert extract_article_no("没有条号") is None


def test_extract_all_dedup():
    assert extract_all_article_nos("第510条和第585条，又见第510条") == [510, 585]
