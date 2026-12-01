"""有知有行网页版（yx.youzhiyouxing.cn）客户端（读 + 受限写）。

数据通道（2026-11-29 实测定案）：Phoenix LiveView 服务端渲染，
带 session Cookie 直接 GET 页面 HTML 即可读到账本数据，无需 JS / websocket。
写入（新增盘点记录）走 LiveView Channels 协议，见 live.py；删除被硬禁。

Cookie 来源（按优先级）：
1. 环境变量 YZYX_COOKIE（整串 Cookie header 值，仅临时调试用）
2. 环境变量 YZYX_COOKIE_FILE 指向的文件
3. 默认文件 ~/.config/yzyx/cookie.txt

Cookie 文件格式：一行，`_weasley_key=<值>; _weasley_web_user_remember_me=<值>`
（也兼容 Netscape cookie jar 格式的制表符分隔行。）
"""
from __future__ import annotations

import fcntl
import os
import ssl
import sys
import threading
import time
from pathlib import Path

import httpx

BASE = "https://yx.youzhiyouxing.cn"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36")
DEFAULT_COOKIE_FILE = Path.home() / ".config" / "yzyx" / "cookie.txt"


class AuthError(RuntimeError):
    """Cookie 缺失或已失效（被重定向到首页/出现未登录提示）。"""


# --- 跨进程串行锁 -----------------------------------------------------------
# 同一枚 Cookie 令牌同一时刻只允许一个进程使用：多个进程并发拿同一令牌
# 请求、各自吸收轮换值再回写文件，会互相覆盖出已作废的令牌（实测教训）。
# 锁文件放在 Cookie 文件旁边；同进程内多 Client 用引用计数共享同一把锁，
# 避免自锁。等锁超时（默认 120 秒）则放弃加锁继续（并在 stderr 提示），
# 不让一个卡死的进程把所有定时任务堵死；进程崩溃时 flock 由 OS 自动释放。
_LOCK_GUARD = threading.Lock()
_LOCKS_HELD: dict[str, dict] = {}


def _acquire_token_lock(cookie_path: Path) -> Path | None:
    lock_path = cookie_path.with_name(cookie_path.name + ".lock")
    key = str(lock_path)
    with _LOCK_GUARD:
        held = _LOCKS_HELD.get(key)
        if held is not None:
            held["count"] += 1
            return lock_path
        try:
            f = open(lock_path, "a+")  # noqa: SIM115 — 句柄随锁生命周期持有
        except OSError:
            return None
        deadline = time.monotonic() + 120.0
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    print(f"警告：等 Cookie 串行锁超时，本次不加锁继续（{lock_path}）",
                          file=sys.stderr)
                    f.close()
                    return None
                time.sleep(0.25)
        _LOCKS_HELD[key] = {"count": 1, "file": f}
        return lock_path


def _release_token_lock(lock_path: Path | None) -> None:
    if lock_path is None:
        return
    key = str(lock_path)
    with _LOCK_GUARD:
        held = _LOCKS_HELD.get(key)
        if held is None:
            return
        held["count"] -= 1
        if held["count"] <= 0:
            del _LOCKS_HELD[key]
            try:
                fcntl.flock(held["file"], fcntl.LOCK_UN)
            except OSError:
                pass
            held["file"].close()


def load_cookie() -> tuple[str, Path | None]:
    """返回 (cookie 字符串, 来源文件路径或 None)。"""
    env = os.environ.get("YZYX_COOKIE", "").strip()
    if env:
        return env, None
    path = Path(os.environ.get("YZYX_COOKIE_FILE", "") or DEFAULT_COOKIE_FILE)
    if not path.exists():
        raise AuthError(
            f"找不到 Cookie 文件：{path}\n"
            "请先在浏览器登录 yx.youzhiyouxing.cn，再把 _weasley_key 与 "
            "_weasley_web_user_remember_me 两个 Cookie 存入该文件（一行，name=value; name=value 格式）。")
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        raise AuthError(f"Cookie 文件是空的：{path}")
    # Netscape 格式兜底：取制表符分隔的 name/value 列拼回 header
    if "\t" in raw:
        pairs = []
        for line in raw.splitlines():
            parts = line.split("\t")
            if len(parts) >= 7 and parts[5] and parts[6]:
                pairs.append(f"{parts[5]}={parts[6]}")
        if pairs:
            return "; ".join(pairs), path
    return raw.splitlines()[0].strip(), path


