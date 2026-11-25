"""Windows.Graphics.Capture: one frame of one window, even when PrintWindow draws it black.

PrintWindow cannot draw DirectComposition, GPU and many occluded windows (Chromium, Electron,
WinUI, games): it returns one colour, and cuse fell back to a crop of the screen, which shows
whatever covers the window. WGC asks the compositor for the window's own surface, so it is the
window's pixels even behind the person's (cua-driver's `CW/capture.rs`,
docs/designs/computer-use-next.md item 2).

Written against the WinRT ABI with ctypes (the Python projection cannot wrap a Direct3D device):
a D3D11 device, `IGraphicsCaptureItemInterop::CreateForWindow`, a free-threaded frame pool, one
frame, copied to a CPU-readable texture. No cursor, no yellow border where Windows allows it.

`capture(hwnd)` returns a PIL image of the window at its pixel size, or None (no WGC, a minimised
window, no frame within `wait`). Callers keep their own fallback, and the password blackout runs
on this image as on any other (agent/native/sight.py).
"""
import ctypes
import threading
import time
from ctypes import POINTER, byref, c_int32, c_uint32, c_void_p, wintypes

from PIL import Image

HRESULT = ctypes.c_long


def _limit(key: str):
    """The limit `key` (Settings > Limits), read when used; None means no limit. Imported
    here, not at the top: cuse imports agent, and this must not make a cycle."""
    from cuse import limits
    return limits.get(None, key)


BGRA = 87                   # DirectXPixelFormat.B8G8R8A8UIntNormalized

_lock = threading.Lock()
_device = {}                # one D3D11 device and its context, made once
last = {"how": "", "seconds": 0.0}


class GUID(ctypes.Structure):
    _fields_ = [("a", c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    @classmethod
    def of(cls, text):
        import uuid
        u = uuid.UUID(text)
        g = cls()
        ctypes.memmove(byref(g), u.bytes_le, 16)
        return g


IID_IDXGIDevice = GUID.of("54ec77fa-1377-44e6-8c32-88fd5f44c84c")
IID_ItemInterop = GUID.of("3628E81B-3CAC-4C60-B7F4-23CE0E0C3356")
IID_Item = GUID.of("79C3F95B-31F7-4EC2-A464-632EF5D30760")
IID_PoolStatics2 = GUID.of("589B103F-6BBC-5DF5-A991-02E28B3B66D5")
IID_Closable = GUID.of("30D5A829-7FA4-4026-83BB-D75BAE4EA99E")
IID_DxgiAccess = GUID.of("A9B3D012-3DF2-4EE3-B8D1-8695F457D3C1")
IID_Texture2D = GUID.of("6f15aaf2-d208-4e89-9ab4-489535d34f9c")
IID_Session2 = GUID.of("2C39AE40-7D2E-5044-804E-8B6799D4CF9E")
IID_Session3 = GUID.of("f2cdd966-22ae-5ea1-9596-3a289344c3be")


class SizeInt32(ctypes.Structure):
    _fields_ = [("w", c_int32), ("h", c_int32)]


class TexDesc(ctypes.Structure):
    _fields_ = [("Width", c_uint32), ("Height", c_uint32), ("MipLevels", c_uint32), ("ArraySize", c_uint32),
                ("Format", c_uint32), ("Count", c_uint32), ("Quality", c_uint32), ("Usage", c_uint32),
                ("BindFlags", c_uint32), ("CPUAccessFlags", c_uint32), ("MiscFlags", c_uint32)]


class Mapped(ctypes.Structure):
    _fields_ = [("pData", c_void_p), ("RowPitch", c_uint32), ("DepthPitch", c_uint32)]


def _call(obj, index, *args, types=()):
    """Method `index` of COM object `obj` (a c_void_p), with argument types `types`."""
    vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
    fn = ctypes.WINFUNCTYPE(HRESULT, c_void_p, *types)(vtbl[index])
    hr = fn(obj, *args)
    if hr < 0:
        raise OSError(f"COM call {index} failed: 0x{hr & 0xFFFFFFFF:08X}")
    return hr


def _release(obj):
    if obj and obj.value:
        vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p)))[0]
        ctypes.WINFUNCTYPE(c_uint32, c_void_p)(vtbl[2])(obj)


def _qi(obj, iid):
    out = c_void_p()
    _call(obj, 0, byref(iid), byref(out), types=(POINTER(GUID), POINTER(c_void_p)))
    return out


def _factory(name, iid):
    combase = ctypes.windll.combase
    hs = c_void_p()
    combase.WindowsCreateString(ctypes.c_wchar_p(name), len(name), byref(hs))
    try:
        out = c_void_p()
        hr = combase.RoGetActivationFactory(hs, byref(iid), byref(out))
        if hr < 0:
            raise OSError(f"no activation factory for {name}: 0x{hr & 0xFFFFFFFF:08X}")
        return out
    finally:
        combase.WindowsDeleteString(hs)


def _devices():
    """(ID3D11Device, its immediate context, the WinRT IDirect3DDevice), made once."""
    if not _device:
        d3d11 = ctypes.windll.d3d11
        dev, ctx, level = c_void_p(), c_void_p(), c_int32()
        hr = d3d11.D3D11CreateDevice(None, 1, None, 0x20, None, 0, 7, byref(dev), byref(level), byref(ctx))
        if hr < 0:     # no hardware device: WARP, as cua-driver falls back to
            hr = d3d11.D3D11CreateDevice(None, 5, None, 0x20, None, 0, 7, byref(dev), byref(level), byref(ctx))
        if hr < 0:
            raise OSError(f"no Direct3D 11 device: 0x{hr & 0xFFFFFFFF:08X}")
        dxgi = _qi(dev, IID_IDXGIDevice)
        winrt_dev = c_void_p()
        hr = d3d11.CreateDirect3D11DeviceFromDXGIDevice(dxgi, byref(winrt_dev))
        _release(dxgi)
        if hr < 0:
            raise OSError(f"no WinRT device: 0x{hr & 0xFFFFFFFF:08X}")
        _device.update(dev=dev, ctx=ctx, winrt=winrt_dev)
    return _device["dev"], _device["ctx"], _device["winrt"]


