"""Stands for the C module of this name. There is no network, but many programs import
``socket`` and never open a connection, or can go on when that fails."""

import errno

error = OSError
timeout = TimeoutError
has_ipv6 = False
AF_UNSPEC, AF_UNIX, AF_INET, AF_INET6 = 0, 1, 2, 10
SOCK_STREAM, SOCK_DGRAM = 1, 2
SOL_SOCKET, SO_REUSEADDR, SO_ERROR, SO_KEEPALIVE = 1, 2, 4, 9
SOMAXCONN = 128
IPPROTO_IP, IPPROTO_TCP, IPPROTO_UDP, IPPROTO_IPV6 = 0, 6, 17, 41
TCP_NODELAY, IPV6_V6ONLY = 1, 26
MSG_PEEK = 2
AI_PASSIVE, AI_CANONNAME = 1, 2
EAI_NONAME = -2
SHUT_RD, SHUT_WR, SHUT_RDWR = 0, 1, 2
INADDR_ANY = 0


class gaierror(OSError):
    pass


class herror(OSError):
    pass


def _refuse(*args, **kwargs):
    raise OSError(errno.ENETDOWN, "There is no network in this build")


class socket:
    __slots__ = ()  # The class in ``socket`` adds its own.

    def __init__(self, *args, **kwargs):
        _refuse()


SocketType = socket


def _unknown(*args, **kwargs):
    raise gaierror(EAI_NONAME, "There is no network in this build")


getaddrinfo = gethostbyname = gethostbyname_ex = gethostbyaddr = getnameinfo = _unknown
gethostname = getservbyname = getservbyport = getprotobyname = if_nameindex = _refuse
_default = None


def getdefaulttimeout():
    return _default


def setdefaulttimeout(value):
    global _default
    _default = value


def _swap(value, size):
    return int.from_bytes(value.to_bytes(size, "big"), "little")


def htons(value):
    return _swap(value, 2)


def htonl(value):
    return _swap(value, 4)


ntohs, ntohl = htons, htonl
CAPI = None
