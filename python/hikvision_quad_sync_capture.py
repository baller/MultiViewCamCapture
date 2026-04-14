# -*- coding: utf-8 -*-
"""
四台海康 GigE 工业相机 + 同步板硬件触发的采集脚本。

默认将每帧保存为 **JPEG**（``--image-format jpg``），目录结构为 ``run_xxx/frame_NNNNNN/<相机IP下划线>.jpg``（四路同一帧序号在同一文件夹）。默认 ``--jpeg-color-mode rgb``：对 Bayer8 使用 OpenCV 去马赛克后存为 RGB JPEG；Mono8 为三通道灰度图。若偏色或棋盘格，请在 MVS 核对像素格式（Bayer 排列）是否与 ``decode_capture_raw.array_to_rgb_u8`` 中映射一致。默认曝光 ``--exposure-us 30000``（微秒）。

依赖（Windows）:
  1. 安装海康 MVS，确保 MvCameraControl.dll 在 PATH，或把 Runtime 目录加入 PATH。
     常见 Runtime: ``C:\\Program Files (x86)\\Common Files\\MVS\\Runtime\\Win64_x64``
  2. 将 MVS 自带的 ``MvImport`` 目录加入 ``MVS_MVIMPORT_PATH`` 环境变量，或用 ``--mvimport`` 指定。
     常见路径: ``C:\\Program Files\\MVS\\Development\\Samples\\Python\\MvImport``
  3. 在仓库 ``python`` 目录下执行: ``uv run python hikvision_quad_sync_capture.py`` （或已安装依赖的 python）。

网络:
  - PC 与同步板、四台相机同网段；默认同步板 UDP ``192.168.18.15:8888``（请以板卡文档为准）。
  - 触发 JSON 中 ``f=="t"`` 的 ``t`` 字段与 ``CAM_1``…``CAM_4`` 掩码由 ``infinite_sense_core.data`` 解析。

时间同步（重要）:
  - **仅使用网口链路**：通过 ``Synchronizer.set_net_link`` → ``infinite_sense_core.net.NetManager``（UDP + JSON PTP/触发），**不得**使用 ``set_usb_link`` 串口同步。
  - 海康 **MVS / MvImport** 只负责 GigE 取流与曝光等相机参数，**不参与**与同步板的时间同步协议。
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import sys
import threading
import time
from ctypes import POINTER, byref, cast, string_at
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# -----------------------------------------------------------------------------
# 路径：保证可导入 infinite_sense_core（需在 python/ 下运行或将 python 加入 PYTHONPATH）
# -----------------------------------------------------------------------------
_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from infinite_sense_core.data import TriggerEvent, get_trigger_processor
from infinite_sense_core.infinit_sense import Synchronizer

# 与 infinite_sense_core/data.py 中 device_names 一致：CAM_1 对应 bit2
CAM_NAME_TO_INDEX = {"CAM_1": 0, "CAM_2": 1, "CAM_3": 2, "CAM_4": 3}

MV_TRIGGER_MODE_ON = 1
MV_TRIGGER_SOURCE_LINE0 = 0

# 与海康 MvErrorDefine.h 一致（常见错误，便于提示）
MV_E_ACCESS_DENIED = 0x80000203


def _mvs_open_device_hint(ret: int) -> str:
    if ret == MV_E_ACCESS_DENIED:
        return (
            "MV_E_ACCESS_DENIED：相机已被占用或无独占权限。"
            "请关闭 MVS 客户端/其他采集程序/虚拟机里占用该相机的进程后重试；"
            "若必须与其他程序共存，可尝试 --access-mode 3（Control）或 7（Monitor），"
            "但取流与参数写入可能仍受限于对方占用方式。"
        )
    return "详见海康 MVS 文档中的错误码说明。"


def _zero_struct(obj: Any) -> None:
    n = ctypes.sizeof(obj)
    ctypes.memmove(byref(obj), (ctypes.c_char * n)(), n)


def _add_mvs_runtime_dll_dirs() -> None:
    candidates = [
        os.environ.get("MVS_RUNTIME_DIR"),
        r"C:\Program Files (x86)\Common Files\MVS\Runtime\Win64_x64",
        r"C:\Program Files\Common Files\MVS\Runtime\Win64_x64",
    ]
    add = getattr(os, "add_dll_directory", None)
    if not callable(add):
        return
    for d in candidates:
        if d and os.path.isdir(d):
            try:
                add(d)
            except OSError:
                pass


def _prepend_mvimport(mvimport_path: Optional[str]) -> None:
    paths: List[str] = []
    if mvimport_path:
        paths.append(mvimport_path)
    env = os.environ.get("MVS_MVIMPORT_PATH")
    if env:
        paths.append(env)
    paths.extend(
        [
            r"C:\Program Files\MVS\Development\Samples\Python\MvImport",
            r"C:\Program Files (x86)\MVS\Development\Samples\Python\MvImport",
        ]
    )
    for p in paths:
        if p and os.path.isdir(p) and p not in sys.path:
            sys.path.insert(0, p)


def _load_mvs_modules() -> Tuple[Any, Any, Any, Any, Any, int, int, int]:
    _add_mvs_runtime_dll_dirs()
    from MvCameraControl_class import MvCamera
    from CameraParams_header import MV_CC_DEVICE_INFO, MV_CC_DEVICE_INFO_LIST, MV_FRAME_OUT
    from CameraParams_const import MV_GIGE_DEVICE, MV_USB_DEVICE
    from MvErrorDefine_const import MV_OK

    return (
        MvCamera,
        MV_CC_DEVICE_INFO,
        MV_CC_DEVICE_INFO_LIST,
        MV_FRAME_OUT,
        MV_GIGE_DEVICE,
        MV_USB_DEVICE,
        MV_OK,
    )


def _gige_ip_u32(dev_info: Any, MV_GIGE_DEVICE: int) -> int:
    if int(dev_info.nTLayerType) != int(MV_GIGE_DEVICE):
        return 0
    return int(dev_info.SpecialInfo.stGigEInfo.nCurrentIp)


def _ip_u32_to_str(ip: int) -> str:
    return f"{(ip >> 24) & 0xFF}.{(ip >> 16) & 0xFF}.{(ip >> 8) & 0xFF}.{ip & 0xFF}"


def _zero_frame_out(st: Any) -> None:
    _zero_struct(st)


class RealtimeTriggerQuery:
    """全局最新触发时间戳查询（对标 C++ RealtimeTriggerQuery）。

    所有相机 grab 线程共享同一个实例，读取最新的触发时间戳。
    不使用 per-camera FIFO 队列，避免任一相机丢帧/多帧时时间戳永久错位。
    """

    def __init__(self, min_interval_us: int = 50_000, max_interval_us: int = 150_000):
        self._lock = threading.Lock()
        self._current_trigger: int = 0
        self._last_trigger: int = 0
        self._min_interval_us = int(min_interval_us)
        self._max_interval_us = int(max_interval_us)
        self.trigger_count: int = 0
        self.rejected_count: int = 0

    def on_trigger_event(self, event: TriggerEvent) -> None:
        has_cam = any(
            CAM_NAME_TO_INDEX.get(name) is not None
            for name in event.triggered_devices
        )
        if not has_cam:
            return
        trigger = int(event.timestamp_us)
        with self._lock:
            if self._last_trigger > 0:
                interval = abs(trigger - self._last_trigger)
                if interval < self._min_interval_us or interval > self._max_interval_us:
                    self._last_trigger = trigger
                    self.rejected_count += 1
                    return
            self._current_trigger = trigger
            self._last_trigger = trigger
            self.trigger_count += 1

    def get_current_trigger(self) -> int:
        with self._lock:
            return self._current_trigger


@dataclass
class FrameMeta:
    cam_index: int
    camera_ip: str
    frame_index: int
    board_timestamp_us: int
    exposure_compensation_us: int
    sdk_frame_num: int
    sdk_host_timestamp: int
    sdk_trigger_index: int
    width: int
    height: int
    pixel_type: int
    frame_len: int
    exposure_us: float
    media_files: List[str] = field(default_factory=list)


def _configure_hardware_trigger(cam: Any, want_ip: str, trigger_source: int, MV_OK: int) -> None:
    """配置硬件触发：TriggerSelector + TriggerMode + TriggerSource + TriggerActivation + TriggerDelay。"""
    # TriggerSelector = FrameStart（兼容多种型号）
    for sel_name in ("FrameStart", "AcquisitionStart"):
        if cam.MV_CC_SetEnumValueByString("TriggerSelector", sel_name) == MV_OK:
            logging.info("%s: TriggerSelector=%s", want_ip, sel_name)
            break
    else:
        if cam.MV_CC_SetEnumValue("TriggerSelector", 0) != MV_OK:
            logging.warning("%s: TriggerSelector 设置失败（使用相机默认值）", want_ip)

    r = cam.MV_CC_SetEnumValue("TriggerMode", MV_TRIGGER_MODE_ON)
    if r != MV_OK:
        logging.warning("%s: Set TriggerMode=ON 失败 0x%x", want_ip, r)

    r = cam.MV_CC_SetEnumValue("TriggerSource", int(trigger_source))
    if r != MV_OK:
        logging.warning("%s: Set TriggerSource=%s 失败 0x%x", want_ip, trigger_source, r)

    # TriggerActivation = RisingEdge
    for act_name in ("RisingEdge", "Rising Edge"):
        if cam.MV_CC_SetEnumValueByString("TriggerActivation", act_name) == MV_OK:
            logging.info("%s: TriggerActivation=%s", want_ip, act_name)
            break
    else:
        if cam.MV_CC_SetEnumValue("TriggerActivation", 0) != MV_OK:
            logging.warning("%s: TriggerActivation 设置失败（使用相机默认值）", want_ip)

    # TriggerDelay = 0
    if cam.MV_CC_SetFloatValue("TriggerDelay", 0.0) != MV_OK:
        cam.MV_CC_SetIntValue("TriggerDelay", 0)


def _configure_gige_streaming(cam: Any, want_ip: str, MV_OK: int, gev_scpd: int = 8000) -> None:
    """配置 GigE 传输优化：最优包大小、丢包重传、包间延迟。"""
    pkt = cam.MV_CC_GetOptimalPacketSize()
    if pkt > 0:
        r = cam.MV_CC_SetIntValue("GevSCPSPacketSize", pkt)
        if r != MV_OK:
            logging.warning("%s: Set GevSCPSPacketSize 失败 0x%x", want_ip, r)
    else:
        logging.warning("%s: GetOptimalPacketSize 无效: %s", want_ip, pkt)

    # 开启 GigE 丢包重传（对标 C++: MV_GIGE_SetResend(handle, 1, 100, 50)）
    if hasattr(cam, "MV_GIGE_SetResend"):
        r = cam.MV_GIGE_SetResend(1, 100, 50)
        if r != MV_OK:
            logging.warning("%s: MV_GIGE_SetResend 失败 0x%x", want_ip, r)
        else:
            logging.info("%s: GigE 丢包重传已开启", want_ip)

    # GevSCPD（包间延迟）：4 相机共用链路时避免碰撞
    r = cam.MV_CC_SetIntValue("GevSCPD", gev_scpd)
    if r != MV_OK:
        logging.warning("%s: Set GevSCPD=%s 失败 0x%x（非致命）", want_ip, gev_scpd, r)
    else:
        logging.info("%s: GevSCPD=%s", want_ip, gev_scpd)


def _clear_stale_frames(cam: Any, MV_FRAME_OUT: Any, MV_OK: int, want_ip: str) -> int:
    """启动取流后清除缓冲区中的残留帧（对标 C++ 500ms 清除逻辑）。"""
    cleared = 0
    deadline = time.monotonic() + 0.5
    while time.monotonic() < deadline:
        tmp = MV_FRAME_OUT()
        _zero_frame_out(tmp)
        if cam.MV_CC_GetImageBuffer(tmp, 10) == MV_OK:
            cam.MV_CC_FreeImageBuffer(tmp)
            cleared += 1
        else:
            break
    if cleared > 0:
        logging.info("%s: 已清除 %s 帧残留缓冲", want_ip, cleared)
    return cleared


def _open_cameras_by_ip(
    target_ips: List[str],
    MvCamera: Any,
    MV_CC_DEVICE_INFO: Any,
    MV_CC_DEVICE_INFO_LIST: Any,
    MV_FRAME_OUT: Any,
    MV_GIGE_DEVICE: int,
    MV_USB_DEVICE: int,
    MV_OK: int,
    access_mode: int,
    image_node_num: int,
    trigger_source: int,
    exposure_us: float,
    gev_scpd: int,
) -> List[Tuple[Any, str, Any]]:
    """
    枚举设备，按 GigE 当前 IP 匹配 target_ips（顺序与 target_ips 一致）。
    返回 [(MvCamera 实例, ip 字符串, device_info 拷贝), ...]
    """
    device_list = MV_CC_DEVICE_INFO_LIST()
    _zero_struct(device_list)
    ret = MvCamera.MV_CC_EnumDevices(MV_GIGE_DEVICE | MV_USB_DEVICE, device_list)
    if ret != MV_OK:
        raise RuntimeError(f"MV_CC_EnumDevices 失败: 0x{ret:x}")

    n = int(device_list.nDeviceNum)
    if n == 0:
        raise RuntimeError("未发现 GigE/USB 相机")

    ip_to_devinfo: Dict[str, Any] = {}
    for i in range(n):
        dev = cast(device_list.pDeviceInfo[i], POINTER(MV_CC_DEVICE_INFO)).contents
        gip = _gige_ip_u32(dev, MV_GIGE_DEVICE)
        if gip == 0:
            continue
        ip_str = _ip_u32_to_str(gip)
        ip_to_devinfo[ip_str] = dev

    opened: List[Tuple[Any, str, Any]] = []
    try:
        for want_ip in target_ips:
            if want_ip not in ip_to_devinfo:
                raise RuntimeError(
                    f"未找到 IP={want_ip} 的 GigE 设备。已发现: {sorted(ip_to_devinfo.keys())}"
                )
            info = ip_to_devinfo[want_ip]
            cam = MvCamera()
            ret = cam.MV_CC_CreateHandleWithoutLog(info)
            if ret != MV_OK:
                raise RuntimeError(f"{want_ip}: MV_CC_CreateHandleWithoutLog 0x{ret:x}")
            ret = cam.MV_CC_OpenDevice(int(access_mode), 0)
            if ret != MV_OK:
                cam.MV_CC_DestroyHandle()
                raise RuntimeError(
                    f"{want_ip}: MV_CC_OpenDevice 失败 0x{ret:x}（access_mode={access_mode}）。"
                    f"{_mvs_open_device_hint(ret)}"
                )

            # GigE 传输优化（包大小、重传、包间延迟）
            if int(info.nTLayerType) == int(MV_GIGE_DEVICE):
                _configure_gige_streaming(cam, want_ip, MV_OK, gev_scpd)

            # 硬件触发全套配置
            _configure_hardware_trigger(cam, want_ip, trigger_source, MV_OK)

            if float(exposure_us) > 0:
                ra = cam.MV_CC_SetEnumValue("ExposureAuto", 0)
                if ra != MV_OK:
                    logging.warning("%s: Set ExposureAuto=OFF 失败 0x%x", want_ip, ra)
                rexp = cam.MV_CC_SetFloatValue("ExposureTime", float(exposure_us))
                if rexp != MV_OK:
                    logging.warning(
                        "%s: Set ExposureTime=%s 失败 0x%x（部分型号需先在 MVS 中确认参数名）",
                        want_ip,
                        exposure_us,
                        rexp,
                    )
                else:
                    logging.info("%s: ExposureTime=%s us", want_ip, exposure_us)

            r5 = cam.MV_CC_SetImageNodeNum(int(image_node_num))
            if r5 != MV_OK:
                logging.warning("%s: SetImageNodeNum 失败 0x%x", want_ip, r5)

            r6 = cam.MV_CC_StartGrabbing()
            if r6 != MV_OK:
                cam.MV_CC_CloseDevice()
                cam.MV_CC_DestroyHandle()
                raise RuntimeError(f"{want_ip}: MV_CC_StartGrabbing 0x{r6:x}")

            _clear_stale_frames(cam, MV_FRAME_OUT, MV_OK, want_ip)

            opened.append((cam, want_ip, info))
            logging.info(
                "已打开 %s，access_mode=%s，硬件触发 ON，TriggerSource=%s",
                want_ip,
                access_mode,
                trigger_source,
            )
    except Exception:
        _stop_cameras(opened, MV_OK)
        raise

    return opened


def _persist_frame_files(
    run_root: Path,
    frame_index: int,
    camera_ip: str,
    raw_buf: bytes,
    w: int,
    h: int,
    plen: int,
    pixel_type: int,
    image_format: str,
    jpeg_quality: int,
    jpeg_color_mode: str = "rgb",
) -> List[str]:
    """
    按帧序列落盘：run_root/frame_NNNNNN/<ip_with_underscores>.jpg
    返回相对 run_root 的路径列表（供 meta.media_files）。
    jpeg_color_mode: rgb=去马赛克/三通道 JPEG；gray=与旧版一致（2D 为 L）。
    """
    sub = f"frame_{frame_index:06d}"
    frame_dir = run_root / sub
    frame_dir.mkdir(parents=True, exist_ok=True)
    ip_tag = camera_ip.replace(".", "_")
    rb = raw_buf[:plen] if len(raw_buf) >= plen else raw_buf
    saved: List[str] = []

    if image_format in ("jpg", "both"):
        try:
            from decode_capture_raw import array_to_rgb_u8, raw_to_array
            from PIL import Image

            meta = {"width": w, "height": h, "pixel_type": pixel_type, "frame_len": plen}
            arr = raw_to_array(meta, rb)
            path = frame_dir / f"{ip_tag}.jpg"
            q = max(1, min(95, int(jpeg_quality)))
            if jpeg_color_mode == "rgb":
                rgb = array_to_rgb_u8(arr, int(pixel_type))
                Image.fromarray(rgb, mode="RGB").save(
                    path, quality=q, subsampling=0, optimize=True
                )
            elif arr.ndim == 2:
                Image.fromarray(arr, mode="L").save(
                    path, quality=q, subsampling=0, optimize=True
                )
            elif arr.ndim == 3 and arr.shape[2] == 3:
                Image.fromarray(arr, mode="RGB").save(
                    path, quality=q, subsampling=0, optimize=True
                )
            else:
                raise ValueError(f"无法编码 JPEG，数组形状: {arr.shape}")
            saved.append(f"{sub}/{path.name}")
        except Exception as e:
            logging.warning("%s/%s: JPEG 保存失败，将尝试/仅保存 raw: %s", sub, ip_tag, e)
            if image_format == "jpg":
                raw_path = frame_dir / f"{ip_tag}.raw"
                raw_path.write_bytes(rb)
                saved.append(f"{sub}/{raw_path.name}")

    if image_format in ("raw", "both"):
        raw_path = frame_dir / f"{ip_tag}.raw"
        raw_path.write_bytes(rb)
        rel = f"{sub}/{raw_path.name}"
        if rel not in saved:
            saved.append(rel)

    return saved


def _grab_worker(
    cam_index: int,
    camera_ip: str,
    cam: Any,
    MV_FRAME_OUT: Any,
    MV_OK: int,
    grab_timeout_ms: int,
    trigger_query: RealtimeTriggerQuery,
    exposure_compensation_us: int,
    out_dir: Path,
    stop_event: threading.Event,
    stats: Dict[str, Any],
    meta_fp: Any,
    meta_lock: threading.Lock,
    image_format: str,
    jpeg_quality: int,
    jpeg_color_mode: str,
) -> None:
    frame_counter = 0

    while not stop_event.is_set():
        st = MV_FRAME_OUT()
        _zero_frame_out(st)
        ret = cam.MV_CC_GetImageBuffer(st, int(grab_timeout_ms))
        if ret != MV_OK:
            continue

        try:
            current_trigger = trigger_query.get_current_trigger()
            if current_trigger == 0:
                stats["frames_skipped_no_trigger"] = int(stats.get("frames_skipped_no_trigger", 0)) + 1
                continue

            fi = st.stFrameInfo
            w, h = int(fi.nWidth), int(fi.nHeight)
            plen = int(fi.nFrameLen)
            if plen <= 0 or st.pBufAddr is None:
                logging.warning("%s: 无效帧长度或缓冲区", camera_ip)
                continue

            raw_bytes = string_at(st.pBufAddr, plen)

            final_timestamp = current_trigger + exposure_compensation_us

            pt = int(fi.enPixelType)
            media = _persist_frame_files(
                out_dir,
                frame_counter,
                camera_ip,
                raw_bytes,
                w,
                h,
                plen,
                pt,
                image_format,
                jpeg_quality,
                jpeg_color_mode,
            )

            meta = FrameMeta(
                cam_index=cam_index,
                camera_ip=camera_ip,
                frame_index=frame_counter,
                board_timestamp_us=final_timestamp,
                exposure_compensation_us=exposure_compensation_us,
                sdk_frame_num=int(fi.nFrameNum),
                sdk_host_timestamp=int(fi.nHostTimeStamp),
                sdk_trigger_index=int(fi.nTriggerIndex),
                width=w,
                height=h,
                pixel_type=pt,
                frame_len=plen,
                exposure_us=float(fi.fExposureTime),
                media_files=media,
            )
            line = json.dumps(asdict(meta), ensure_ascii=False) + "\n"
            with meta_lock:
                meta_fp.write(line)
                meta_fp.flush()

            frame_counter += 1
            stats["frames_saved"] = int(stats.get("frames_saved", 0)) + 1
        finally:
            fr = cam.MV_CC_FreeImageBuffer(st)
            if fr != MV_OK:
                logging.error("%s: FreeImageBuffer 0x%x", camera_ip, fr)


def _stop_cameras(opened: List[Tuple[Any, str, Any]], MV_OK: int) -> None:
    for cam, ip, _ in opened:
        r = cam.MV_CC_StopGrabbing()
        if r != MV_OK:
            logging.warning("%s: StopGrabbing 0x%x", ip, r)
        r = cam.MV_CC_CloseDevice()
        if r != MV_OK:
            logging.warning("%s: CloseDevice 0x%x", ip, r)
        r = cam.MV_CC_DestroyHandle()
        if r != MV_OK:
            logging.warning("%s: DestroyHandle 0x%x", ip, r)


def main() -> int:
    parser = argparse.ArgumentParser(description="四路海康 GigE + 同步板硬件触发采集")
    parser.add_argument(
        "--mvimport",
        default=None,
        help="MvImport 目录（含 MvCameraControl_class.py）；默认读 MVS_MVIMPORT_PATH 或常见安装路径",
    )
    parser.add_argument("--sync-ip", default="192.168.18.15", help="同步板 IP")
    parser.add_argument("--sync-port", type=int, default=8888, help="同步板 UDP 端口")
    parser.add_argument(
        "--local-udp-port",
        type=int,
        default=-1,
        help=(
            "本机绑定 UDP 端口以接收同步板下发的 JSON（含触发 f:t）。"
            "-1（默认）表示与 --sync-port 相同；0 表示不绑定（随机源端口，若板卡固定发往本机:8888 则收不到）。"
        ),
    )
    parser.add_argument(
        "--camera-ips",
        default="192.168.18.11,192.168.18.12,192.168.18.13,192.168.18.14",
        help="四台相机 IP，逗号分隔，顺序对应 CAM_1…CAM_4",
    )
    parser.add_argument(
        "--trigger-source",
        type=int,
        default=MV_TRIGGER_SOURCE_LINE0,
        help="TriggerSource 枚举整型，默认 0=Line0（与海康 CameraParams.h 一致）",
    )
    parser.add_argument(
        "--access-mode",
        type=int,
        default=1,
        help=(
            "MV_CC_OpenDevice 访问模式：1=Exclusive(默认), 2=ExclusiveWithSwitch, "
            "3=Control, 4=ControlWithSwitch, 5=ControlSwitchEnable, "
            "6=ControlSwitchEnableWithKey, 7=Monitor。若报 0x80000203 请先关闭占用相机的程序。"
        ),
    )
    parser.add_argument("--output", default="captures", help="输出根目录（其下创建时间戳子目录）")
    parser.add_argument("--grab-timeout-ms", type=int, default=500, help="每帧 GetImageBuffer 超时(ms)")
    parser.add_argument("--image-node-num", type=int, default=1, help="SDK 图像缓存节点数（默认 1，最小化延迟）")
    parser.add_argument(
        "--image-format",
        choices=("jpg", "raw", "both"),
        default="jpg",
        help="落盘格式：jpg（默认，见 --jpeg-color-mode）、raw（原始缓冲）、both",
    )
    parser.add_argument(
        "--jpeg-color-mode",
        choices=("rgb", "gray"),
        default="rgb",
        help="JPEG：rgb=Bayer 去马赛克/Mono 三通道 RGB；gray=2D 存 L（与旧行为一致）",
    )
    parser.add_argument(
        "--jpeg-quality",
        type=int,
        default=92,
        help="JPEG 质量 1–95（仅 image-format 含 jpg 时有效）",
    )
    parser.add_argument(
        "--exposure-us",
        type=float,
        default=30000.0,
        help="曝光时间（微秒），设置前会关闭自动曝光 ExposureAuto；设为 0 表示不修改相机曝光",
    )
    parser.add_argument(
        "--gev-scpd",
        type=int,
        default=8000,
        help="GigE 包间延迟（GevSCPD，GenICam ticks ~8ns/tick）；多相机共用链路时避免碰撞",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )

    camera_ips = [x.strip() for x in args.camera_ips.split(",") if x.strip()]
    if len(camera_ips) != 4:
        logging.error("需要恰好 4 个 camera IP，当前 %s 个", len(camera_ips))
        return 2

    if args.local_udp_port == -1:
        local_bind_port: Optional[int] = int(args.sync_port)
    elif args.local_udp_port <= 0:
        local_bind_port = None
    else:
        local_bind_port = int(args.local_udp_port)

    _prepend_mvimport(args.mvimport)
    try:
        (
            MvCamera,
            MV_CC_DEVICE_INFO,
            MV_CC_DEVICE_INFO_LIST,
            MV_FRAME_OUT,
            MV_GIGE_DEVICE,
            MV_USB_DEVICE,
            MV_OK,
        ) = _load_mvs_modules()
    except Exception as e:
        logging.error(
            "无法加载海康 MVS Python 封装: %s\n"
            "请安装 MVS、配置 DLL 路径，并用 --mvimport 或 MVS_MVIMPORT_PATH 指向 MvImport。",
            e,
        )
        return 1

    run_name = datetime.now().strftime("run_%Y%m%d_%H%M%S")
    out_dir = Path(args.output) / run_name
    out_dir.mkdir(parents=True, exist_ok=True)
    meta_path = out_dir / "meta.jsonl"
    meta_fp = open(meta_path, "a", encoding="utf-8")
    meta_lock = threading.Lock()

    trigger_query = RealtimeTriggerQuery()

    def on_trigger(ev: TriggerEvent) -> None:
        trigger_query.on_trigger_event(ev)

    trig_proc = get_trigger_processor()
    trig_proc.add_callback(on_trigger)

    exposure_compensation_us = int(float(args.exposure_us) / 2.0) if args.exposure_us > 0 else 2500

    stop_event = threading.Event()
    stats: Dict[str, Any] = {
        "frames_saved": 0,
        "frames_skipped_no_trigger": 0,
    }

    threads: List[threading.Thread] = []
    opened: List[Tuple[Any, str, Any]] = []
    sync: Optional[Synchronizer] = None
    return_code = 0

    try:
        sync = Synchronizer()
        # 与同步板时间同步、触发时间戳：仅网口 UDP（NetManager）。不使用串口 UsbManager。
        sync.set_net_link(args.sync_ip, int(args.sync_port), local_bind_port=local_bind_port)
        sync.start()
        logging.info(
            "时间/触发同步通道: 网口 UDP（infinite_sense_core NetManager），未使用串口；相机取流为海康 GigE SDK"
        )
        if local_bind_port:
            logging.info(
                "同步板 %s:%s；本机已绑定 UDP 0.0.0.0:%s 接收下行",
                args.sync_ip,
                args.sync_port,
                local_bind_port,
            )
        else:
            logging.info(
                "同步板 %s:%s；本机未绑定固定端口（随机源端口），若收不到触发请使用默认 --local-udp-port",
                args.sync_ip,
                args.sync_port,
            )

        opened = _open_cameras_by_ip(
            camera_ips,
            MvCamera,
            MV_CC_DEVICE_INFO,
            MV_CC_DEVICE_INFO_LIST,
            MV_FRAME_OUT,
            MV_GIGE_DEVICE,
            MV_USB_DEVICE,
            MV_OK,
            args.access_mode,
            args.image_node_num,
            args.trigger_source,
            float(args.exposure_us),
            args.gev_scpd,
        )

        for idx, (cam, ip, _info) in enumerate(opened):
            t = threading.Thread(
                target=_grab_worker,
                name=f"grab_{ip}",
                args=(
                    idx,
                    ip,
                    cam,
                    MV_FRAME_OUT,
                    MV_OK,
                    args.grab_timeout_ms,
                    trigger_query,
                    exposure_compensation_us,
                    out_dir,
                    stop_event,
                    stats,
                    meta_fp,
                    meta_lock,
                    args.image_format,
                    args.jpeg_quality,
                    args.jpeg_color_mode,
                ),
                daemon=True,
            )
            threads.append(t)
            t.start()

        logging.info(
            "四路取流已启动，输出目录: %s（每帧目录 frame_NNNNNN/ 下四路 <IP>.jpg）",
            out_dir.resolve(),
        )
        logging.info("按 Ctrl+C 停止…")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        logging.info("正在停止…")
    except Exception as e:
        logging.exception("运行异常: %s", e)
        return_code = 1
    finally:
        stop_event.set()
        for t in threads:
            t.join(timeout=5.0)
        _stop_cameras(opened, MV_OK)
        if sync is not None:
            try:
                sync.stop()
            except Exception as e:
                logging.warning("Synchronizer.stop: %s", e)
        meta_fp.close()
        try:
            trig_proc.remove_callback(on_trigger)
        except ValueError:
            pass

        summary = {
            "camera_ips": camera_ips,
            "sync_board": f"{args.sync_ip}:{args.sync_port}",
            "sync_transport": "udp_net_manager",
            "sync_mode": "realtime_trigger_query",
            "sync_note": "全局最新触发时间戳（对标 C++ RealtimeTriggerQuery）；"
                         "时间/触发同步仅网口 infinite_sense_core.NetManager；相机取流为海康 GigE SDK",
            "exposure_compensation_us": exposure_compensation_us,
            "frames_saved": stats.get("frames_saved", 0),
            "frames_skipped_no_trigger": stats.get("frames_skipped_no_trigger", 0),
            "trigger_accepted": trigger_query.trigger_count,
            "trigger_rejected": trigger_query.rejected_count,
        }
        (out_dir / "summary.json").write_text(
            json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        logging.info(
            "已保存 summary.json；帧=%s 无触发跳过=%s 触发接受/拒绝=%s/%s",
            summary["frames_saved"],
            summary["frames_skipped_no_trigger"],
            summary["trigger_accepted"],
            summary["trigger_rejected"],
        )

    return return_code


if __name__ == "__main__":
    raise SystemExit(main())
