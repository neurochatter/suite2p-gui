"""Deiconify + raise + focus a window on a given DISPLAY.

Uses the EWMH _NET_ACTIVE_WINDOW client message, which is what a pager or
taskbar sends. Openbox deiconifies, raises and focuses in response. Written
with ctypes against libX11 so it needs no wmctrl/xdotool/python-xlib.
"""
import ctypes, ctypes.util, sys

SubstructureNotifyMask   = 1 << 19
SubstructureRedirectMask = 1 << 20
ClientMessage = 33


class XClientMessageEvent(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_int),
        ("serial", ctypes.c_ulong),
        ("send_event", ctypes.c_int),
        ("display", ctypes.c_void_p),
        ("window", ctypes.c_ulong),
        ("message_type", ctypes.c_ulong),
        ("format", ctypes.c_int),
        ("data", ctypes.c_long * 5),
    ]


class XEvent(ctypes.Union):
    _fields_ = [("xclient", XClientMessageEvent), ("pad", ctypes.c_long * 24)]


def main(display, wid):
    X = ctypes.CDLL(ctypes.util.find_library("X11"))
    X.XOpenDisplay.restype = ctypes.c_void_p
    X.XInternAtom.restype = ctypes.c_ulong
    X.XDefaultRootWindow.restype = ctypes.c_ulong

    dpy = X.XOpenDisplay(display.encode())
    if not dpy:
        sys.exit("could not open display %s" % display)
    dpy = ctypes.c_void_p(dpy)
    root = X.XDefaultRootWindow(dpy)
    atom = X.XInternAtom(dpy, b"_NET_ACTIVE_WINDOW", False)

    ev = XEvent()
    ev.xclient.type = ClientMessage
    ev.xclient.display = dpy
    ev.xclient.window = wid
    ev.xclient.message_type = atom
    ev.xclient.format = 32
    ev.xclient.data[0] = 2      # source indication: pager
    ev.xclient.data[1] = 0      # CurrentTime
    ev.xclient.data[2] = 0      # no currently-active window

    X.XSendEvent(dpy, ctypes.c_ulong(root), False,
                 ctypes.c_long(SubstructureNotifyMask | SubstructureRedirectMask),
                 ctypes.byref(ev))
    X.XFlush(dpy)
    print("sent _NET_ACTIVE_WINDOW to 0x%x on %s" % (wid, display))


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2], 16))