def supported():
    """Is Windows.Graphics.Capture there (Windows 10 1903 and later)?"""
    try:
        ctypes.windll.combase.RoInitialize(1)
        f = _factory("Windows.Graphics.Capture.GraphicsCaptureItem", IID_ItemInterop)
        _release(f)
        return True
    except Exception:
        return False


def _texture_pixels(dev, ctx, texture):
    desc = TexDesc()
    vtbl = ctypes.cast(texture, POINTER(POINTER(c_void_p)))[0]
    ctypes.WINFUNCTYPE(None, c_void_p, POINTER(TexDesc))(vtbl[10])(texture, byref(desc))
    desc.MipLevels, desc.ArraySize, desc.Count, desc.Quality = 1, 1, 1, 0
    desc.Usage, desc.BindFlags, desc.CPUAccessFlags, desc.MiscFlags = 3, 0, 0x20000, 0   # staging, CPU read
    staging = c_void_p()
    _call(dev, 5, byref(desc), None, byref(staging), types=(POINTER(TexDesc), c_void_p, POINTER(c_void_p)))
    try:
        cvt = ctypes.cast(ctx, POINTER(POINTER(c_void_p)))[0]
        ctypes.WINFUNCTYPE(None, c_void_p, c_void_p, c_void_p)(cvt[47])(ctx, staging, texture)   # CopyResource
        mapped = Mapped()
        _call(ctx, 14, staging, 0, 1, 0, byref(mapped), types=(c_void_p, c_uint32, c_uint32, c_uint32, POINTER(Mapped)))
        try:
            w, h, pitch = desc.Width, desc.Height, mapped.RowPitch
            raw = ctypes.string_at(mapped.pData, pitch * h)
        finally:
            ctypes.WINFUNCTYPE(None, c_void_p, c_void_p, c_uint32)(cvt[15])(ctx, staging, 0)     # Unmap
    finally:
        _release(staging)
    return Image.frombuffer("RGBA", (w, h), raw, "raw", "BGRA", pitch, 1).convert("RGB")


def _capture(hwnd, wait):
    dev, ctx, winrt_dev = _devices()
    interop = _factory("Windows.Graphics.Capture.GraphicsCaptureItem", IID_ItemInterop)
    item = pool_statics = pool = session = frame = surface = access = texture = None
    try:
        item = c_void_p()
        _call(interop, 3, wintypes.HWND(hwnd), byref(IID_Item), byref(item),
              types=(wintypes.HWND, POINTER(GUID), POINTER(c_void_p)))
        size = SizeInt32()
        _call(item, 7, byref(size), types=(POINTER(SizeInt32),))
        if size.w <= 0 or size.h <= 0:
            return None
        pool_statics = _factory("Windows.Graphics.Capture.Direct3D11CaptureFramePool", IID_PoolStatics2)
        pool = c_void_p()
        _call(pool_statics, 6, winrt_dev, BGRA, 1, size, byref(pool),
              types=(c_void_p, c_int32, c_int32, SizeInt32, POINTER(c_void_p)))
        session = c_void_p()
        _call(pool, 10, item, byref(session), types=(c_void_p, POINTER(c_void_p)))
        for iid, index in ((IID_Session2, 7), (IID_Session3, 7)):
            try:        # no cursor in the picture; no yellow border where Windows allows it
                extra = _qi(session, iid)
                _call(extra, index, 0, types=(ctypes.c_bool,))
                _release(extra)
            except OSError:
                pass
        _call(session, 6)                                   # StartCapture
        end = time.monotonic() + wait
        frame = c_void_p()
        while time.monotonic() < end:
            _call(pool, 7, byref(frame), types=(POINTER(c_void_p),))     # TryGetNextFrame
            if frame.value:
                break
            time.sleep(0.01)
        if not frame.value:
            return None
        surface = c_void_p()
        _call(frame, 6, byref(surface), types=(POINTER(c_void_p),))
        access = _qi(surface, IID_DxgiAccess)
        texture = c_void_p()
        _call(access, 3, byref(IID_Texture2D), byref(texture), types=(POINTER(GUID), POINTER(c_void_p)))
        return _texture_pixels(dev, ctx, texture)
    finally:
        for obj in (texture, access, surface):
            _release(obj)
        for obj in (frame, session, pool):
            if obj is not None and obj.value:
                try:
                    closable = _qi(obj, IID_Closable)
                    _call(closable, 6)
                    _release(closable)
                except OSError:
                    pass
                _release(obj)
        for obj in (pool_statics, item, interop):
            _release(obj)


def capture(hwnd, wait=None):
    """The window `hwnd` as WGC sees it (a PIL RGB image at its pixel size), or None."""
    start = time.perf_counter()
    wait = _limit("sight.first_frame") if wait is None else wait
    with _lock:
        try:
            ctypes.windll.combase.RoInitialize(1)       # multithreaded; already set is fine
            image = _capture(hwnd, wait)
            last.update(how="wgc" if image is not None else "no frame", seconds=time.perf_counter() - start)
            return image
        except Exception as e:
            last.update(how=f"failed: {e}", seconds=time.perf_counter() - start)
            return None
