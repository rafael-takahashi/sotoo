"""sotoo daemon: GTK main loop on the main thread, asyncio (IPC + detectors) on a worker thread."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
import threading

from . import config as config_mod
from . import paths
from .broker import Broker
from .server import AlreadyRunning, Server
from .state import GateState
from .store import default_store

log = logging.getLogger("sotoo")

LAYER_SHELL_LIB = "/usr/lib/libgtk4-layer-shell.so"

# Another daemon already owns the socket. systemd must not restart-loop on this
# (RestartPreventExitStatus in systemd/sotoo.service).
EXIT_ALREADY_RUNNING = 3


def _ensure_layer_shell_preload() -> None:
    """gtk4-layer-shell must be loaded before libwayland; with Python that means LD_PRELOAD."""
    if os.environ.get("SOTOO_NO_LAYER_SHELL") or not os.path.exists(LAYER_SHELL_LIB):
        return
    if LAYER_SHELL_LIB in os.environ.get("LD_PRELOAD", ""):
        return
    env = dict(os.environ)
    env["LD_PRELOAD"] = ":".join(filter(None, [LAYER_SHELL_LIB, env.get("LD_PRELOAD")]))
    os.execve(sys.executable, [sys.executable, *sys.argv], env)


class Worker(threading.Thread):
    """Runs the asyncio side. Exits the whole process if it dies, so systemd restarts us."""

    def __init__(self, app, broker: Broker, server: Server, detectors: list, reminders=None):
        super().__init__(name="sotoo-ipc", daemon=True)
        self.app = app
        self.broker = broker
        self.server = server
        self.detectors = detectors
        self.reminders = reminders
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.error: BaseException | None = None

    def run(self) -> None:
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._main())
        except BaseException as exc:  # noqa: BLE001
            self.error = exc
            log.exception("IPC worker stopped")
        finally:
            self.ready.set()
            from gi.repository import GLib

            GLib.idle_add(self.app.quit)

    async def _main(self) -> None:
        await self.server.start()
        if self.reminders is not None:
            import time

            rows = self.broker.store.budgets_since(time.time() - 24 * 3600)
            restored = self.reminders.restore(rows)
            if restored:
                log.info("re-armed %d budget reminder(s)", restored)
        tasks = [asyncio.ensure_future(d.run()) for d in self.detectors]
        self.ready.set()
        self._stop = asyncio.Event()
        try:
            await self._stop.wait()
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if self.reminders is not None:
                self.reminders.cancel_all()
            await self.server.stop()

    def stop(self) -> None:
        if self.loop.is_running() and hasattr(self, "_stop"):
            self.loop.call_soon_threadsafe(self._stop.set)


def main(argv: list[str] | None = None) -> int:
    _ensure_layer_shell_preload()
    logging.basicConfig(
        level=logging.DEBUG if os.environ.get("SOTOO_DEBUG") else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )

    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gio, GLib, Gtk

    from .prompt_gtk import GtkPrompter, layer_shell_usable

    cfg = config_mod.load()
    state = GateState()
    store = default_store()

    app = Gtk.Application(application_id="dev.sotoo.Daemon", flags=Gio.ApplicationFlags.NON_UNIQUE)
    holder: dict = {}

    def on_activate(app_):
        if "worker" in holder:
            return
        app_.hold()  # keep running with no windows
        from .budget import BudgetReminders

        prompter = GtkPrompter(app_)
        reminders = BudgetReminders(state)
        broker = Broker(state, store, prompter, cfg, reminders)
        server = Server(broker, paths.socket_path())
        detectors = []
        if cfg.screenshare_detection:
            try:
                from .screenshare import build_detectors

                detectors = build_detectors(state, cfg)
            except ImportError:
                log.warning("screen-share detection not available")
        worker = Worker(app_, broker, server, detectors, reminders)
        holder["worker"] = worker
        worker.start()
        worker.ready.wait(5)
        if worker.error:
            holder["exit"] = EXIT_ALREADY_RUNNING if isinstance(worker.error, AlreadyRunning) else 1
            app_.quit()
            return
        log.info("ready (layer-shell: %s)", "yes" if layer_shell_usable() else "no")

    app.connect("activate", on_activate)
    for sig in (signal.SIGTERM, signal.SIGINT):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, lambda *_: (app.quit(), GLib.SOURCE_REMOVE)[1])

    try:
        app.run([])
    finally:
        worker = holder.get("worker")
        if worker:
            worker.stop()
            worker.join(timeout=3)
        store.close()
    return holder.get("exit", 0)


if __name__ == "__main__":
    sys.exit(main())
