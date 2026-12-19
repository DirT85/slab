import pytest

from packages.knowledge import wiki
from packages.knowledge.retrieve import lookup

needs_db = pytest.mark.skipif(not wiki.DB.exists(), reason="simplewiki index not built")


def test_terms_and_small_talk():
    assert wiki.terms("What caused world war 2?") == ["world", "war", "ii"]
    assert wiki.search("Hi! How are you today?") is None
    assert wiki.search("write me a poem about my cat") is None


@needs_db
def test_general_questions_use_wikipedia_and_solana_questions_do_not():
    assert lookup("Who wrote Romeo and Juliet?").title == "Romeo and Juliet"
    assert lookup("how does the heart work").title == "Heart"
    assert lookup("What is DNA?").kind == "wiki"
    assert lookup("What is a token on Solana?").kind == "facts"
    assert lookup("Who are you?").kind == "facts"
