"""Start:  python -m entropymix [config.toml]"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
import tomllib
from pathlib import Path

from .engine import Engine
from .web import WebUI
from .xtouch import XTouch
from .ddj import DDJ
from .mixxx import MixxxTempo


LOGO = {"E": ("█▀▀", "██▄"), "N": ("█▄ █", "█ ▀█"), "T": ("▀█▀", " █ "), "R": ("█▀█", "█▀▄"),
        "O": ("█▀█", "█▄█"), "P": ("█▀█", "█▀▀"), "Y": ("█▄█", " █ "), "M": ("█▀▄▀█", "█ ▀ █"),
        "I": ("█", "█"), "X": ("▀▄▀", "█ █")}


def banner(mixer: str):
    """ENTROPYMIX in block letters at start – white, with one orange dot like the UI's accent."""
    color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    W, ACC, DIM, END = ("\033[1;97m", "\033[38;5;202m", "\033[2m", "\033[0m") if color else ("",) * 4
    print()
    for r in range(2):
        print("  " + W + " ".join(LOGO[c][r] for c in "ENTROPYMIX") + END)
    print(f"  {ACC}●{END} {DIM}spatial mixer · {mixer} · Ctrl+C to stop{END}\n", flush=True)


async def main(cfg_path: Path):
    cfg = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    from .xair import profile
    banner(profile(cfg.get("mixer", cfg.get("xr18", {})).get("model", "xr18"))["name"])   # first thing on screen
    engine = Engine(cfg, scenes_path=cfg_path.parent / "scenes.json")
    import atexit
    atexit.register(engine._maybe_save_live)      # Ctrl+C: keep the last changes too
    await engine.start()
    wc = cfg.get("web", {})
    await WebUI(engine, int(wc.get("port", 8080)), int(wc.get("https_port", 8443)),
                cfg_path.parent / "local", pin=str(wc.get("pin", "")),
                host=str(wc.get("host", "0.0.0.0"))).start()
    xt = cfg.get("xtouch", {})
    if xt.get("enabled", True):
        await XTouch(engine, xt.get("port_match", "X-Touch")).start()
    dj = cfg.get("ddj", {})
    if dj.get("enabled", True):
        await DDJ(engine, dj.get("port_match", "DDJ-SB")).start()
    mx = cfg.get("mixxx", {})
    if mx.get("enabled", True):
        await MixxxTempo(engine, mx.get("port_match", "IAC")).start()
    ip = engine.xair.ip
    if ip == "local":
        logging.info("No mixer: this computer plays the sound itself (Setup → Mixer to change)")
    elif ip == "demo":
        logging.info("Demo mixer: a simulated XR18, nothing plays")
    else:
        logging.info("%s: %s", engine.profile["name"], f"{ip}:{engine.xair.port}" if ip else f"searching the network (port {engine.xair.port})…")
    await asyncio.Event().wait()


def run():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    path = Path(sys.argv[1] if len(sys.argv) > 1 else "config.toml")
    try:
        asyncio.run(main(path))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    run()
