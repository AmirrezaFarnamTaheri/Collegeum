from predoc_pipeline.boards.config import load_preferences
from predoc_pipeline.routing import Channel, Router


def test_predoc_abroad_is_telegram_only_even_for_institutional_employers():
    router = Router(load_preferences("config/preferences.toml"))
    def route(**kw):
        return router.channel(title="Predoctoral Research Assistant", **kw)

    assert route(institution="Compass Lexecon", country="Spain") is Channel.TELEGRAM
    assert route(institution="OECD", country="France") is Channel.TELEGRAM
    assert route(institution="Compass Lexecon", country="United States") is Channel.WEB
    assert route(institution="Cornerstone Research") is Channel.WEB  # location unknown
