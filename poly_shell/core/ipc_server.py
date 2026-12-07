"""Persistent Unix Domain Socket IPC server for real-time shell communication."""
from __future__ import annotations

import json
import logging
import os
import select
import socket
import stat
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..contracts.base import ResponseDTO, ShellEventEnvelope

logger = logging.getLogger(__name__)
_UMASK_LOCK = threading.Lock()


class IPCServer:
    """Non-blocking, multithreaded IPC server supporting request/response and push events."""

    MAX_CLIENTS = 32
    MAX_REQUEST_BYTES = 1_048_576
    CLIENT_IO_TIMEOUT = 2.0

    def __init__(self, socket_path: Path | None = None):
        self.socket_path = socket_path
        self._server_socket: socket.socket | None = None
        self._wakeup_r: socket.socket | None = None
        self._wakeup_w: socket.socket | None = None
        self._clients: set[socket.socket] = set()
        self._clients_lock = threading.Lock()
        self._client_locks: dict[socket.socket, threading.Lock] = {}
        self._handlers: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self._running = False
        self._thread: threading.Thread | None = None
        self._port: int | None = None  # Used when falling back to AF_INET on Windows

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def client_count(self) -> int:
        with self._clients_lock:
            return len(self._clients)

    @property
    def endpoint_address(self) -> str:
        """Return socket path or TCP endpoint for client connection."""
        if self._port is not None:
            return f"127.0.0.1:{self._port}"
        if self.socket_path:
            return str(self.socket_path)
        return ""

    def register_handler(self, action: str, handler: Callable[[dict[str, Any]], Any]) -> None:
        """Register an RPC action handler."""
        self._handlers[action] = handler

    def start(self) -> None:
        """Start listening on socket and run accept loop in worker thread."""
        if self._running:
            return

        if hasattr(socket, "AF_UNIX") and self.socket_path is not None:
            parent = self.socket_path.parent
            parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            parent_stat = os.lstat(parent)
            if stat.S_ISLNK(parent_stat.st_mode) or not stat.S_ISDIR(parent_stat.st_mode):
                raise PermissionError(f"Unsafe IPC socket parent directory: {parent}")
            if hasattr(os, "getuid") and parent_stat.st_uid != os.getuid():
                raise PermissionError(f"IPC socket parent directory not owned by current user: {parent}")
            os.chmod(str(parent), 0o700)

            if self.socket_path.is_symlink() or self.socket_path.exists():
                try:
                    sock_lstat = os.lstat(self.socket_path)
                    if stat.S_ISDIR(sock_lstat.st_mode) and not stat.S_ISLNK(sock_lstat.st_mode):
                        raise IsADirectoryError(f"IPC socket path is a directory: {self.socket_path}")
                    self.socket_path.unlink()
                except OSError as exc:
                    logger.warning("Failed to remove stale socket %s: %s", self.socket_path, exc)
                    raise

            self._server_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                with _UMASK_LOCK:
                    old_umask = os.umask(0o177)
                    try:
                        self._server_socket.bind(str(self.socket_path))
                    finally:
                        os.umask(old_umask)
                sock_stat = os.lstat(self.socket_path)
                if stat.S_ISLNK(sock_stat.st_mode) or not stat.S_ISSOCK(sock_stat.st_mode):
                    raise PermissionError(f"Bound IPC path is not a regular socket: {self.socket_path}")
                os.chmod(str(self.socket_path), 0o600)
            except Exception:
                try:
                    self._server_socket.close()
                except OSError:
                    pass
                self._server_socket = None
                try:
                    sock_lstat = os.lstat(self.socket_path)
                    if stat.S_ISSOCK(sock_lstat.st_mode):
                        self.socket_path.unlink()
                except OSError:
                    pass
                raise
        else:
            # Fallback to local TCP loopback (for test environments without AF_UNIX)
            self._server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self._server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self._server_socket.bind(("127.0.0.1", 0))
            self._port = self._server_socket.getsockname()[1]

        self._server_socket.setblocking(False)
        self._server_socket.listen(10)
        self._wakeup_r, self._wakeup_w = socket.socketpair()
        self._wakeup_r.setblocking(False)
        self._running = True

        self._thread = threading.Thread(target=self._accept_loop, name="IPCServer-Accept", daemon=True)
        self._thread.start()
        logger.info("IPCServer listening on %s", self.endpoint_address)

    def stop(self) -> None:
        """Stop server and disconnect all clients."""
        if not self._running:
            return

        self._running = False
        if self._wakeup_w:
            try:
                self._wakeup_w.sendall(b"\x00")
            except OSError:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

        for sock_attr in ("_wakeup_r", "_wakeup_w"):
            sock = getattr(self, sock_attr)
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
                setattr(self, sock_attr, None)

        with self._clients_lock:
            for client in list(self._clients):
                try:
                    client.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    client.close()
                except OSError:
                    pass
            self._clients.clear()
            self._client_locks.clear()

        if self._server_socket:
            try:
                self._server_socket.close()
            except OSError:
                pass
            self._server_socket = None

        if self.socket_path:
            try:
                sock_lstat = os.lstat(self.socket_path)
                if stat.S_ISSOCK(sock_lstat.st_mode):
                    self.socket_path.unlink()
            except OSError:
                pass

        logger.info("IPCServer stopped")

    def broadcast(self, envelope: ShellEventEnvelope) -> int:
        """Broadcast a push event to all connected clients. Return number of recipients."""
        payload = (envelope.to_json() + "\n").encode("utf-8")
        disconnections = []

        with self._clients_lock:
            active_clients = list(self._clients)

        sent_count = 0
        for client in active_clients:
            try:
                with self._clients_lock:
                    lock = self._client_locks.get(client)
                if lock is not None:
                    with lock:
                        client.sendall(payload)
                else:
                    client.sendall(payload)
                sent_count += 1
            except (BrokenPipeError, ConnectionResetError, OSError):
                disconnections.append(client)

        if disconnections:
            with self._clients_lock:
                for dead_sock in disconnections:
                    self._clients.discard(dead_sock)
                    self._client_locks.pop(dead_sock, None)
                    try:
                        dead_sock.close()
                    except OSError:
                        pass

        return sent_count

    def _accept_loop(self) -> None:
        while self._running and self._server_socket:
            try:
                watch = [self._server_socket]
                if self._wakeup_r is not None:
                    watch.append(self._wakeup_r)
                readable, _, _ = select.select(watch, [], [], 0.5)
                if not self._running or (self._wakeup_r is not None and self._wakeup_r in readable):
                    break
                if self._server_socket not in readable:
                    continue
                client_sock, _ = self._server_socket.accept()
                with self._clients_lock:
                    if len(self._clients) >= self.MAX_CLIENTS:
                        client_sock.close()
                        logger.warning("Rejected IPC client: connection limit reached")
                        continue
                    self._clients.add(client_sock)
                    self._client_locks[client_sock] = threading.Lock()
                client_sock.settimeout(self.CLIENT_IO_TIMEOUT)
                worker = threading.Thread(
                    target=self._handle_client,
                    args=(client_sock,),
                    name=f"IPCClient-{id(client_sock)}",
                    daemon=True,
                )
                worker.start()
            except (TimeoutError, BlockingIOError):
                continue
            except OSError:
                if not self._running:
                    break
                logger.debug("Socket accept failed while running")

    def _handle_client(self, client_sock: socket.socket) -> None:
        buffer = ""
        try:
            while self._running:
                try:
                    data = client_sock.recv(4096)
                except TimeoutError:
                    continue
                if not data:
                    break
                buffer += data.decode("utf-8", errors="replace")
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    if len(line.encode("utf-8")) > self.MAX_REQUEST_BYTES:
                        logger.warning("Rejected oversized IPC request")
                        return
                    line = line.strip()
                    if not line:
                        continue
                    response = self._process_request(line)
                    if response is not None:
                        resp_bytes = (json.dumps(response) + "\n").encode("utf-8")
                        with self._clients_lock:
                            lock = self._client_locks.get(client_sock)
                        if lock is not None:
                            with lock:
                                client_sock.sendall(resp_bytes)
                        else:
                            client_sock.sendall(resp_bytes)
                if len(buffer.encode("utf-8")) > self.MAX_REQUEST_BYTES:
                    logger.warning("Rejected oversized IPC request")
                    return
        except (ConnectionResetError, BrokenPipeError, OSError):
            pass
        finally:
            with self._clients_lock:
                self._clients.discard(client_sock)
                self._client_locks.pop(client_sock, None)
            try:
                client_sock.close()
            except OSError:
                pass

    def _process_request(self, raw_line: str) -> dict[str, Any] | None:
        req_id = None
        try:
            req = json.loads(raw_line)
        except json.JSONDecodeError as err:
            logger.debug("Invalid JSON request format: %s (%s)", raw_line, err)
            return ResponseDTO(success=False, error="Invalid JSON request format").to_dict()

        try:
            if not isinstance(req, dict):
                return ResponseDTO(success=False, error="Invalid JSON request format").to_dict()

            req_id = req.get("id")
            action = req.get("action", "")
            params = req.get("params", {})

            if not action:
                resp = ResponseDTO(id=req_id, success=False, error="Missing action field")
                return resp.to_dict()

            if action == "ping":
                return ResponseDTO(id=req_id, success=True, data={"pong": True, "time": time.time()}).to_dict()

            handler = self._handlers.get(action)
            if handler is None:
                return ResponseDTO(id=req_id, success=False, error=f"Unknown action: '{action}'").to_dict()

            result = handler(params if isinstance(params, dict) else {})
            return ResponseDTO(id=req_id, success=True, data=result).to_dict()

        except Exception as exc:
            logger.exception("Error processing IPC request: %s", raw_line)
            return ResponseDTO(id=req_id, success=False, error=str(exc)).to_dict()
