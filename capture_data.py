"""
Dual-camera video recording (MJPG / per-frame compression).

Full sensor FOV (2448x2048) captured, SDK color-converted, resized to
1024x1024, and written to AVI (MJPG) in a dedicated thread per camera.

Usage:
    python capture_data.py --session mydata
    python capture_data.py --session mydata --duration 30
    python capture_data.py --session mydata --exposure 10000
    python capture_data.py --session mydata --size 1024
"""

import argparse
import os
import json
import time
import threading
import cv2
import numpy as np

from utils import load_config, ensure_dirs
from camera_manager import DualCameraManager

SENSOR_W, SENSOR_H = 2448, 2048


class VideoRecorder(threading.Thread):
    """Grab full-sensor BGR frames, resize, write to AVI (MJPG)."""

    def __init__(self, camera, video_path, fps, out_size=1024):
        super().__init__(daemon=True)
        self.camera = camera
        self.video_path = video_path
        self.fps = fps
        self.out_size = out_size

        self._recording = threading.Event()
        self._quit = threading.Event()

        self.frame_count = 0
        self.timestamps = []

        self._bgr_buf = np.empty((SENSOR_H, SENSOR_W, 3), dtype=np.uint8)
        self._preview = None
        self._preview_lock = threading.Lock()
        self._cnt = 0

    def run(self):
        fourcc = cv2.VideoWriter_fourcc(*"MJPG")
        sz = (self.out_size, self.out_size)
        writer = cv2.VideoWriter(self.video_path, fourcc, self.fps, sz)
        if not writer.isOpened():
            print(f"[{self.camera.name}] ERROR: VideoWriter failed")
            return

        try:
            while not self._quit.is_set():
                info = self.camera.grab_frame_into(self._bgr_buf, timeout_ms=500)
                if info is None:
                    continue

                resized = cv2.resize(self._bgr_buf, sz, interpolation=cv2.INTER_AREA)

                if self._recording.is_set():
                    writer.write(resized)
                    self.timestamps.append({
                        "frame_id": self.frame_count,
                        "timestamp_ms": int(time.time() * 1000),
                        "host_timestamp": info.get("host_timestamp"),
                        "frame_num": info.get("frame_num"),
                    })
                    self.frame_count += 1

                self._cnt += 1
                if self._cnt % 5 == 0:
                    with self._preview_lock:
                        self._preview = resized.copy()
        finally:
            writer.release()

    def get_preview(self):
        with self._preview_lock:
            return self._preview

    def start_recording(self):
        self._recording.set()

    def stop_recording(self):
        self._recording.clear()

    def shutdown(self):
        self._quit.set()


