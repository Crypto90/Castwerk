import json
import re
import sys
from pathlib import Path

from speed import explodes

from castwerk import language
from castwerk.language import tr


def test_texts_with_and_without_holes():
    assert tr("please sign in", "de") == "bitte anmelden" and tr("please sign in", "en") == tr("please sign in") == "please sign in"
    assert tr("clip: final.mp4: longer than 60 seconds", "de") == "clip: final.mp4: länger als 60 Sekunden"
    assert tr("Title is missing", "de") == "Titel fehlt"
    assert tr("a sentence that nobody translated", "de") == "a sentence that nobody translated" and tr("", "de") == ""


def test_what_a_user_wrote_stays():
    assert tr("“Title” is not a Ko-fi name", "de") == "„Title“ ist kein Ko-fi-Name"
    assert tr("Mein Text. Title is my favourite word", "de") == "Mein Text. Title is my favourite word"


def test_several_texts_in_one():
    assert tr("Mia: Title is missing\nTom: a poll takes at most 4 answers here", "de") == "Mia: Titel fehlt\nTom: eine Umfrage nimmt hier höchstens 4 Antworten"
    assert tr("Something new happened. Nothing was posted.", "de") == "Something new happened. Es wurde nichts veröffentlicht."


def test_a_message_on_the_phone():
    text = "Live now! → My X (X) waits for you: Castwerk fills it in, you press the button"
    assert tr(text, "de") == "Live now! → My X (X) wartet auf dich: Castwerk füllt ihn aus, du drückst den Knopf"
    assert tr("Rehearsal: nothing will be sent", "de") == "Probe: Es wird nichts gesendet"


def test_an_unknown_language_is_english():
    assert tr("please sign in", "xx") == "please sign in" and language.CODES[0] == "en"


def test_every_text_has_a_german_version():
    """After a new text: write it into castwerk/languages/de.json, or into tools/not_for_people.json if nobody ever reads it."""
    sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
    import texts

    assert texts.missing() == []


def test_the_german_table_fits():
    for text, german in json.loads((language.FOLDER / "de.json").read_text()).items():
        holes = re.findall(r"\{(\d*)\}", german)
        assert len(holes) == text.count("{}") and (not any(holes) or sorted(map(int, holes)) == list(range(len(holes)))), text
        assert (text[:1] == " ", text[-1:] == " ", text.count("\n")) == (german[:1] == " ", german[-1:] == " ", german.count("\n")), text


def test_a_hostile_text_takes_no_time():
    """A foreign server may have said it. Everybody else waits while it is translated."""
    shapes = (lambda text: text, lambda text: f"x{text}", lambda text: f"{(' → ' * len(text))[: len(text)]}{text}")
    for unit in (" → ", " (", ") ", ": ", "\n", ". A", "“", " → x (y) ", "a: "):
        for size in (900, 4900, 200_000):
            for number, shape in enumerate(shapes):
                assert not explodes(lambda size, unit=unit, shape=shape: tr(shape((unit * size)[:size]), "de"), size), (unit, size, number)


def test_the_first_place_that_fits():
    """A hole takes as little as it can, and gives back what is needed for the rest."""
    for pieces, text, found in (
        (["", " is ", ""], "a is b is c", ["a", "b is c"]), (["x", "x"], "x", None), (["x", "x"], "xx", [""]), (["", "ab", "b"], "aabb", ["a", ""]),
        (["", "ab", "b"], "aab", None), (["a", "", "c"], "abc", ["", "b"]), (["", ": ", ""], "one: two: three", ["one", "two: three"]),
    ):
        parts = language._parts(pieces, text)
        assert (parts and [text[start:end] for start, end in parts]) == found
        usual = re.fullmatch("(.*?)".join(map(re.escape, pieces)), text, re.S)
        assert (list(usual.groups()) if usual else None) == found
