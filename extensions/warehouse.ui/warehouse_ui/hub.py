"""Where the Simulator finds the other extensions' pages. WMS, FMS and Vehicles register themselves at startup and draw no window of
their own; the Simulator window asks for a page by name and builds it into one of its tabs. Plain Python, importable without Kit."""

_pages = {}
PROVIDERS = ("WMS", "FMS", "Vehicles", "Stations")  # what a run needs (architecture slide 17); the Simulator hosts them


def register(name, owner):
    """`owner` must offer `build_page()`, which draws into the current omni.ui container and returns nothing."""
    _pages[name] = owner


def unregister(name, owner=None):
    if owner is None or _pages.get(name) is owner:
        _pages.pop(name, None)


def get(name):
    return _pages.get(name)


def missing():
    """The providers that are not running: no run starts without them (the readiness barrier, slide 52)."""
    return tuple(name for name in PROVIDERS if name not in _pages)


def names():
    return tuple(_pages)