def main():
    parser = argparse.ArgumentParser(description="Dual-camera MJPG recording")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--session", default=None)
    parser.add_argument("--fps", type=float, default=20)
    parser.add_argument("--duration", type=float, default=0,
                        help="Auto-stop after N seconds (0=manual)")
    parser.add_argument("--exposure", type=float, default=0,
                        help="Override exposure (us). 0=use config")
    parser.add_argument("--size", type=int, default=1024,
                        help="Output square size (default 1024)")
    args = parser.parse_args()

    cfg = load_config(args.config)
    cam_cfg = cfg["cameras"]
    exposure = args.exposure if args.exposure > 0 else cfg["camera_params"]["exposure_time"]
    session_name = args.session or time.strftime("%Y%m%d_%H%M%S")
    base_dir = os.path.join(cfg["capture"]["output_dir"], session_name)
    ensure_dirs(base_dir)

    cam0_vid = os.path.join(base_dir, "cam0.avi")
    cam1_vid = os.path.join(base_dir, "cam1.avi")

    manager = DualCameraManager(
        cam0_sn=cam_cfg["cam0"]["serial_number"],
        cam1_sn=cam_cfg["cam1"]["serial_number"],
        exposure_time=exposure,
        gain=cfg["camera_params"]["gain"],
    )

    with manager:
        # Reset to full sensor (undo any previous ROI)
        manager.cam0.reset_roi()
        manager.cam1.reset_roi()

        manager.cam0.set_frame_rate(args.fps)
        manager.cam1.set_frame_rate(args.fps)
        manager.start_continuous()

        # Verify sensor grab works
        test_img, _ = manager.cam0.grab_frame(2000)
        if test_img is None:
            print("ERROR: cannot grab test frame")
            return
        sh, sw = test_img.shape[:2]
        print(f"Sensor: {sw}x{sh} -> resize to {args.size}x{args.size}")

        rec0 = VideoRecorder(manager.cam0, cam0_vid, args.fps, args.size)
        rec1 = VideoRecorder(manager.cam1, cam1_vid, args.fps, args.size)
        rec0.start()
        rec1.start()
        time.sleep(0.3)

        print(f"\n=== MJPG Recording ===")
        print(f"Session:  {session_name}")
        print(f"Output:   {base_dir}")
        print(f"FPS:      {args.fps}  |  Exposure: {exposure}us")
        print(f"Size:     {args.size}x{args.size}")
        if args.duration > 0:
            print(f"Duration: {args.duration}s (auto-stop)")
        print(f"\nSPACE=start/stop | Q=quit\n")

        recording = False
        start_time = None
        fps_timer = time.time()
        prev_count0 = 0
        actual_fps = 0.0

        while True:
            if recording and args.duration > 0 and start_time:
                if time.time() - start_time >= args.duration:
                    rec0.stop_recording()
                    rec1.stop_recording()
                    recording = False
                    elapsed = time.time() - start_time
                    print(f"\n  Auto-stopped: {elapsed:.1f}s, "
                          f"cam0={rec0.frame_count} cam1={rec1.frame_count}")

            now = time.time()
            dt = now - fps_timer
            if dt >= 1.0:
                actual_fps = (rec0.frame_count - prev_count0) / dt
                prev_count0 = rec0.frame_count
                fps_timer = now

            p0 = rec0.get_preview()
            p1 = rec1.get_preview()
            if p0 is not None and p1 is not None:
                state = "REC" if recording else "READY"
                status = f"[{state}] F:{rec0.frame_count}/{rec1.frame_count}"
                if actual_fps > 0:
                    status += f" | {actual_fps:.1f}fps"
                color = (0, 0, 255) if recording else (0, 200, 200)
                s0 = cv2.resize(p0, (384, 384))
                s1 = cv2.resize(p1, (384, 384))
                comb = np.hstack([s0, s1])
                cv2.putText(comb, status, (10, 25),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
                cv2.imshow("Recording", comb)

            key = cv2.waitKey(50) & 0xFF
            if key == ord('q'):
                break
            elif key == ord(' '):
                if not recording:
                    rec0.start_recording()
                    rec1.start_recording()
                    recording = True
                    start_time = time.time()
                    print("  [REC START]")
                else:
                    rec0.stop_recording()
                    rec1.stop_recording()
                    recording = False
                    elapsed = time.time() - start_time if start_time else 0
                    fps_actual = rec0.frame_count / elapsed if elapsed > 0 else 0
                    print(f"  [REC STOP] {elapsed:.1f}s, {fps_actual:.1f}fps, "
                          f"cam0={rec0.frame_count} cam1={rec1.frame_count}")

        if recording:
            rec0.stop_recording()
            rec1.stop_recording()
        rec0.shutdown()
        rec1.shutdown()
        rec0.join(timeout=5)
        rec1.join(timeout=5)

    cv2.destroyAllWindows()

    scale_x = args.size / SENSOR_W
    scale_y = args.size / SENSOR_H

    metadata = {
        "session": session_name,
        "cameras": cfg["cameras"],
        "camera_params": {**cfg["camera_params"], "exposure_time": exposure},
        "format": "avi_mjpg",
        "sensor_full_size": [SENSOR_W, SENSOR_H],
        "output_size": [args.size, args.size],
        "scale_x": scale_x,
        "scale_y": scale_y,
        "target_fps": args.fps,
        "total_frames_cam0": rec0.frame_count,
        "total_frames_cam1": rec1.frame_count,
        "cam0_video": "cam0.avi",
        "cam1_video": "cam1.avi",
        "cam0_timestamps": rec0.timestamps,
        "cam1_timestamps": rec1.timestamps,
    }

    meta_path = os.path.join(base_dir, "metadata.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2, ensure_ascii=False)

    sz0 = os.path.getsize(cam0_vid) / 1024 / 1024
    sz1 = os.path.getsize(cam1_vid) / 1024 / 1024

    print(f"\n=== Recording Complete ===")
    print(f"cam0: {rec0.frame_count} frames, {sz0:.1f}MB -> {cam0_vid}")
    print(f"cam1: {rec1.frame_count} frames, {sz1:.1f}MB -> {cam1_vid}")
    print(f"Metadata: {meta_path}")
    print(f"\nNext: python export_gps_plus.py --session {session_name}")


if __name__ == "__main__":
    main()
