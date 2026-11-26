"""D233 (reading form): a chat, Builder or terminal build reads only what HER words ask to read, in one strict form.

The form (``toolsmith_host.knowledge.reading_subjects``): her text is split into clauses (sentence marks, commas, new
lines, "and", "then"). After a polite start ("please", "can you", ...) is taken off, a clause reads only when it is
an asking word (add, find, find me, get, get me, download, fetch, give me, I want, I need, I'd like, I would like), up to
three small words (a, the, some, free, offline, wikipedia, how-to, ...), a reading noun, then about / on / for / of and a
subject of 1 to 5 words; or the asking word, the small words, a subject of 1 to 4 words and the reading noun last. The
build's topics are exactly those subjects (lower case, once each, at most three). Anything else reads nothing. The table
is the owner's lead's (11-16), with the fourth round's rows: a second-form subject of filler words only is none,
"to my bot" and "please" come off before matching, more than five subject words read nothing, "articles of" is not a
reading ask.
"""

from __future__ import annotations

import pytest

from puffpai_core.zone3.toolsmith_host import knowledge as K

#: Her words and the one subject each must read.
MUST = [
    ("add books about first aid", ["first aid"]),
    ("find me a first aid manual", ["first aid"]),
    ("add a guide on water purification", ["water purification"]),
    ("get wikipedia articles on water purification", ["water purification"]),
    ("get pdfs on foraging", ["foraging"]),
    ("add documents about solar power", ["solar power"]),
    ("add literature about canning", ["canning"]),
    ("I need a cookbook for my slow cooker", ["my slow cooker"]),    # "my" is refused only in the second form
    ("add first aid manuals", ["first aid"]),
    ("add manuals for my generator", ["my generator"]),
    ("find guides on water purification", ["water purification"]),
    ("find how-to guides for canning", ["canning"]),
    ("add tutorials on ham radio", ["ham radio"]),
    ("add papers on radio repeaters", ["radio repeaters"]),
    ("add references on edible plants", ["edible plants"]),
    ("add knowledge on first aid", ["first aid"]),
    ("add first-aid booklets", ["first-aid"]),
    ("get water purification guides", ["water purification"]),
    ("connect my ComfyUI, and add some books about first aid", ["first aid"]),     # the ComfyUI clause reads nothing
    ("Please can you add books about knots to my bot?", ["knots"]),
    # fourth round: tails come off the clause before either form; "books of" stays a reading ask
    ("add first aid manuals to my bot", ["first aid"]),
    ("add first aid manuals please", ["first aid"]),
    ("add a manual for my ComfyUI", ["my comfyui"]),          # accepted: her own words name the subject
    ("add books of poems", ["poems"]),
    ("add books about one two three four five", ["one two three four five"]),
]
MUST_NOT = [
    # "cookbooks" has no subject in this form: the card tells her the form ("say what to read, like: add books about ...")
    "find me a recipe app and some cookbooks",
    "connect my ComfyUI", "I want to know how to connect ComfyUI", "make a study timer", "I want to track my reading",
    "I need to track my reading", "I want to sell my books", "I need an app to sell textbooks",
    "I want to make an app for my books", "I need to link my Google Docs", "I want to connect my docs folder",
    "I want to track books I read", "don't add any books, just connect my ComfyUI",
    "I need text alerts when the stock drops", "get a text when my package arrives", "add my guide dog's vet visits",
    "find some reading glasses deals", "a book club scheduler app", "add a book club app", "add a reading list app",
    "an e-book reader app", "connect my Calibre ebook server", "add my ebook library", "add Wikipedia search tool app",
    "put my photos in my library", "teach me chess openings app", "build a guide dog tracker",
    "I want to learn about first aid",
    # a reading noun inside another word is no reading noun
    "a booking app", "add booking about hotels", "add bookkeeping about taxes", "add notebooks about physics",
    "connect my facebook", "add facebook posts about cats", "find particles about physics", "add manually about first aid",
    # the small words alone are no subject
    "add some good books", "get wikipedia articles",
    # "to ..." before the noun is a verb, never a subject ("to scan", "to read", "to find"); "how to" has none
    "I need to scan documents", "I want to read books", "I need to find manuals", "add how to guides",
    # fourth round: a second-form subject made only of filler words is no subject; "articles of" is no reading ask;
    # more than five subject words read nothing
    "add that book", "add bot manuals", "get server documentation", "add search tutorials", "add the it guides",
    "find me guides", "get me texts", "add articles of incorporation", "add books about one two three four five six",
]
#: Rows of the lead's table that do NOT hold under the form as written (reported, not special-cased).
FORM_MISSES: list = [
    # none now: "I need to scan documents" read "to scan" until "to" joined the words that refuse a subject before the noun
]


