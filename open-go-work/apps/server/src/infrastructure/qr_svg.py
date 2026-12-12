"""二维码渲染:链接 -> SVG data URI(跨 IM 域共用)。

服务端渲染,前端不必再引二维码库;选 SVG 是因为 PNG 需要 Pillow,而 SVG 后端零额外依赖且缩放不糊。
"""

from __future__ import annotations

import base64
import io

import qrcode
from qrcode.image.svg import SvgPathImage

QR_BOX_SIZE = 10
QR_BORDER = 2


def qr_data_uri(url: str) -> str:
    img = qrcode.make(url, image_factory=SvgPathImage, box_size=QR_BOX_SIZE, border=QR_BORDER)
    buf = io.BytesIO()
    img.save(buf)
    return "data:image/svg+xml;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
