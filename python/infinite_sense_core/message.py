import os
import threading

import zmq

class Messenger:
    _instance = None

    def __init__(self, endpoint=None):
        if endpoint is None:
            endpoint = os.environ.get("INFINITESENSE_ZMQ_ENDPOINT", "tcp://127.0.0.1:4565")
        self.endpoint = endpoint
        self.sub_threads = []
        self.lock = threading.Lock()
        self.context = None
        self.publisher = None
        self._enabled = False

        ctx = zmq.Context()
        pub = ctx.socket(zmq.PUB)
        try:
            pub.bind(self.endpoint)
            print(f"[INFO] Link Net: {self.endpoint}")
            self.context = ctx
            self.publisher = pub
            self._enabled = True
        except zmq.ZMQError as e:
            print(
                f"[ERROR] Net initialization error: {e}\n"
                f"      （本机 ZMQ 发布端口不可用，已禁用 Messenger；UDP 同步/触发仍正常。"
                f" 可关闭占用 {endpoint} 的进程或换端口后重启。）"
            )
            try:
                pub.close(linger=0)
            except Exception:
                pass
            try:
                ctx.term()
            except Exception:
                pass

        Messenger._instance = self

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = Messenger()
        return cls._instance

    def cleanup(self):
        try:
            if self.publisher is not None:
                self.publisher.close(linger=0)
                self.publisher = None
            if self.context is not None:
                self.context.term()
                self.context = None
            self._enabled = False
            for thread in self.sub_threads:
                if thread.is_alive():
                    thread.join(timeout=0.5)
            print("[INFO] Messenger clean up successful")
        except Exception:
            print("[ERROR] Messenger clean up error")

    def pub(self, topic: str, metadata: str):
        if not self._enabled or self.publisher is None:
            return
        try:
            with self.lock:
                self.publisher.send_string(topic, zmq.SNDMORE)
                self.publisher.send_string(metadata, zmq.DONTWAIT)
        except zmq.ZMQError as e:
            print(f"[ERROR] Publish error: {e}")

    @classmethod
    def publish(cls, topic: str, metadata: str):
        """与 get_instance().pub 等价的类方法，供模块级调用。"""
        cls.get_instance().pub(topic, metadata)

    def sub(self, topic: str, callback):
        if not self._enabled or self.context is None:
            print(f"[WARN] Messenger 未启用，忽略订阅 [{topic}]")
            return

        def run():
            try:
                subscriber = self.context.socket(zmq.SUB)
                subscriber.connect(self.endpoint)
                subscriber.setsockopt_string(zmq.SUBSCRIBE, topic)
                while True:
                    topic_msg = subscriber.recv_string()
                    data_msg = subscriber.recv_string()
                    if topic_msg != topic:
                        continue
                    callback(data_msg.encode(), len(data_msg))
            except zmq.ZMQError as e:
                print(f"[ERROR] Exception in Sub thread for topic [{topic}]: {e}")

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.sub_threads.append(thread)

