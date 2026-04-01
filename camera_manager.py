import sys
import os
import time
import platform
import numpy as np
import cv2
from ctypes import *

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))

if platform.system() == "Windows":
    _runtime_dirs = [
        r"C:\Program Files (x86)\Common Files\MVS\Runtime\Win64_x64",
        r"C:\Program Files (x86)\Common Files\MVS\Runtime\Win32_i86",
        r"C:\Program Files\Common Files\MVS\Runtime\Win64_x64",
    ]
    for _d in _runtime_dirs:
        if os.path.isdir(_d):
            os.environ["PATH"] = _d + ";" + os.environ.get("PATH", "")
            if hasattr(os, "add_dll_directory"):
                os.add_dll_directory(_d)
            break

sys.path.append(os.path.join(_THIS_DIR, "MvImport"))
from MvImport.MvCameraControl_class import *
from MvImport.MvErrorDefine_const import *
from MvImport.CameraParams_header import *
from MvImport.CameraParams_const import *
from MvImport.PixelType_header import *


def _decode_char(ctypes_char_array):
    byte_str = memoryview(ctypes_char_array).tobytes()
    null_index = byte_str.find(b'\x00')
    if null_index != -1:
        byte_str = byte_str[:null_index]
    for encoding in ['gbk', 'utf-8', 'latin-1']:
        try:
            return byte_str.decode(encoding)
        except UnicodeDecodeError:
            continue
    return byte_str.decode('latin-1', errors='replace')


