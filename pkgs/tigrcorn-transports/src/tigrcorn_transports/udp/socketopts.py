from __future__ import annotations

import socket


def configure_udp_socket(sock) -> None:
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    except OSError:
        pass


def configure_shared_listener(sock) -> None:
    """Keep a Windows UDP listener readable when a previous peer disappears."""
    import sys

    if sys.platform != "win32" or not hasattr(sock, "fileno"):
        return
    import ctypes
    from ctypes import wintypes

    # Winsock SIO_UDP_CONNRESET. Proactor can otherwise stop posting receives
    # on the shared socket after a single ICMP port-unreachable notification.
    ws2 = ctypes.WinDLL("Ws2_32.dll")
    ioctl = ws2.WSAIoctl
    ioctl.argtypes = (
        ctypes.c_size_t, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p, ctypes.c_void_p,
    )
    enabled = wintypes.BOOL(False)
    returned = wintypes.DWORD()
    if ioctl(sock.fileno(), 0x9800000C, ctypes.byref(enabled), ctypes.sizeof(enabled),
             None, 0, ctypes.byref(returned), None, None) != 0:
        raise ctypes.WinError(ws2.WSAGetLastError())
