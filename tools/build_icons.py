"""Embeds Lucide icons (https://lucide.dev, ISC licence) in index.html as an SVG sprite.

The UI must work offline at gigs, so icons are inlined instead of loaded from a CDN.
To add an icon: put its Lucide name in ICONS and run
    npm i --prefix /tmp/lucide lucide-static && python tools/build_icons.py /tmp/lucide/node_modules/lucide-static/icons
Use it in the page with ic("name").
"""
import re
import sys
from pathlib import Path

ICONS = ["sliders-vertical", "scan", "rows-2", "search", "refresh-cw", "move", "circle-dot", "speaker", "layers", "contrast", "x", "chevron-up",
         "chevron-down", "star", "download", "minus", "plus", "folder-open", "save", "volume-2",
         "square", "mic", "check", "plug", "headphones", "volume-x", "circle-off", "orbit",
         "rotate-cw", "wind", "move-horizontal", "crosshair", "spline", "locate-fixed", "equal",
         "settings-2", "sliders-horizontal", "panel-right", "maximize-2", "minimize-2", "chevron-right", "arrow-down", "arrow-up",
         "arrow-left", "arrow-right", "infinity", "expand", "monitor-smartphone", "triangle-alert"]

src = Path(sys.argv[1])
html_path = Path(__file__).resolve().parent.parent / "entropymix" / "static" / "index.html"
syms = []
for name in ICONS:
    body = (src / f"{name}.svg").read_text()
    inner = re.search(r"<svg[^>]*>(.*)</svg>", body, re.S).group(1)
    inner = re.sub(r"\s+", " ", inner).strip()
    syms.append(f'<symbol id="i-{name}" viewBox="0 0 24 24">{inner}</symbol>')
sprite = ('<!--icons:start Lucide icons, ISC licence, (c) Lucide Contributors. Built by tools/build_icons.py-->\n'
          '<svg width="0" height="0" style="position:absolute" aria-hidden="true">' + "".join(syms) + "</svg>\n<!--icons:end-->")
html = html_path.read_text()
if "<!--icons:start" in html:
    html = re.sub(r"<!--icons:start.*?<!--icons:end-->", lambda m: sprite, html, flags=re.S)
else:
    html = re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + "\n" + sprite, html, count=1)
html_path.write_text(html)
print(f"{len(ICONS)} icons embedded")
