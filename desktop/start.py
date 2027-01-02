"""Where the packaged app begins."""
import sys

from desktop import linux, mac

if __name__ == "__main__":
    if sys.platform == "linux":
        linux.get_ready()
    elif sys.platform == "darwin":
        linux.find_certificates()   # a Mac keeps its list in one of the same places
        mac.tidy()
    from desktop.window import main   # only now, because Qt reads some of what get_ready() sets as it loads
    result = main()
    if sys.platform == "darwin":
        mac.tidy()
    sys.exit(result)
