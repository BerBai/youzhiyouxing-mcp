"""有知有行网页版工具（CLI + MCP 共用同一套客户端与解析器）。"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("yzyx")
except PackageNotFoundError:  # 源码直跑、未安装时
    __version__ = "1.10.0"
