from packages.datasets.chat_format import answer_spans
from packages.datasets.chat_slab import build
from packages.datasets.chat_sft import OTHER_IDENTITY
from packages.knowledge.qa import QA
from packages.knowledge.retrieve import _fact_passages, grounded_prompt, lookup


def test_every_qa_section_exists_and_answers_are_sane():
    titles = {p.title for p in _fact_passages()}
    assert set(QA) == titles
    for groups in QA.values():
        for questions, answer in groups:
            assert questions and 10 < len(answer) < 400
            assert not OTHER_IDENTITY.search(answer)


def test_lookup_routes_simple_questions_to_the_right_section():
    cases = {"What is Solana?": "What Solana is", "Hi, who are you?": "Who SLAB is",
             "How do I stay safe from rug pulls?": "Staying safe from rug pulls",
             "Where were you born?": "SLAB's birth on Solana", "What is a wallet?": "What a wallet is",
             "Can you explain transaction fees?": "Transaction fees"}
    for q, title in cases.items():
        assert lookup(q).title == title, q
    assert lookup("what's the weather in Paris") is None


def test_grounded_prompt_matches_training_layout():
    p = lookup("What is a token?")
    prompt = grounded_prompt("What is a token?", p)
    assert prompt.startswith("User: What is a token?\n\nContext: ") and prompt.endswith("\nSLAB:")
    assert grounded_prompt("hi", None) == "User: hi\nSLAB:"


def test_slab_chats_are_valid_sft_examples_with_heldout_phrasings():
    splits = build()
    assert len(splits["train"]) > 80 and len(splits["val"]) > 10
    assert not set(splits["train"]) & set(splits["val"])
    for text in splits["train"] + splits["val"]:
        assert answer_spans(text)


def test_identity_filter_drops_other_assistants():
    assert OTHER_IDENTITY.search("SLAB: I am Open Assistant, made by LAION")
    assert not OTHER_IDENTITY.search("SLAB: I'm SLAB, a small model on Solana")


def test_requests_with_you_are_not_about_slab():
    assert lookup("Can you explain transaction fees?").title == "Transaction fees"
    assert lookup("Are you on-chain?").source == "SLAB facts"
    assert lookup("Is it safe to click a link someone DMed me?").title == "Common scams"


def test_live_data_questions_get_the_honest_answer():
    for q in ["Can you tell me what solana volume looks like today", "What's the SOL price?"]:
        assert lookup(q).title == "Live prices, volume and news"


def test_live_questions_get_a_fixed_reply_not_the_model():
    from packages.knowledge.retrieve import direct_answer
    assert "can't see live" in direct_answer("what does solana volume look like today")
    assert direct_answer("What is a wallet?") is None
