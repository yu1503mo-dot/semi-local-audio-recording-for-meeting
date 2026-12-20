"""Read the default multimedia render endpoint without changing its volume."""
import ctypes as ct
from uuid import UUID


def _guid(value):
    return ct.create_string_buffer(UUID(value).bytes_le)


def _invoke(obj, slot, types=(), *args):
    # COM vtable slots include IUnknown's three entries.
    table = ct.cast(obj, ct.POINTER(ct.POINTER(ct.c_void_p))).contents
    method = ct.WINFUNCTYPE(ct.c_long, ct.c_void_p, *types)(table[slot])
    if method(obj, *args) < 0:
        raise OSError("Windows audio endpoint unavailable")


def output_warning():
    ole = ct.windll.ole32
    init = ole.CoInitialize(None)
    ptr = ct.c_void_p
    devices, device, volume = ptr(), ptr(), ptr()
    try:
        # MMDeviceEnumerator -> GetDefaultAudioEndpoint(eRender, eMultimedia)
        hr = ole.CoCreateInstance(_guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), None, 1,
                                  _guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), ct.byref(devices))
        if hr < 0:
            raise OSError
        _invoke(devices, 4, (ct.c_int, ct.c_int, ptr), 0, 1, ct.byref(device))
        # IMMDevice::Activate(IAudioEndpointVolume)
        _invoke(device, 3, (ptr, ct.c_uint, ptr, ptr),
                _guid("5CDF2C82-841E-4546-9722-0CF74078229A"), 23, None, ct.byref(volume))
        muted, level = ct.c_int(), ct.c_float()
        _invoke(volume, 15, (ptr,), ct.byref(muted))  # GetMute
        _invoke(volume, 9, (ptr,), ct.byref(level))   # GetMasterVolumeLevelScalar
        if muted.value:
            return "PCの再生音がミュート中です。音声を取得できない場合があります。ミュートを解除してください。"
        if level.value <= 0:
            return "PCの再生音量が0です。音声を取得するには音量を上げてください。"
        return ""
    except OSError:
        return "既定の再生音量を確認できません。出力機器とミュート設定を確認してください。"
    finally:
        for obj in (volume, device, devices):
            if obj:
                _invoke(obj, 2)  # IUnknown::Release
        if init >= 0:
            ole.CoUninitialize()