@pytest.mark.parametrize("words, subjects", MUST)
def test_her_words_that_ask_for_reading_read_exactly_their_subject(words, subjects):
    assert K.reading_subjects(words) == subjects
    for mark in ({"chat": {"c": 1}}, {"asked_as": "app"}):
        b = {"goal": "an app", "jobs_in": [], "read_subjects": K.reading_subjects(words), **mark}
        assert K.wanted(b) is True and K.fixed_subjects(b) == subjects


@pytest.mark.parametrize("words", MUST_NOT)
def test_her_words_that_do_not_ask_for_reading(words):
    assert K.reading_subjects(words) == []
    for mark in ({"chat": {"c": 1}}, {"asked_as": "app"}):
        b = {"goal": words, "jobs_in": [], "read_subjects": K.reading_subjects(words), **mark}
        assert K.wanted(b) is False and K.fixed_subjects(b) == []


@pytest.mark.parametrize("words, got", FORM_MISSES)
def test_rows_the_form_does_not_hold_are_known(words, got):
    """Kept visible: the form reads these, and the subject is on her card before her Yes."""
    assert K.reading_subjects(words) == got


def test_at_most_three_subjects_once_each_lower_case():
    words = ("add books about Knots. add books about knots; add guides on canning, get pdfs on foraging "
             "and add manuals on radios")
    assert K.reading_subjects(words) == ["knots", "canning", "foraging"]
    assert K.merged_subjects(["knots"], ["canning", "knots"], ["a", "b"]) == ["knots", "canning", "a"]


def test_a_subject_that_could_never_be_a_topic_is_not_even_kept():
    """A digit, a key shape or an address in the subject: it is never sent, so it is not kept on the build either."""
    for words in ("add books about sk-live-4f9a8b7c6d5e4f3a2b1c", "add books about ghp_A1b2C3d4E5f6G7h8I9j0",
                  "add books about jane at example dot com", "add books about room 101"):
        assert K.reading_subjects(words) == [], words


@pytest.mark.parametrize("model", [
    "A study timer app, with articles on study techniques",
    "An offline map app; find books about map reading for its library",
])
def test_the_models_words_never_turn_reading_on(model):
    """Only the subjects kept from her own words count; a model's goal or job text is never read for this."""
    b = {"goal": model, "jobs_in": [{"name": model[:80], "does": model}], "chat": {"c": 1},
         "read_subjects": K.reading_subjects("make a study timer")}
    assert K.wanted(b) is False and K.fixed_subjects(b) == []
    assert K.wanted({k: v for k, v in b.items() if k != "read_subjects"}) is False      # nothing kept: no reading


def test_books_only_and_the_wizard_still_choose_their_topics_another_way():
    assert K.fixed_subjects({"books_only": True, "goal": "bees"}) is None and K.wanted({"books_only": True})
    assert K.fixed_subjects({"goal": "an emergency prep bot"}) is None and K.wanted({"goal": "an emergency prep bot"})


def test_the_card_line_when_nothing_is_read_is_true_for_every_ask():
    assert K.KNOWLEDGE_OFF_LINE == "This build adds no reading. To add some, say where it goes, like: find articles about first aid for my knowledge library. Or use Find books on the Knowledge page."
