"""
与同步板之间的 **网口 UDP** 通信：PTP 时间同步 JSON、触发/IMU/GPS 等下行解析。
时间同步若要求「仅网口」时，应使用本模块的 NetManager，勿改用 usb.UsbManager。
"""
import json
import socket
import struct
import threading
import time

from .data import process_trigger_data, process_imu_data, process_gps_data, process_log_data
from .times import precise_sleep
from .ptp import Ptp

class NetManager:
    def __init__(self, target_ip: str, port: int, local_bind_port: int | None = None):
        self.target_ip = target_ip
        self.port = port
        self.started = False

        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        # 若同步板向「上位机 IP:固定端口」推送（常见与板端服务端口同为 8888），必须在此端口上 bind，否则 OS 使用随机源端口收不到包。
        if local_bind_port is not None and int(local_bind_port) > 0:
            try:
                self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            except OSError:
                pass
            self.sock.bind(("0.0.0.0", int(local_bind_port)))

        curr_time = int(time.time() * 1_000_000)
        self.sock.sendto(struct.pack("<Q", curr_time), (self.target_ip, self.port))

        self.ptp = Ptp()
        self.ptp.set_net_ptr(self.sock, self.target_ip, self.port)

        self.rx_thread = None
        self.tx_thread = None

    def start(self):
        if self.started:
            return
        self.started = True
        self.rx_thread = threading.Thread(target=self.receive, daemon=True)
        self.tx_thread = threading.Thread(target=self.timestamp_synchronization, daemon=True)
        self.rx_thread.start()
        self.tx_thread.start()
        print("[NetManager] Started")

    def stop(self):
        if not self.started:
            return
        self.started = False
        print("[NetManager] Stopped")

    def receive(self):
        while self.started:
            try:
                data, addr = self.sock.recvfrom(65536)
            except BlockingIOError:
                precise_sleep(0.001)
                continue
            except ConnectionResetError:
                # Windows: UDP 收到 ICMP 端口不可达等时，recvfrom 可能抛 WinError 10054
                precise_sleep(0.001)
                continue
            except OSError as e:
                if getattr(e, "winerror", None) == 10054:
                    precise_sleep(0.001)
                    continue
                raise

            try:
                recv_data = data.decode("utf-8")
            except UnicodeDecodeError as e:
                print(f"[WARN] UDP 非 UTF-8 文本: {e}")
                continue
            if not recv_data.strip():
                continue
            # 单包内可能有多行 JSON（以 \\n 分隔）
            for line in recv_data.split("\n"):
                line = line.strip()
                if not line:
                    continue
                try:
                    json_data = json.loads(line)
                except json.JSONDecodeError as e:
                    print(f"[WARN] JSON parse error: {e}")
                    continue
                self.ptp.receive_ptp_data(json_data)
                process_trigger_data(json_data)
                process_imu_data(json_data)
                process_gps_data(json_data)
                process_log_data(json_data)

    def timestamp_synchronization(self):
        while self.started:
            try:
                self.ptp.send_ptp_data()
                precise_sleep(0.01)
            except Exception as e:
                print(f"[ERROR] Timestamp sync error: {e}")


if __name__ == "__main__":
    nm = NetManager("192.168.1.188", 8888)
    nm.start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        nm.stop()
