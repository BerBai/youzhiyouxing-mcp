"""Cookie 吸收逻辑：轮换要吸收、空值清除绝不能吸收（0.1.1 的回归测试）。"""
from yzyx.client import Client, load_cookie, parse_cookie_header


class FakeHeaders:
    def __init__(self, cookies):
        self._cookies = cookies

    def get_list(self, name):
        assert name == "set-cookie"
        return self._cookies


class FakeResp:
    def __init__(self, cookies):
        self.headers = FakeHeaders(cookies)


def make_client():
    return Client(cookie="_weasley_key=old; _weasley_web_user_remember_me=tok123")


def test_absorb_rotation():
    c = make_client()
    c._absorb_cookies(FakeResp(["_weasley_key=newkey; path=/; HttpOnly"]))
    assert c.jar["_weasley_key"] == "newkey"
    c.close()


def test_absorb_ignores_empty_clear():
    c = make_client()
    c._absorb_cookies(FakeResp(["_weasley_web_user_remember_me=; path=/; Max-Age=0"]))
    assert c.jar["_weasley_web_user_remember_me"] == "tok123"
    c.close()


def test_parse_cookie_header():
    jar = parse_cookie_header("a=1; b=x=y; c=")
    assert jar == {"a": "1", "b": "x=y", "c": ""}


def test_load_cookie_netscape_format(tmp_path, monkeypatch):
    f = tmp_path / "cookie.txt"
    f.write_text(
        "yx.youzhiyouxing.cn\tTRUE\t/\tTRUE\t0\t_weasley_key\tk1\n"
        "yx.youzhiyouxing.cn\tTRUE\t/\tTRUE\t0\t_weasley_web_user_remember_me\tt2\n",
        encoding="utf-8")
    monkeypatch.setenv("YZYX_COOKIE_FILE", str(f))
    monkeypatch.delenv("YZYX_COOKIE", raising=False)
    cookie, path = load_cookie()
    assert "_weasley_key=k1" in cookie and "_weasley_web_user_remember_me=t2" in cookie
    assert path == f
