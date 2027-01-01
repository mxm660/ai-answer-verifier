"""模型接入层：只暴露 Gateway（唯一允许发起网络请求的入口）。"""

from .gateway import Gateway, TransportError, TransportResponse, urllib_transport

__all__ = ["Gateway", "TransportError", "TransportResponse", "urllib_transport"]
