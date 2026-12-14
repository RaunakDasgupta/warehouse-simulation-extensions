"""Kit smoke: host one extension page (looked up in warehouse_ui.hub) in a plain window, wait for its data, and save a screenshot. Used to
check the real WMS extension against the real API without opening the whole Simulator scene. Environment: SHOT_PAGE (hub name, e.g. WMS),
GALLERY_SHOT (PNG path), SHOT_FRAMES (frames to wait, default 240), SHOT_HEARTBEAT (touched every frame so shoot.py knows we are alive)."""
import asyncio
import os
from pathlib import Path

import omni.kit.app
import omni.kit.renderer_capture
import omni.ui as ui

from warehouse_ui import hub, widgets as w


async def step(app):
    await app.next_update_async()
    path = os.environ.get("SHOT_HEARTBEAT")
    if path:
        Path(path).touch()


async def main():
    app = omni.kit.app.get_app()
    await step(app)
    name = os.environ.get("SHOT_PAGE", "WMS")
    owner = hub.get(name)
    if owner is None:
        print("DBG no page registered as", name, hub.names(), flush=True)
    window = ui.Window("Warehouse Simulator", width=1290, height=900, visible=True)
    window.position_x, window.position_y = 0, 0
    w.apply_style(window)
    with window.frame:
        with ui.ZStack():
            ui.Rectangle(name="window")
            with w.inset(14, 8, 14, spacing=6):
                if owner is not None:
                    owner.build_page()
                    if hasattr(owner, "set_visible"):
                        owner.set_visible(True)
    for _ in range(int(os.environ.get("SHOT_FRAMES", "240"))):
        await step(app)
    omni.kit.renderer_capture.acquire_renderer_capture_interface().capture_next_frame_swapchain(os.environ["GALLERY_SHOT"])
    for _ in range(30):
        await step(app)
    app.post_quit()


asyncio.ensure_future(main())
