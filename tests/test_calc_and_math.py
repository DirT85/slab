from packages.datasets import chat_docs_qa, chat_math
from packages.knowledge.calc import calc
from packages.knowledge.retrieve import direct_answer


def test_calculator_answers_plain_math_exactly():
    assert calc("What is 2x6") == "2 × 6 = 12"
    assert calc("whats 100 divided by 7") == "100 ÷ 7 = 14.285714"
    assert calc("what is 15% of 80?") == "15% of 80 = 12"
    assert calc("calculate 1,250 + 3,400") == "1250 + 3400 = 4,650"
    assert "divide by zero" in calc("what is 10/0")
    assert direct_answer("What is 2 x 6?") == "2 × 6 = 12"


def test_calculator_ignores_non_math_and_unsafe_input():
    for q in ("What is Solana?", "is 5 times 3 bigger", "__import__('os')", "what is 9**999999", "2" * 100 + "+1"):
        assert calc(q) is None


def test_math_practice_answers_are_computed():
    splits = chat_math.build()
    assert len(splits["train"]) > 3000
    assert "User: What is 7 x 8?\nSLAB: 7 × 8 = 56.\n" in splits["train"] + splits["val"] or \
        any("7 × 8 = 56." in t for t in splits["train"] + splits["val"])


def test_docs_qa_keeps_only_grounded_numbers():
    passage = "A node needs at least 2 GBit/s and ideally 10 GBit/s of bandwidth."
    assert chat_docs_qa.keep("How much bandwidth does a node need?", "At least 2 GBit/s, ideally 10.", passage)
    assert not chat_docs_qa.keep("How much bandwidth does a node need?", "At least 5 GBit/s.", passage)


def test_repeats_are_trimmed_and_weather_is_not_guessed():
    from packages.inference.tidy import trim_repeats
    s = "Never type your seed phrase into a website. You should never type your seed phrase into a website."
    assert trim_repeats(s) == "Never type your seed phrase into a website."
    assert trim_repeats("Paris is the capital of France") == "Paris is the capital of France"
    assert "can't see live weather" in direct_answer("what's the weather in paris")
