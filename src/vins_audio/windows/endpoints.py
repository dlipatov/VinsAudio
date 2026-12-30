"""Resolve PortAudio WASAPI indices to stable Windows endpoint identities."""

import ctypes

import sounddevice as sd


def endpoint_id(index: int) -> str | None:
    try:
        # PortAudio owns the IMMDevice. GetId (slot 5) allocates only the string.
        lookup = ctypes.CDLL(sd._libname).PaWasapi_GetIMMDevice
        lookup.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
        device = ctypes.c_void_p()
        if lookup(index, ctypes.byref(device)) or not device.value:
            return None
        table = ctypes.cast(device, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        get_id = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
        )(table[5])
        value = ctypes.c_void_p()
        if get_id(device, ctypes.byref(value)) or not value.value:
            return None
        try:
            return ctypes.wstring_at(value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(value)
    except (AttributeError, OSError, ValueError):
        return None
