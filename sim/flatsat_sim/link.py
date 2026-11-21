"""The two transports: a pseudo-terminal and a socket.

The board has two CDC interfaces, one binary and one console. This serves
the binary one and leaves the console on stdout.
"""
from __future__ import annotations

import os
import pty
import socket
import termios
import tty


class SerialLink:
    """One pty pair, plus a symlink that always points at the current slave.

    Raw mode at both ends: the line discipline would otherwise echo writes
    and rewrite 0x0D as 0x0A, which corrupts frames in a way that reads as a
    firmware fault.
    """

    def __init__(self, symlink: str | None = None) -> None:
        self.symlink = symlink
        self.master_fd = -1
        self.slave_fd = -1
        self.slave_name = ""
        self.dropped = 0
        self._rx = b""

    def open(self) -> str:
        self.master_fd, self.slave_fd = pty.openpty()
        self.slave_name = os.ttyname(self.slave_fd)

        for fd in (self.master_fd, self.slave_fd):
            tty.setraw(fd)
            attrs = termios.tcgetattr(fd)
            attrs[0] &= ~(termios.IXON | termios.IXOFF | termios.IXANY)
            attrs[3] &= ~(termios.ECHO | termios.ECHONL | termios.ICANON
                          | termios.ISIG | termios.IEXTEN)
            termios.tcsetattr(fd, termios.TCSANOW, attrs)

        os.set_blocking(self.master_fd, False)
        if self.symlink:
            self._point_symlink()
        return self.slave_name

    def _point_symlink(self) -> None:
        parent = os.path.dirname(self.symlink)
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = f"{self.symlink}.new"
        try:
            os.remove(tmp)
        except FileNotFoundError:
            pass
        os.symlink(self.slave_name, tmp)
        os.rename(tmp, self.symlink)      # atomic

    def write(self, data: bytes) -> None:
        if self.master_fd < 0:
            return
        try:
            os.write(self.master_fd, data)
        except (BlockingIOError, OSError):
            # The firmware drops telemetry when the host is not reading.
            # Blocking here would park the board inside a write.
            self.dropped += 1

    def read_frames(self, deframe) -> list[bytes]:
        if self.master_fd < 0:
            return []
        try:
            chunk = os.read(self.master_fd, 4096)
        except (BlockingIOError, InterruptedError, OSError):
            return []
        if not chunk:
            return []
        self._rx += chunk
        frames, self._rx = deframe(self._rx)
        return frames

    def close(self) -> None:
        for attr in ("master_fd", "slave_fd"):
            fd = getattr(self, attr)
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
                setattr(self, attr, -1)
        self._rx = b""

    def remove_symlink(self) -> None:
        if not self.symlink:
            return
        try:
            os.remove(self.symlink)
        except FileNotFoundError:
            pass


class SocketLink:
    """The same byte stream over TCP, which is what FLATSAT_HOST points at.

    It needs no device permissions, and it is the only transport that works
    on macOS: pyserial asks Darwin for 921600 with an ioctl a pty does not
    implement.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 5010) -> None:
        self.host, self.port = host, port
        self._server: socket.socket | None = None
        self._clients: list[socket.socket] = []
        self._rx: dict = {}
        self.dropped = 0

    def open(self) -> str:
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind((self.host, self.port))
        self._server.listen(8)
        self._server.setblocking(False)
        return f"{self.host}:{self.port}"

    def selectable(self) -> list:
        return ([self._server] if self._server else []) + list(self._clients)

    def accept_pending(self) -> None:
        if self._server is None:
            return
        while True:
            try:
                conn, _ = self._server.accept()
            except (BlockingIOError, OSError):
                return
            conn.setblocking(False)
            self._clients.append(conn)
            self._rx[conn] = b""

    def write(self, data: bytes) -> None:
        for conn in list(self._clients):
            try:
                conn.sendall(data)
            except (BlockingIOError, OSError):
                self.dropped += 1
                self._drop(conn)

    def read_frames(self, deframe) -> list[bytes]:
        self.accept_pending()
        out: list[bytes] = []
        for conn in list(self._clients):
            try:
                chunk = conn.recv(4096)
            except (BlockingIOError, InterruptedError):
                continue
            except OSError:
                self._drop(conn)
                continue
            if not chunk:
                self._drop(conn)
                continue
            frames, self._rx[conn] = deframe(self._rx.get(conn, b"") + chunk)
            out.extend(frames)
        return out

    def _drop(self, conn) -> None:
        try:
            conn.close()
        except OSError:
            pass
        if conn in self._clients:
            self._clients.remove(conn)
        self._rx.pop(conn, None)

    def drop_clients(self) -> None:
        """What a reboot looks like from the other end."""
        for conn in list(self._clients):
            self._drop(conn)

    def close(self) -> None:
        self.drop_clients()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
            self._server = None
