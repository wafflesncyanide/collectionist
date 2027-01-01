"""Where the packaged app begins."""
import sys

from desktop import linux

if __name__ == "__main__":
    if sys.platform == "linux":
        linux.get_ready()
    elif sys.platform == "darwin":   # a Mac keeps its list in one of the same places
        linux.find_certificates()
    from desktop.window import main   # only now, because Qt reads some of what get_ready() sets as it loads
    sys.exit(main())