def parse_cookie_header(header: str) -> dict[str, str]:
    jar = {}
    for pair in header.split(";"):
        pair = pair.strip()
        if "=" in pair:
            k, v = pair.split("=", 1)
            jar[k.strip()] = v.strip()
    return jar


def env_proxy() -> str | None:
    return (os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
            or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy") or None)


class Client:
    def __init__(self, cookie: str | None = None):
        if cookie is not None:
            self.cookie, self.cookie_path = cookie, None
        else:
            self.cookie, self.cookie_path = load_cookie()
        self._auth_failed = False
        self._lock_path = (_acquire_token_lock(self.cookie_path)
                           if self.cookie_path is not None else None)
        self.jar = parse_cookie_header(self.cookie)
        # 代理：显式读取环境代理并传参。不能用 trust_env 自动解析——某些环境
        # 的 no_proxy 含 [IPv6] 条目会让 httpx 解析崩溃；也不能无条件直连——
        # 受管网络（如本 VM）直连会被拦截。Mac 上无代理变量时即直连。
        proxy = env_proxy()
        self.http = httpx.Client(
            base_url=BASE,
            headers={"User-Agent": UA, "Cookie": self.cookie},
            follow_redirects=False,
            timeout=httpx.Timeout(30.0),
            trust_env=False,
            proxy=proxy,
            # 用系统 CA 存储而不是 certifi：受管网络的出口代理会换证书，
            # 系统存储里有它的 CA，curl 能通也是这个原因
            verify=ssl.create_default_context(),
        )

    def _absorb_cookies(self, resp: httpx.Response) -> None:
        """吸收服务端轮换的 Cookie（_weasley_key 每次响应都会轮换，
        websocket 握手必须用最新值，否则 join 回 stale）。"""
        get_list = getattr(resp.headers, "get_list", None)
        if not get_list:
            return
        changed = False
        for sc in get_list("set-cookie"):
            first = sc.split(";", 1)[0]
            if "=" in first:
                k, v = first.split("=", 1)
                k, v = k.strip(), v.strip()
                if not v:
                    # 服务端用空值清除 Cookie（如未登录响应清掉 remember_me）。
                    # 绝不能吸收：一旦回写文件，本地保存的登录凭证会被销毁。
                    continue
                if self.jar.get(k) != v:
                    self.jar[k] = v
                    changed = True
        if changed:
            self.cookie = "; ".join(f"{k}={v}" for k, v in self.jar.items())
            self.http.headers["Cookie"] = self.cookie

    def get_html(self, path: str) -> str:
        resp = self.http.get(path)
        if resp.status_code in (301, 302, 303, 307, 308):
            # 鉴权失败：绝不吸收这类响应里的 Cookie（重定向响应会带一枚
            # 匿名 _weasley_key，吸收回写会污染本地凭证文件），也不回写。
            self._auth_failed = True
            raise AuthError(
                f"GET {path} 被重定向到 {resp.headers.get('location', '?')}，"
                "Cookie 多半已失效，请重新登录后刷新 Cookie 文件。")
        self._absorb_cookies(resp)
        resp.raise_for_status()
        html = resp.text
        if "你还没登录" in html:
            self._auth_failed = True
            raise AuthError("页面提示未登录，Cookie 已失效，请重新登录后刷新 Cookie 文件。")
        return html

    def close(self):
        # Cookie 来自文件且期间被服务端轮换过：回写最新值，保证下次运行
        # （尤其是 websocket join）不拿着旧 _weasley_key 撞 stale。
        # 但本次运行出现过鉴权失败时不回写：失败响应里的值不可信。
        if self.cookie_path is not None and not self._auth_failed:
            try:
                current = self.cookie_path.read_text(encoding="utf-8").strip()
                if current != self.cookie:
                    self.cookie_path.write_text(self.cookie + "\n", encoding="utf-8")
            except OSError:
                pass
        try:
            self.http.close()
        finally:
            _release_token_lock(getattr(self, "_lock_path", None))
            self._lock_path = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
