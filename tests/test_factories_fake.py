from snakeorm.factories import fake, forgetFakers


def test_forget_fakers_gives_a_new_generator_with_fresh_unique_memory():
    generator = fake()
    seen = {generator.unique().firstName() for _ in range(5)}
    assert len(seen) == 5
    forgetFakers()
    assert fake() is not generator
