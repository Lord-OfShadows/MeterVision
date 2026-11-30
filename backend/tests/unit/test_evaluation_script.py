from scripts.evaluate_pipeline import digit_accuracy, normalise


def test_digit_accuracy_ignores_leading_zeros():
    assert digit_accuracy("12450", "012450") == (6, 6)
    assert digit_accuracy("12460", "012450") == (5, 6)
    assert digit_accuracy(None, "012450") == (0, 6)


def test_normalise_uses_reading_parser():
    assert normalise("012450") == "12450"
    assert normalise("12OO5") is None
