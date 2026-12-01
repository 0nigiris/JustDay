from justday.offline import volume_step


def test_model_words_about_volume_do_not_break_the_turn():
    assert [volume_step(q) for q in ("50", "50%", "на 30%", "250")] == ["50%", "50%", "30%", "100%"]
    assert [volume_step(q) for q in ("+", "", "громче", "up")] == ["10%+"] * 4
    assert [volume_step(q) for q in ("-", "-10", "тише", "make it quieter")] == ["10%-"] * 4
