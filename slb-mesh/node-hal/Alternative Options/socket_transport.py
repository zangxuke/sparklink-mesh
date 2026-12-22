"""Socket 备选链路：可靠传输完整 Service Indication 帧。"""

from __future__ import annotations

import queue
import socket
import struct
import threading
from typing import List, Optional


MAX_FRAME_SIZE = 4096
HEADER = struct.Struct("!I")


class SocketFrameSender:
    """带自动重连的异步 TCP 帧发送器，不阻塞 Tk 界面线程。"""

    def __init__(self, host: str, port: int, reconnect_interval: float = 1.0):
        self.host = host
        self.port = port
        self.reconnect_interval = reconnect_interval
        self.connected = False
        self.last_error = ""
        self.sent_frames = 0
        self._queue: queue.Queue[bytes] = queue.Queue(maxsize=8)
        self._stop = threading.Event()
        self._socket: Optional[socket.socket] = None
        self._thread = threading.Thread(target=self._run, daemon=True,
                                        name=f"socket-sender-{host}:{port}")
        self._thread.start()

    def send(self, frame: bytes) -> None:
        if not frame or len(frame) > MAX_FRAME_SIZE:
            raise ValueError("invalid frame size")
        try:
            self._queue.put_nowait(bytes(frame))
        except queue.Full:
            # 界面永不等待网络：丢弃最旧状态，仅保留最新运行信息。
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            self._queue.put_nowait(bytes(frame))

    def _connect(self) -> bool:
        try:
            sock = socket.create_connection((self.host, self.port), timeout=1.0)
            sock.settimeout(2.0)
            self._socket = sock
            self.connected = True
            self.last_error = ""
            return True
        except OSError as exc:
            self.connected = False
            self.last_error = str(exc)
            return False

    def _disconnect(self) -> None:
        self.connected = False
        sock, self._socket = self._socket, None
        if sock:
            try:
                sock.close()
            except OSError:
                pass

    def _run(self) -> None:
        pending = None
        while not self._stop.is_set():
            if not self.connected and not self._connect():
                self._stop.wait(self.reconnect_interval)
                continue
            if pending is None:
                try:
                    pending = self._queue.get(timeout=0.2)
                except queue.Empty:
                    continue
            try:
                self._socket.sendall(HEADER.pack(len(pending)) + pending)
                self.sent_frames += 1
                pending = None
            except OSError as exc:
                self.last_error = str(exc)
                self._disconnect()
        self._disconnect()

    def close(self) -> None:
        self._stop.set()
        self._disconnect()
        self._thread.join(timeout=2.0)


class SocketFrameServer:
    """支持多个 T 节点并发连接的 TCP 帧服务端。"""

    def __init__(self, host: str, port: int):
        self.host = host
        self.frames: queue.Queue[bytes] = queue.Queue(maxsize=512)
        self.last_error = ""
        self._stop = threading.Event()
        self._clients = set()
        self._clients_lock = threading.Lock()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind((host, port))
        self.port = self._socket.getsockname()[1]
        self._socket.listen(8)
        self._socket.settimeout(0.5)
        self._thread = threading.Thread(target=self._accept_loop, daemon=True,
                                        name=f"socket-server-{host}:{self.port}")
        self._thread.start()

    @property
    def client_count(self) -> int:
        with self._clients_lock:
            return len(self._clients)

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                client, _address = self._socket.accept()
                client.settimeout(1.0)
                with self._clients_lock:
                    self._clients.add(client)
                threading.Thread(target=self._client_loop, args=(client,),
                                 daemon=True, name="socket-frame-client").start()
            except socket.timeout:
                continue
            except OSError as exc:
                if not self._stop.is_set():
                    self.last_error = str(exc)

    @staticmethod
    def _recv_exact(client: socket.socket, size: int,
                    stop: threading.Event) -> Optional[bytes]:
        chunks = bytearray()
        while len(chunks) < size and not stop.is_set():
            try:
                data = client.recv(size - len(chunks))
            except socket.timeout:
                continue
            if not data:
                return None
            chunks.extend(data)
        return bytes(chunks) if len(chunks) == size else None

    def _client_loop(self, client: socket.socket) -> None:
        try:
            while not self._stop.is_set():
                header = self._recv_exact(client, HEADER.size, self._stop)
                if header is None:
                    break
                size = HEADER.unpack(header)[0]
                if size <= 0 or size > MAX_FRAME_SIZE:
                    raise ValueError(f"invalid socket frame length: {size}")
                frame = self._recv_exact(client, size, self._stop)
                if frame is None:
                    break
                try:
                    self.frames.put_nowait(frame)
                except queue.Full:
                    try:
                        self.frames.get_nowait()
                    except queue.Empty:
                        pass
                    self.frames.put_nowait(frame)
        except (OSError, ValueError) as exc:
            self.last_error = str(exc)
        finally:
            with self._clients_lock:
                self._clients.discard(client)
            try:
                client.close()
            except OSError:
                pass

    def drain(self, limit: int = 100) -> List[bytes]:
        result = []
        for _ in range(limit):
            try:
                result.append(self.frames.get_nowait())
            except queue.Empty:
                break
        return result

    def close(self) -> None:
        self._stop.set()
        try:
            self._socket.close()
        except OSError:
            pass
        with self._clients_lock:
            clients = list(self._clients)
        for client in clients:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                client.close()
            except OSError:
                pass
        self._thread.join(timeout=2.0)
