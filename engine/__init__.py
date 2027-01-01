"""核查引擎包：只封装规则/编排逻辑，不碰页面、不直接发网络请求、不写数据库。"""

from .pipeline import verify

__all__ = ["verify"]