class HikCamera:
    """Single Hikvision GigE camera wrapper with pre-allocated buffers."""

    def __init__(self, name: str, serial_number: str):
        self.name = name
        self.serial_number = serial_number
        self.cam = MvCamera()
        self._device_info = None
        self._is_open = False
        self._is_grabbing = False
        self._bgr_buf = None
        self._bgr_buf_size = 0
        self._convert_param = None
        self._bgr_array = None

    def _find_device(self, device_list: MV_CC_DEVICE_INFO_LIST) -> bool:
        for i in range(device_list.nDeviceNum):
            info = cast(device_list.pDeviceInfo[i], POINTER(MV_CC_DEVICE_INFO)).contents
            if info.nTLayerType in (MV_GIGE_DEVICE, 0x00000100):
                sn = _decode_char(info.SpecialInfo.stGigEInfo.chSerialNumber)
                if sn == self.serial_number:
                    self._device_info = info
                    return True
        return False

    def open(self, device_list: MV_CC_DEVICE_INFO_LIST,
             exposure_time: float = 30000, gain: float = 0.0,
             gev_scpd: int = 8000, image_node_num: int = 5):
        if not self._find_device(device_list):
            raise RuntimeError(f"[{self.name}] Device SN={self.serial_number} not found")

        ret = self.cam.MV_CC_CreateHandle(self._device_info)
        if ret != 0:
            raise RuntimeError(f"[{self.name}] CreateHandle failed [0x{ret:08x}]")

        ret = self.cam.MV_CC_OpenDevice(MV_ACCESS_Exclusive, 0)
        if ret != 0:
            raise RuntimeError(f"[{self.name}] OpenDevice failed [0x{ret:08x}]")
        self._is_open = True

        if self._device_info.nTLayerType in (MV_GIGE_DEVICE, 0x00000100):
            pkt = self.cam.MV_CC_GetOptimalPacketSize()
            if pkt > 0:
                self.cam.MV_CC_SetIntValue("GevSCPSPacketSize", pkt)

            # Enable packet resend — recovers lost GigE packets that cause
            # horizontal stripe artifacts.  The official MVS client enables
            # this by default; without it, any packet loss shows up as
            # corrupted image rows.
            self.cam.MV_GIGE_SetResend(1, 100, 50)
            self.cam.MV_GIGE_SetResendMaxRetryTimes(50)
            self.cam.MV_GIGE_SetResendTimeInterval(10)

            # Inter-packet delay (GevSCPD) — reduces collisions when multiple
            # cameras share one uplink; use 0 on dedicated NICs per camera.
            self.cam.MV_CC_SetIntValue("GevSCPD", int(gev_scpd))

        self.cam.MV_CC_SetImageNodeNum(int(image_node_num))
        self.cam.MV_CC_SetFloatValue("ExposureTime", float(exposure_time))
        self.cam.MV_CC_SetFloatValue("Gain", float(gain))

    def set_frame_rate(self, fps: float):
        self.cam.MV_CC_SetBoolValue("AcquisitionFrameRateEnable", True)
        self.cam.MV_CC_SetFloatValue("AcquisitionFrameRate", float(fps))

    def reset_roi(self):
        """Reset to full sensor resolution."""
        self.cam.MV_CC_SetIntValue("OffsetX", 0)
        self.cam.MV_CC_SetIntValue("OffsetY", 0)
        max_w = MVCC_INTVALUE()
        max_h = MVCC_INTVALUE()
        self.cam.MV_CC_GetIntValue("WidthMax", max_w)
        self.cam.MV_CC_GetIntValue("HeightMax", max_h)
        self.cam.MV_CC_SetIntValue("Width", max_w.nCurValue)
        self.cam.MV_CC_SetIntValue("Height", max_h.nCurValue)

    def set_roi(self, width: int, height: int, offset_x: int = -1, offset_y: int = -1):
        """Set Region of Interest to reduce data transferred over GigE.
        If offsets are -1, center the ROI on the sensor."""
        self.cam.MV_CC_SetIntValue("Width", width)
        self.cam.MV_CC_SetIntValue("Height", height)
        if offset_x >= 0:
            self.cam.MV_CC_SetIntValue("OffsetX", offset_x)
        else:
            max_w_val = MVCC_INTVALUE()
            self.cam.MV_CC_GetIntValue("WidthMax", max_w_val)
            self.cam.MV_CC_SetIntValue("OffsetX", (max_w_val.nCurValue - width) // 2)
        if offset_y >= 0:
            self.cam.MV_CC_SetIntValue("OffsetY", offset_y)
        else:
            max_h_val = MVCC_INTVALUE()
            self.cam.MV_CC_GetIntValue("HeightMax", max_h_val)
            self.cam.MV_CC_SetIntValue("OffsetY", (max_h_val.nCurValue - height) // 2)

    def set_trigger_software(self):
        self.cam.MV_CC_SetEnumValue("TriggerMode", MV_TRIGGER_MODE_ON)
        self.cam.MV_CC_SetEnumValue("TriggerSource", MV_TRIGGER_SOURCE_SOFTWARE)

    def set_continuous_mode(self):
        self.cam.MV_CC_SetEnumValue("TriggerMode", MV_TRIGGER_MODE_OFF)

    def start_grabbing(self):
        ret = self.cam.MV_CC_StartGrabbing()
        if ret != 0:
            raise RuntimeError(f"[{self.name}] StartGrabbing failed [0x{ret:08x}]")
        self._is_grabbing = True

    def stop_grabbing(self):
        if self._is_grabbing:
            self.cam.MV_CC_StopGrabbing()
            self._is_grabbing = False

    def trigger_software(self):
        return self.cam.MV_CC_SetCommandValue("TriggerSoftware")

    def _ensure_bgr_buffer(self, width, height):
        """Pre-allocate BGR conversion buffer and numpy array (once)."""
        needed = width * height * 3
        if self._bgr_buf_size >= needed:
            return
        self._bgr_buf_size = needed
        self._bgr_buf = (c_ubyte * needed)()
        self._convert_param = MV_CC_PIXEL_CONVERT_PARAM_EX()
        memset(byref(self._convert_param), 0, sizeof(self._convert_param))
        self._convert_param.enDstPixelType = PixelType_Gvsp_BGR8_Packed
        self._convert_param.pDstBuffer = self._bgr_buf
        self._convert_param.nDstBufferSize = needed
        self._bgr_array = np.frombuffer(self._bgr_buf, dtype=np.uint8).reshape(height, width, 3)

    def grab_frame(self, timeout_ms: int = 1000) -> tuple:
        """Grab one frame. Returns (bgr_image, frame_info) or (None, None).
        Uses pre-allocated buffers for zero-copy conversion."""
        frame_out = MV_FRAME_OUT()
        memset(byref(frame_out), 0, sizeof(frame_out))
        ret = self.cam.MV_CC_GetImageBuffer(frame_out, timeout_ms)
        if ret != 0 or frame_out.pBufAddr is None:
            return None, None

        info = frame_out.stFrameInfo
        self._ensure_bgr_buffer(info.nWidth, info.nHeight)

        self._convert_param.nWidth = info.nWidth
        self._convert_param.nHeight = info.nHeight
        self._convert_param.enSrcPixelType = info.enPixelType
        self._convert_param.pSrcData = frame_out.pBufAddr
        self._convert_param.nSrcDataLen = info.nFrameLen

        ret = self.cam.MV_CC_ConvertPixelTypeEx(self._convert_param)
        if ret != 0:
            self.cam.MV_CC_FreeImageBuffer(frame_out)
            return None, None

        # _bgr_array is a view into _bgr_buf; copy so the buffer can be reused
        bgr = self._bgr_array.copy()

        frame_info = {
            "width": info.nWidth,
            "height": info.nHeight,
            "frame_num": info.nFrameNum,
            "host_timestamp": info.nHostTimeStamp,
            "dev_timestamp_high": info.nDevTimeStampHigh,
            "dev_timestamp_low": info.nDevTimeStampLow,
        }

        self.cam.MV_CC_FreeImageBuffer(frame_out)
        return bgr, frame_info

    def grab_frame_into(self, out_array: np.ndarray, timeout_ms: int = 1000):
        """Grab one frame directly into a pre-allocated numpy array.
        out_array must be shape (H, W, 3) uint8.
        Returns frame_info dict or None on failure. ZERO-COPY path."""
        frame_out = MV_FRAME_OUT()
        memset(byref(frame_out), 0, sizeof(frame_out))
        ret = self.cam.MV_CC_GetImageBuffer(frame_out, timeout_ms)
        if ret != 0 or frame_out.pBufAddr is None:
            return None

        info = frame_out.stFrameInfo
        h, w = out_array.shape[:2]
        buf_size = w * h * 3
        dst_ptr = out_array.ctypes.data_as(POINTER(c_ubyte))

        if self._convert_param is None:
            self._convert_param = MV_CC_PIXEL_CONVERT_PARAM_EX()
            memset(byref(self._convert_param), 0, sizeof(self._convert_param))
            self._convert_param.enDstPixelType = PixelType_Gvsp_BGR8_Packed

        self._convert_param.nWidth = info.nWidth
        self._convert_param.nHeight = info.nHeight
        self._convert_param.enSrcPixelType = info.enPixelType
        self._convert_param.pSrcData = frame_out.pBufAddr
        self._convert_param.nSrcDataLen = info.nFrameLen
        self._convert_param.pDstBuffer = dst_ptr
        self._convert_param.nDstBufferSize = buf_size

        ret = self.cam.MV_CC_ConvertPixelTypeEx(self._convert_param)
        self.cam.MV_CC_FreeImageBuffer(frame_out)

        if ret != 0:
            return None

        return {
            "width": info.nWidth,
            "height": info.nHeight,
            "frame_num": info.nFrameNum,
            "host_timestamp": info.nHostTimeStamp,
            "dev_timestamp_high": info.nDevTimeStampHigh,
            "dev_timestamp_low": info.nDevTimeStampLow,
        }

    def detect_bayer_code(self, timeout_ms: int = 2000):
        """Auto-detect the correct OpenCV Bayer conversion code by comparing
        SDK conversion (ground truth) with all 4 OpenCV Bayer patterns on the
        same raw frame. Returns (pattern_name, cv2_code)."""
        frame_out = MV_FRAME_OUT()
        memset(byref(frame_out), 0, sizeof(frame_out))
        ret = self.cam.MV_CC_GetImageBuffer(frame_out, timeout_ms)
        if ret != 0 or frame_out.pBufAddr is None:
            return "BayerBG", cv2.COLOR_BayerBG2BGR

        info = frame_out.stFrameInfo
        w, h = info.nWidth, info.nHeight

        raw_bytes = (c_ubyte * (w * h))()
        memmove(raw_bytes, frame_out.pBufAddr, w * h)
        raw_2d = np.frombuffer(raw_bytes, dtype=np.uint8).reshape(h, w)

        bgr_size = w * h * 3
        bgr_buf = (c_ubyte * bgr_size)()
        cvt = MV_CC_PIXEL_CONVERT_PARAM_EX()
        memset(byref(cvt), 0, sizeof(cvt))
        cvt.nWidth = w
        cvt.nHeight = h
        cvt.enSrcPixelType = info.enPixelType
        cvt.pSrcData = frame_out.pBufAddr
        cvt.nSrcDataLen = info.nFrameLen
        cvt.enDstPixelType = PixelType_Gvsp_BGR8_Packed
        cvt.pDstBuffer = bgr_buf
        cvt.nDstBufferSize = bgr_size
        self.cam.MV_CC_ConvertPixelTypeEx(cvt)
        self.cam.MV_CC_FreeImageBuffer(frame_out)

        sdk_bgr = np.frombuffer(bgr_buf, dtype=np.uint8).reshape(h, w, 3)

        candidates = [
            ("BayerBG", cv2.COLOR_BayerBG2BGR),
            ("BayerGB", cv2.COLOR_BayerGB2BGR),
            ("BayerRG", cv2.COLOR_BayerRG2BGR),
            ("BayerGR", cv2.COLOR_BayerGR2BGR),
        ]
        best_name, best_code, best_mse = "BayerBG", cv2.COLOR_BayerBG2BGR, float("inf")
        for name, code in candidates:
            cv_bgr = cv2.cvtColor(raw_2d, code)
            mse = float(np.mean((sdk_bgr.astype(np.float32) - cv_bgr.astype(np.float32)) ** 2))
            if mse < best_mse:
                best_mse = mse
                best_name, best_code = name, code

        return best_name, best_code

    def grab_raw_into(self, out_array: np.ndarray, timeout_ms: int = 1000):
        """Grab one RAW Bayer frame into a pre-allocated array. NO color
        conversion — maximum speed. out_array shape must be (H, W) uint8.
        Returns frame_info dict or None."""
        frame_out = MV_FRAME_OUT()
        memset(byref(frame_out), 0, sizeof(frame_out))
        ret = self.cam.MV_CC_GetImageBuffer(frame_out, timeout_ms)
        if ret != 0 or frame_out.pBufAddr is None:
            return None

        info = frame_out.stFrameInfo
        n_bytes = info.nWidth * info.nHeight
        memmove(out_array.ctypes.data, frame_out.pBufAddr, n_bytes)

        frame_info = {
            "width": info.nWidth,
            "height": info.nHeight,
            "frame_num": info.nFrameNum,
            "host_timestamp": info.nHostTimeStamp,
            "dev_timestamp_high": info.nDevTimeStampHigh,
            "dev_timestamp_low": info.nDevTimeStampLow,
            "pixel_type": info.enPixelType,
        }
        self.cam.MV_CC_FreeImageBuffer(frame_out)
        return frame_info

    def close(self):
        self.stop_grabbing()
        if self._is_open:
            self.cam.MV_CC_CloseDevice()
            self.cam.MV_CC_DestroyHandle()
            self._is_open = False

    def __del__(self):
        self.close()


class DualCameraManager:
    """Manages two Hikvision cameras."""

    def __init__(self, cam0_sn: str, cam1_sn: str,
                 exposure_time: float = 30000, gain: float = 0.0,
                 gev_scpd: int = 8000, image_node_num: int = 5):
        self.cam0 = HikCamera("cam0", cam0_sn)
        self.cam1 = HikCamera("cam1", cam1_sn)
        self.exposure_time = exposure_time
        self.gain = gain
        self.gev_scpd = gev_scpd
        self.image_node_num = image_node_num
        self._device_list = None

    def open(self):
        MvCamera.MV_CC_Initialize()
        self._device_list = MV_CC_DEVICE_INFO_LIST()
        layer = MV_GIGE_DEVICE | MV_USB_DEVICE
        ret = MvCamera.MV_CC_EnumDevices(layer, self._device_list)
        if ret != 0:
            raise RuntimeError(f"EnumDevices failed [0x{ret:08x}]")
        print(f"Found {self._device_list.nDeviceNum} device(s)")

        self.cam0.open(
            self._device_list, self.exposure_time, self.gain,
            self.gev_scpd, self.image_node_num,
        )
        self.cam1.open(
            self._device_list, self.exposure_time, self.gain,
            self.gev_scpd, self.image_node_num,
        )
        print(f"Opened: {self.cam0.name}({self.cam0.serial_number}), "
              f"{self.cam1.name}({self.cam1.serial_number})")

    def start_software_trigger(self):
        self.cam0.set_trigger_software()
        self.cam1.set_trigger_software()
        self.cam0.start_grabbing()
        self.cam1.start_grabbing()

    def start_continuous(self):
        self.cam0.set_continuous_mode()
        self.cam1.set_continuous_mode()
        self.cam0.start_grabbing()
        self.cam1.start_grabbing()

    def trigger_and_grab(self, timeout_ms: int = 2000):
        self.cam0.trigger_software()
        self.cam1.trigger_software()
        img0, info0 = self.cam0.grab_frame(timeout_ms)
        img1, info1 = self.cam1.grab_frame(timeout_ms)
        return img0, info0, img1, info1

    def close(self):
        self.cam0.close()
        self.cam1.close()
        MvCamera.MV_CC_Finalize()

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *args):
        self.close()
