"""A pretend gamescope: the real Wayland server library with gamescope's own protocol file, showing a
"game" at a given frame rate.   python3 gamescope_server.py <socket dir> <appid> <fps> [connector] [model]"""
import os
import sys
import tempfile
import time
from pathlib import Path

run, appid, fps = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
connector, model = (sys.argv[4:6] + ["eDP-1", "Go Display"][len(sys.argv) - 4:])[:2]
out = Path(tempfile.mkdtemp())
from pywayland.scanner import Protocol  # noqa: E402

(out / "protocol").mkdir()
Protocol.parse_file(str(Path(__file__).parent / "data/gamescope-control.xml")).output(str(out / "protocol"), {"gamescope_control": "gamescope_control"})
(out / "protocol/__init__.py").touch()
sys.path.insert(0, str(out))
from protocol.gamescope_control import GamescopeControl  # noqa: E402
from pywayland import ffi, lib  # noqa: E402
from pywayland.protocol_core import message  # noqa: E402
from pywayland.server import Display  # noqa: E402


class PatchedFfi:  # pywayland can't send lists: it never points at them
    def __getattr__(self, name):
        return getattr(ffi, name)

    def new(self, kind, *args):
        made = ffi.new("char []" if kind == "void []" else kind, *args)
        if kind == "struct wl_array *":
            self.array = made
        elif kind == "void []":
            self.array.data = made
        return made


message.ffi = PatchedFfi()
to_c = message.Message.arguments_to_c


def with_list(self, *args):
    out = to_c(self, *args)
    if args and isinstance(args[-1], bytes):
        out[len(args) - 1].a = message.ffi.array
    return out


message.Message.arguments_to_c = with_list

os.environ["XDG_RUNTIME_DIR"] = run
display = Display()
display.add_socket("gamescope-0")
asked, kept = [], []


def bound(res):
    kept.append(res)
    # pywayland hands its handle over in the wrong place, so requests would never arrive.
    lib.wl_resource_set_dispatcher(res._ptr, lib.dispatcher_func, res._handle, res._handle, lib.resource_destroy_func)
    res.dispatcher["request_app_performance_stats"] = lambda r, app: asked.append((r, app))
    res.feature_support(0, 0, 0)
    res.active_display_info(connector, "LEN", model, 1, bytes([60, 0, 0, 0, 144, 0, 0, 0]))


g = GamescopeControl.global_class(display)
g.bind_func = bound
loop = display.get_event_loop()
print("ready", flush=True)
step = 1 / fps
due = time.monotonic() + step
while True:
    loop.dispatch(max(0, int((due - time.monotonic()) * 1000)))
    if time.monotonic() >= due:
        due += step
        now, asked[:] = [a for a in asked if a[1] == appid], [a for a in asked if a[1] != appid]
        for r, app in now:
            ns = int(step * 1e9)
            r.app_performance_stats(app, ns & 0xFFFFFFFF, ns >> 32)
    display.flush_clients()
