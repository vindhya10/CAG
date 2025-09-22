from server.agent.state_machine import parse_rating

def test_parse_rating_digits():
    assert parse_rating("4", None) == 4
    assert parse_rating("5/5", None) == 5
    assert parse_rating("4 out of 5", None) == 4

def test_parse_rating_words():
    assert parse_rating("five", None) == 5
    assert parse_rating("I'd say three", None) == 3

def test_parse_rating_value_param():
    assert parse_rating(None, 2) == 2
    assert parse_rating(None, 6) is None
