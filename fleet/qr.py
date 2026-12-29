"""QR code of a bike: the address of its scan page, so any phone camera can open it."""
import segno
from django.conf import settings
from django.urls import reverse
from django.utils.safestring import mark_safe


def scan_url(request, bike) -> str:
    path = reverse("rentals:scan_bike", args=[bike.pk])
    if settings.PUBLIC_URL:
        return settings.PUBLIC_URL.rstrip("/") + path
    return request.build_absolute_uri(path)


def qr_svg(url: str) -> str:
    """Inline SVG, always black on white so it can be scanned in dark mode too."""
    return mark_safe(segno.make(url, error="m", micro=False).svg_inline(
        scale=4, border=4, dark="#000", light="#fff", omitsize=True))
