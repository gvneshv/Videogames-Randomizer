import pytest

from app.randomizer import pick_random_game
from app.steam_client import Game


def test_pick_random_game_returns_one_of_the_games():
    games = [Game(appid=1, name="Portal"), Game(appid=2, name="Half-Life")]
    chosen = pick_random_game(games)
    assert chosen in games


def test_pick_random_game_raises_on_empty_list():
    with pytest.raises(ValueError):
        pick_random_game([])
