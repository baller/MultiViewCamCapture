"""
Dual-camera video recording (MJPG / per-frame compression).

Full sensor FOV captured, SDK color-converted; by default **no resize**
(2448x2048). Optional --size N scales to NxN before encode. Acquisition
runs in this thread; MJPG write runs in a dedicated writer thread.

Usage:
    python capture_data.py --session mydata
    python capture_data.py --session mydata --duration 30
    python capture_data.py --session mydata --exposure 10000
    python capture_data.py --session mydata --size 1024   # downscale
    python capture_data.py --profile
"""

import argparse
import os
import json
import time
import threading
import queue
import cv2
import numpy as np

from utils import load_config, ensure_dirs, get_camera_stream_params
from camera_manager import DualCameraManager

SENSOR_W, SENSOR_H = 2448, 2048


class VideoRecorder(threading.Thread):
    """Grab BGR frames; optional resize; MJPG write in a writer thread."""

    def __init__(self, camera, video_path, fps, out_w: int, out_h: int,
                 encode_queue_size=10, profile=False):
        super().__init__(daemon=True)
        self.camera = camera
        self.video_path = video_path
        self.fps = fps
        self._out_w = int(out_w)
        self._out_h = int(out_h)
        self._no_resize = (self._out_w == SENSOR_W and self._out_h == SENSOR_H)
        self._encode_queue_size = encode_queue_size
        self._profile = profile

        self._recording = threading.Event()
        self._quit = threading.Event()

        self.frame_count = 0
        self.timestamps = []

        self._bgr_buf = np.empty((SENSOR_H, SENSOR_W, 3), dtype=np.uint8)
        self._preview = None
        self._preview_lock = threading.Lock()
        self._cnt = 0

        self._encode_queue = queue.Queue(maxsize=encode_queue_size)

        self._prof_grab = 0.0
        self._prof_resize = 0.0
        self._prof_n = 0
        self._prof_write = 0.0
        self._prof_write_n = 0
        self._prof_lock = threading.Lock()

    def _writer_loop(self):
        fourcc = cv2.VideoWriter_fourcc(*"MJPG")
        sz = (self._out_w, self._out_h)
        writer = cv2.VideoWriter(self.video_path, fourcc, self.fps, sz)
        if not writer.isOpened():
            print(f"[{self.camera.name}] ERROR: VideoWriter failed")
            return

        try:
            while True:
                item = self._encode_queue.get()
                if item is None:
                    break
                frame, info = item
                t0 = time.perf_counter()
                writer.write(frame)
                tw = time.perf_counter() - t0
                if self._profile:
                    with self._prof_lock:
                        self._prof_write += tw
                        self._prof_write_n += 1
                        if self._prof_write_n >= 100:
                            wavg = self._prof_write / 100.0 * 1000.0
                            print(
                                f"[{self.camera.name}] profile write(100f): "
                                f"avg {wavg:.2f} ms/frame"
                            )
                            self._prof_write = 0.0
                            self._prof_write_n = 0

                self.timestamps.append({
                    "frame_id": self.frame_count,
                    "timestamp_ms": int(time.time() * 1000),
                    "host_timestamp": info.get("host_timestamp"),
                    "frame_num": info.get("frame_num"),
                })
                self.frame_count += 1
        finally:
            writer.release()

    def run(self):
        w = threading.Thread(target=self._writer_loop, daemon=True)
        w.start()

        sz = (self._out_w, self._out_h)
        try:
            while not self._quit.is_set():
                t0 = time.perf_counter()
                info = self.camera.grab_frame_into(self._bgr_buf, timeout_ms=500)
                t1 = time.perf_counter()
                if info is None:
                    continue

                if self._no_resize:
                    out_frame = self._bgr_buf.copy()
                    t2 = time.perf_counter()
                else:
                    out_frame = cv2.resize(
                        self._bgr_buf, sz, interpolation=cv2.INTER_AREA
                    )
                    t2 = time.perf_counter()

                if self._profile:
                    with self._prof_lock:
                        self._prof_grab += t1 - t0
                        self._prof_resize += t2 - t1
                        self._prof_n += 1
                        if self._prof_n >= 100:
                            gavg = self._prof_grab / 100.0 * 1000.0
                            ravg = self._prof_resize / 100.0 * 1000.0
                            label = "copy" if self._no_resize else "resize"
                            print(
                                f"[{self.camera.name}] profile capture(100f): "
                                f"grab avg {gavg:.2f} ms, {label} avg {ravg:.2f} ms"
                            )
                            self._prof_grab = 0.0
                            self._prof_resize = 0.0
                            self._prof_n = 0

                if self._recording.is_set():
                    self._encode_queue.put((out_frame, info))

                self._cnt += 1
                if self._cnt % 5 == 0:
                    with self._preview_lock:
                        self._preview = out_frame.copy()
        finally:
            self._encode_queue.put(None)
            w.join(timeout=60.0)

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
    parser.add_argument("--fps", type=float, default=24.0,
                        help="Target acquisition frame rate (default 24, near GigE limit for 5MP)")
    parser.add_argument("--duration", type=float, default=0,
                        help="Auto-stop after N seconds (0=manual)")
    parser.add_argument("--exposure", type=float, default=0,
                        help="Override exposure (us). 0=use config")
    parser.add_argument(
        "--size",
        type=int,
        default=0,
        help="0 = full sensor, no resize (default); else square NxN e.g. 1024",
    )
    parser.add_argument("--profile", action="store_true",
                        help="Print per-stage timing every 100 frames (grab/resize/write)")
    args = parser.parse_args()

    cfg = load_config(args.config)
    cam_cfg = cfg["cameras"]
    cap_cfg = cfg.get("capture") or {}
    exposure = args.exposure if args.exposure > 0 else cfg["camera_params"]["exposure_time"]
    session_name = args.session or time.strftime("%Y%m%d_%H%M%S")
    base_dir = os.path.join(cap_cfg.get("output_dir", "captured_data"), session_name)
    ensure_dirs(base_dir)

    gev_scpd, image_node_num = get_camera_stream_params(cfg)
    encode_queue_size = int(cap_cfg.get("encode_queue_size", 10))

    cam0_vid = os.path.join(base_dir, "cam0.avi")
    cam1_vid = os.path.join(base_dir, "cam1.avi")

    manager = DualCameraManager(
        cam0_sn=cam_cfg["cam0"]["serial_number"],
        cam1_sn=cam_cfg["cam1"]["serial_number"],
        exposure_time=exposure,
        gain=cfg["camera_params"]["gain"],
        gev_scpd=gev_scpd,
        image_node_num=image_node_num,
    )

    with manager:
        manager.cam0.reset_roi()
        manager.cam1.reset_roi()

        manager.cam0.set_frame_rate(args.fps)
        manager.cam1.set_frame_rate(args.fps)
        manager.start_continuous()

        test_img, _ = manager.cam0.grab_frame(2000)
        if test_img is None:
            print("ERROR: cannot grab test frame")
            return
        sh, sw = test_img.shape[:2]
        if args.size <= 0:
            out_w, out_h = sw, sh
            size_msg = f"full {out_w}x{out_h} (no resize)"
        else:
            out_w = out_h = args.size
            size_msg = f"resize to {out_w}x{out_h}"
        print(f"Sensor: {sw}x{sh} -> {size_msg}")

        rec0 = VideoRecorder(
            manager.cam0, cam0_vid, args.fps, out_w, out_h,
            encode_queue_size=encode_queue_size, profile=args.profile,
        )
        rec1 = VideoRecorder(
            manager.cam1, cam1_vid, args.fps, out_w, out_h,
            encode_queue_size=encode_queue_size, profile=args.profile,
        )
        rec0.start()
        rec1.start()
        time.sleep(0.3)

        print(f"\n=== MJPG Recording ===")
        print(f"Session:  {session_name}")
        print(f"Output:   {base_dir}")
        print(f"FPS:      {args.fps}  |  Exposure: {exposure}us")
        print(f"Size:     {out_w}x{out_h}")
        print(f"GigE:     GevSCPD={gev_scpd}, ImageNodeNum={image_node_num}, "
              f"encode_queue={encode_queue_size}")
        if args.duration > 0:
            print(f"Duration: {args.duration}s (auto-stop)")
        if args.profile:
            print("Profile:  ON (timing logs every 100 frames per stage)")
        print(f"\nSPACE=start/stop | Q=quit\n")

        recording = False
        start_time = None
        fps_timer = time.time()
        prev_count0 = 0
        prev_count1 = 0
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
                dc0 = rec0.frame_count - prev_count0
                dc1 = rec1.frame_count - prev_count1
                prev_count0 = rec0.frame_count
                prev_count1 = rec1.frame_count
                fps_timer = now
                if recording and dt > 0:
                    actual_fps = min(dc0, dc1) / dt

            p0 = rec0.get_preview()
            p1 = rec1.get_preview()
            if p0 is not None and p1 is not None:
                state = "REC" if recording else "READY"
                status = f"[{state}] F:{rec0.frame_count}/{rec1.frame_count}"
                if recording and actual_fps > 0:
                    status += f" | ~{actual_fps:.1f}fps(min)"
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
                    prev_count0 = rec0.frame_count
                    prev_count1 = rec1.frame_count
                    fps_timer = time.time()
                    actual_fps = 0.0
                    print("  [REC START]")
                else:
                    rec0.stop_recording()
                    rec1.stop_recording()
                    recording = False
                    elapsed = time.time() - start_time if start_time else 0
                    n0, n1 = rec0.frame_count, rec1.frame_count
                    nmin = min(n0, n1)
                    fps_pair = nmin / elapsed if elapsed > 0 else 0
                    fps_avg = (n0 + n1) / (2.0 * elapsed) if elapsed > 0 else 0
                    print(
                        f"  [REC STOP] {elapsed:.1f}s, pair~{fps_pair:.1f}fps "
                        f"(avg/eye {fps_avg:.1f}), cam0={n0} cam1={n1}"
                    )

        if recording:
            rec0.stop_recording()
            rec1.stop_recording()
        rec0.shutdown()
        rec1.shutdown()
        rec0.join(timeout=5)
        rec1.join(timeout=5)

    cv2.destroyAllWindows()

    scale_x = out_w / SENSOR_W
    scale_y = out_h / SENSOR_H

    metadata = {
        "session": session_name,
        "cameras": cfg["cameras"],
        "camera_params": {**cfg["camera_params"], "exposure_time": exposure},
        "format": "avi_mjpg",
        "sensor_full_size": [SENSOR_W, SENSOR_H],
        "output_size": [out_w, out_h],
        "scale_x": scale_x,
        "scale_y": scale_y,
        "target_fps": args.fps,
        "gev_scpd": gev_scpd,
        "image_node_num": image_node_num,
        "encode_queue_size": encode_queue_size,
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

    sz0 = os.path.getsize(cam0_vid) / 1024 / 1024 if os.path.isfile(cam0_vid) else 0
    sz1 = os.path.getsize(cam1_vid) / 1024 / 1024 if os.path.isfile(cam1_vid) else 0

    print(f"\n=== Recording Complete ===")
    print(f"cam0: {rec0.frame_count} frames, {sz0:.1f}MB -> {cam0_vid}")
    print(f"cam1: {rec1.frame_count} frames, {sz1:.1f}MB -> {cam1_vid}")
    print(f"Metadata: {meta_path}")
    print(f"\nNext: python export_gps_plus.py --session {session_name}")


if __name__ == "__main__":
    main()
