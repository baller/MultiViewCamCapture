"""快速测试: 枚举相机、连接、抓取一帧并保存。"""
import sys
import os
import cv2

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from camera_manager import DualCameraManager
from utils import load_config, ensure_dirs, get_camera_stream_params

cfg = load_config("config.yaml")
cam_cfg = cfg["cameras"]

print("=" * 50)
print("Multi-View Capture System - Camera Test")
print("=" * 50)

gev_scpd, image_node_num = get_camera_stream_params(cfg)
manager = DualCameraManager(
    cam0_sn=cam_cfg["cam0"]["serial_number"],
    cam1_sn=cam_cfg["cam1"]["serial_number"],
    exposure_time=cfg["camera_params"]["exposure_time"],
    gain=cfg["camera_params"]["gain"],
    gev_scpd=gev_scpd,
    image_node_num=image_node_num,
)

try:
    manager.open()
    print("[OK] Both cameras connected")

    manager.start_software_trigger()
    print("[OK] Software trigger mode set")

    img0, info0, img1, info1 = manager.trigger_and_grab(timeout_ms=3000)

    ensure_dirs("test_output")
    if img0 is not None:
        cv2.imwrite("test_output/cam0_test.png", img0)
        print(f"[OK] cam0 grab OK: {info0['width']}x{info0['height']}, "
              f"frame={info0['frame_num']}")
    else:
        print("[FAIL] cam0 grab failed")

    if img1 is not None:
        cv2.imwrite("test_output/cam1_test.png", img1)
        print(f"[OK] cam1 grab OK: {info1['width']}x{info1['height']}, "
              f"frame={info1['frame_num']}")
    else:
        print("[FAIL] cam1 grab failed")

    if img0 is not None and img1 is not None:
        print("\nAll tests passed! Camera system ready.")
    else:
        print("\nSome tests failed, check camera connection.")

except Exception as e:
    err_msg = str(e)
    print(f"[ERROR] {err_msg}")
    if "0x80000203" in err_msg:
        print("[HINT] Error 0x80000203 = Access Denied.")
        print("       Please close MVS client software first, then retry.")
    elif "0x80000204" in err_msg:
        print("[HINT] Error 0x80000204 = Device busy or network disconnected.")
finally:
    manager.close()
    print("Cameras closed.")
