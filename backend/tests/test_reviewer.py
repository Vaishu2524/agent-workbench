from workbench.reviewer import numbers, review


def test_number_parsing():
    assert [v for _, v in numbers("Revenue was £1,234.50, up 12.5% to 3.2M, not 1.2K")] == [1234.5, 12.5, 3.2e6, 1200]


def test_grounded_answer_passes_with_rounding():
    r = review("The UK brought 8,187,806 GBP (about 8.19M), 84.6% of the total.",
               "Which country brings most revenue?", ["country | revenue\nUnited Kingdom | 8187806.36\nshare | 84.58"])
    assert r.passed, r.unsupported


def test_invented_number_is_caught():
    r = review("Revenue was 9,000,000 GBP.", "q", ["revenue\n8187806.36"])
    assert not r.passed and r.unsupported == ["9,000,000"]


def test_small_counts_are_not_claims():
    assert review("The top 5 countries are listed below.", "q", []).passed


def test_numbers_from_the_question_are_allowed():
    assert review("Yes, 2011 was better than 2010.", "Was 2011 better than 2010?", []).passed
