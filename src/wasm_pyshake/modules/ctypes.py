"""Stands for the standard package of this name. There are no libraries to load, but
programs import it to look at types, or go on when loading fails."""


def _refuse(*args, **kwargs):
    raise OSError("A build cannot load libraries with ctypes")


class ArgumentError(Exception):
    pass


class _CData:
    _size = 0


    @classmethod
    def from_param(cls, value):
        return value

    from_buffer = from_buffer_copy = from_address = in_dll = classmethod(_refuse)


class _SimpleCData(_CData):
    def __init__(self, value=None):
        if value is None and type(self) not in (c_void_p, c_char_p, c_wchar_p, py_object):
            value = 0
        self.value = value


def _simple(name, size):
    return type(_SimpleCData)(name, (_SimpleCData,), {"_size": size, "__module__": "ctypes"})


# Sizes on 32-bit machines, like the one that this runs on.
c_bool, c_char, c_byte, c_ubyte = (_simple(name, 1) for name in ("c_bool", "c_char", "c_byte", "c_ubyte"))
c_short, c_ushort = (_simple(name, 2) for name in ("c_short", "c_ushort"))
c_int, c_uint, c_long, c_ulong, c_float, c_wchar = (
    _simple(name, 4) for name in ("c_int", "c_uint", "c_long", "c_ulong", "c_float", "c_wchar")
)
c_longlong, c_ulonglong, c_double = (_simple(name, 8) for name in ("c_longlong", "c_ulonglong", "c_double"))
c_longdouble = _simple("c_longdouble", 16)
c_void_p, c_char_p, c_wchar_p, py_object = (
    _simple(name, 4) for name in ("c_void_p", "c_char_p", "c_wchar_p", "py_object")
)
c_int8, c_int16, c_int32, c_int64 = c_byte, c_short, c_int, c_longlong
c_uint8, c_uint16, c_uint32, c_uint64 = c_ubyte, c_ushort, c_uint, c_ulonglong
c_size_t, c_ssize_t, c_time_t = c_uint, c_int, c_longlong


class Array(_CData):
    __init__ = _refuse


class Structure(_CData):
    __init__ = _refuse


class Union(_CData):
    __init__ = _refuse


BigEndianStructure = LittleEndianStructure = Structure


class _Pointer(_CData):
    __init__ = _refuse


class _CFuncPtr(_CData):
    __init__ = __call__ = _refuse


def POINTER(kind):
    return type("LP_" + getattr(kind, "__name__", "None"), (_Pointer,), {"_type_": kind})


def CFUNCTYPE(result, *arguments, **options):
    return type("CFunctionType", (_CFuncPtr,), {"_restype_": result, "_argtypes_": arguments})


PYFUNCTYPE = CFUNCTYPE


def sizeof(kind):
    size = getattr(kind, "_size", 0)
    return size if size else _refuse()


def cast(value, kind):
    """A pointer of this kind, which nothing can use."""
    result = object.__new__(kind)
    result.value = getattr(value, "value", value)
    return result


addressof = byref = pointer = string_at = wstring_at = memmove = memset = resize = _refuse
create_string_buffer = create_unicode_buffer = alignment = _refuse


def get_errno():
    return 0


def set_errno(value):
    return 0


class CDLL:
    """Without a name this is the program itself, which gives none of its functions."""

    def __init__(self, name, *args, **kwargs):
        if name is not None:
            _refuse()
        self._name = name

    def __getattr__(self, name):
        raise AttributeError(f"function {name} is not available")


PyDLL = CDLL


class LibraryLoader:
    def __init__(self, kind):
        self._dlltype = kind

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        _refuse()

    LoadLibrary = _refuse


cdll, pydll = LibraryLoader(CDLL), LibraryLoader(PyDLL)
pythonapi = None
RTLD_LOCAL, RTLD_GLOBAL = 0, 256
