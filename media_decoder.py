"""Zero-dependency native Windows Media Foundation audio decoder (MP3, M4A, AAC, FLAC, WMA, MP4, WAV).

Decodes compressed audio files and 30-second Deezer/iTunes studio previews directly to mono float32 PCM
using Windows built-in mfplat.dll + mfreadwrite.dll without requiring ffmpeg or external packages.
"""

from __future__ import annotations

import ctypes
from ctypes import POINTER, Structure, byref, c_int32, c_int64, c_ubyte, c_uint16, c_uint32, c_void_p, c_wchar_p
import os
from pathlib import Path
import sys
import tempfile
import threading
import uuid

import numpy as np

from logging_setup import get_logger

log = get_logger("media_decoder")

MF_VERSION = 0x00020070
MF_STARTUP_LITE = 0x00000001
MF_SOURCE_READER_ALL_STREAMS = 0xFFFFFFFE
MF_SOURCE_READER_FIRST_AUDIO_STREAM = 0xFFFFFFFD
MF_SOURCE_READERF_ENDOFSTREAM = 0x00000002
COINIT_MULTITHREADED = 0x0

MF_SUPPORTED_EXTENSIONS = (".mp3", ".m4a", ".aac", ".flac", ".wma", ".mp4", ".wav")


class _GUID(Structure):
    _fields_ = [
        ("Data1", c_uint32),
        ("Data2", c_uint16),
        ("Data3", c_uint16),
        ("Data4", c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, text: str) -> "_GUID":
        u = uuid.UUID(text)
        b = u.bytes_le
        return cls.from_buffer_copy(b)


# Official Microsoft Media Foundation GUIDs (mfapi.h / mfobjects.h)
MF_MT_MAJOR_TYPE = _GUID.from_str("48eba18e-f8c9-4687-bf11-0a74c9f96a8f")
MF_MT_SUBTYPE = _GUID.from_str("f7e34c9a-42e8-4714-b74b-cb29d72c35e5")
MF_MT_AUDIO_NUM_CHANNELS = _GUID.from_str("37e48bf5-645e-4c5b-89de-ada9e29b696a")
MF_MT_AUDIO_SAMPLES_PER_SECOND = _GUID.from_str("5faeeae7-0290-4c31-9e8a-c534f68d9dba")
MF_MT_AUDIO_BITS_PER_SAMPLE = _GUID.from_str("f2deb57f-40fa-4764-aa33-ed4f2d1ff669")
MFMediaType_Audio = _GUID.from_str("73647561-0000-0010-8000-00aa00389b71")
MFAudioFormat_PCM = _GUID.from_str("00000001-0000-0010-8000-00aa00389b71")

_mf_lock = threading.Lock()
_mf_available_cache: bool | None = None
_ole32 = None
_mfplat = None
_mfreadwrite = None


def _vtable_fn(com_ptr: c_void_p, index: int, restype, *argtypes):
    vtable = ctypes.cast(com_ptr, POINTER(POINTER(c_void_p))).contents
    fn_addr = vtable[index]
    proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    return proto(fn_addr)


def _release(com_ptr: c_void_p | None) -> None:
    if com_ptr and com_ptr.value:
        try:
            _vtable_fn(com_ptr, 2, c_uint32)(com_ptr)
        except Exception:
            pass


def is_media_foundation_available() -> bool:
    """Return True if Windows Media Foundation DLLs are available in this process."""
    global _mf_available_cache, _ole32, _mfplat, _mfreadwrite
    if _mf_available_cache is not None:
        return _mf_available_cache
    if sys.platform != "win32":
        _mf_available_cache = False
        return False
    with _mf_lock:
        if _mf_available_cache is not None:
            return _mf_available_cache
        try:
            _ole32 = ctypes.WinDLL("ole32.dll")
            _mfplat = ctypes.WinDLL("mfplat.dll")
            _mfreadwrite = ctypes.WinDLL("mfreadwrite.dll")

            _ole32.CoInitializeEx.argtypes = [c_void_p, c_uint32]
            _ole32.CoInitializeEx.restype = c_int32
            _ole32.CoUninitialize.argtypes = []
            _ole32.CoUninitialize.restype = None

            _mfplat.MFStartup.argtypes = [c_uint32, c_uint32]
            _mfplat.MFStartup.restype = c_int32
            _mfplat.MFShutdown.argtypes = []
            _mfplat.MFShutdown.restype = c_int32
            _mfplat.MFCreateMediaType.argtypes = [POINTER(c_void_p)]
            _mfplat.MFCreateMediaType.restype = c_int32

            _mfreadwrite.MFCreateSourceReaderFromURL.argtypes = [c_wchar_p, c_void_p, POINTER(c_void_p)]
            _mfreadwrite.MFCreateSourceReaderFromURL.restype = c_int32
            _mf_available_cache = True
        except Exception as err:
            log.debug("Windows Media Foundation unavailable: %s", err)
            _mf_available_cache = False
        return _mf_available_cache


def decode_file_media_foundation(
    path: Path | str,
    *,
    max_seconds: float = 90.0,
) -> tuple[np.ndarray, int]:
    """Decode an audio file (MP3, M4A, AAC, FLAC, WMA, MP4, WAV) to mono float32 PCM (int16 scale) + sample rate."""
    if not is_media_foundation_available():
        raise ValueError("Windows Media Foundation недоступен на этой платформе")

    file_path = str(Path(path).resolve())
    co_hr = _ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
    co_inited = co_hr in (0, 1)  # S_OK or S_FALSE
    mf_inited = False
    reader = c_void_p()
    req_type = c_void_p()
    out_type = c_void_p()
    try:
        hr = _mfplat.MFStartup(MF_VERSION, MF_STARTUP_LITE)
        if hr < 0:
            raise ValueError(f"MFStartup failed (0x{hr & 0xFFFFFFFF:08X})")
        mf_inited = True

        hr = _mfreadwrite.MFCreateSourceReaderFromURL(file_path, None, byref(reader))
        if hr < 0 or not reader.value:
            raise ValueError("Не удалось открыть аудиофайл через Windows Media Foundation")

        # Select ONLY the first audio stream (ignore video tracks in MP4 etc.)
        set_sel = _vtable_fn(reader, 4, c_int32, c_uint32, c_int32)
        set_sel(reader, MF_SOURCE_READER_ALL_STREAMS, 0)
        hr = set_sel(reader, MF_SOURCE_READER_FIRST_AUDIO_STREAM, 1)
        if hr < 0:
            raise ValueError("В файле не найдена аудиодорожка")

        # Request uncompressed 16-bit integer PCM output
        hr = _mfplat.MFCreateMediaType(byref(req_type))
        if hr < 0 or not req_type.value:
            raise ValueError("MFCreateMediaType failed")
        set_guid = _vtable_fn(req_type, 24, c_int32, POINTER(_GUID), POINTER(_GUID))
        set_u32 = _vtable_fn(req_type, 21, c_int32, POINTER(_GUID), c_uint32)
        set_guid(req_type, byref(MF_MT_MAJOR_TYPE), byref(MFMediaType_Audio))
        set_guid(req_type, byref(MF_MT_SUBTYPE), byref(MFAudioFormat_PCM))
        set_u32(req_type, byref(MF_MT_AUDIO_BITS_PER_SAMPLE), 16)

        set_cur_mt = _vtable_fn(reader, 7, c_int32, c_uint32, POINTER(c_uint32), c_void_p)
        hr = set_cur_mt(reader, MF_SOURCE_READER_FIRST_AUDIO_STREAM, None, req_type)
        if hr < 0:
            raise ValueError("Формат аудио не поддерживается декодером Windows")

        # Read back actual negotiated sample rate & channel count
        get_cur_mt = _vtable_fn(reader, 6, c_int32, c_uint32, POINTER(c_void_p))
        hr = get_cur_mt(reader, MF_SOURCE_READER_FIRST_AUDIO_STREAM, byref(out_type))
        if hr < 0 or not out_type.value:
            raise ValueError("Не удалось определить параметры аудиопотока")

        get_u32 = _vtable_fn(out_type, 7, c_int32, POINTER(_GUID), POINTER(c_uint32))
        rate_val = c_uint32(0)
        ch_val = c_uint32(0)
        bits_val = c_uint32(16)
        get_u32(out_type, byref(MF_MT_AUDIO_SAMPLES_PER_SECOND), byref(rate_val))
        get_u32(out_type, byref(MF_MT_AUDIO_NUM_CHANNELS), byref(ch_val))
        get_u32(out_type, byref(MF_MT_AUDIO_BITS_PER_SAMPLE), byref(bits_val))
        rate = int(rate_val.value)
        channels = max(1, int(ch_val.value))
        bits = int(bits_val.value) or 16
        if rate <= 0 or bits != 16:
            raise ValueError(f"Неподдерживаемые параметры PCM (rate={rate}, bits={bits})")

        read_sample = _vtable_fn(
            reader, 9, c_int32,
            c_uint32, c_uint32, POINTER(c_uint32), POINTER(c_uint32), POINTER(c_int64), POINTER(c_void_p),
        )
        max_bytes = int(max(5.0, max_seconds) * rate * channels * 2)
        raw_chunks: list[bytes] = []
        total_bytes = 0

        while total_bytes < max_bytes:
            actual_idx = c_uint32(0)
            flags = c_uint32(0)
            ts = c_int64(0)
            sample = c_void_p()
            hr = read_sample(
                reader, MF_SOURCE_READER_FIRST_AUDIO_STREAM, 0,
                byref(actual_idx), byref(flags), byref(ts), byref(sample),
            )
            if hr < 0:
                break
            if flags.value & MF_SOURCE_READERF_ENDOFSTREAM:
                _release(sample)
                break
            if not sample.value:
                continue
            buf = c_void_p()
            try:
                conv = _vtable_fn(sample, 41, c_int32, POINTER(c_void_p))
                if conv(sample, byref(buf)) >= 0 and buf.value:
                    lock_fn = _vtable_fn(buf, 3, c_int32, POINTER(c_void_p), POINTER(c_uint32), POINTER(c_uint32))
                    unlock_fn = _vtable_fn(buf, 4, c_int32)
                    data_ptr = c_void_p()
                    max_len = c_uint32(0)
                    cur_len = c_uint32(0)
                    if lock_fn(buf, byref(data_ptr), byref(max_len), byref(cur_len)) >= 0 and cur_len.value > 0:
                        try:
                            take = min(int(cur_len.value), max_bytes - total_bytes)
                            raw_chunks.append(ctypes.string_at(data_ptr.value, take))
                            total_bytes += take
                        finally:
                            unlock_fn(buf)
            finally:
                _release(buf)
                _release(sample)

        if total_bytes < channels * 2 * 100:
            raise ValueError("Аудиофайл не содержит декодируемого звука")

        raw = b"".join(raw_chunks)
        frame_bytes = channels * 2
        usable = (len(raw) // frame_bytes) * frame_bytes
        arr = np.frombuffer(raw[:usable], dtype="<i2").astype(np.float32)
        if channels > 1:
            mono = arr.reshape(-1, channels).mean(axis=1)
        else:
            mono = arr
        return mono.astype(np.float32), rate
    finally:
        _release(out_type)
        _release(req_type)
        _release(reader)
        if mf_inited:
            try:
                _mfplat.MFShutdown()
            except Exception:
                pass
        if co_inited:
            try:
                _ole32.CoUninitialize()
            except Exception:
                pass


def decode_bytes_media_foundation(
    data: bytes,
    suffix: str = ".mp3",
    *,
    max_seconds: float = 90.0,
) -> tuple[np.ndarray, int]:
    """Decode in-memory audio bytes (e.g., Deezer MP3 / iTunes M4A preview) via a temporary file."""
    if not data:
        raise ValueError("Пустые аудиоданные")
    ext = suffix if suffix.startswith(".") else f".{suffix}"
    if ext.lower() not in MF_SUPPORTED_EXTENSIONS:
        ext = ".mp3"
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            tmp.write(data)
            tmp_path = tmp.name
        return decode_file_media_foundation(tmp_path, max_seconds=max_seconds)
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
