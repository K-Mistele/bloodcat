"""Run on the native host: python3 tests/release_smoke.py path/to/extracted/bloodcat"""

import errno
import os
import select
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path


HOST = "127.0.0.1"
TIMEOUT = 5
REQUEST = b"request\n\x00\xff"
REPLY = b"reply\xfe\x00\n"


@contextmanager
def bloodcat(*args):
    with subprocess.Popen(
        [PROGRAM, *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.kill()


def receive_eof(peer):
    peer.settimeout(TIMEOUT)
    with peer.makefile("rb") as data:
        return data.read(max(len(REQUEST), len(REPLY)) + 1)


def listener_port(process, prefix):
    # Let Bloodcat choose a free port and announce it after listen/bind.
    deadline = time.monotonic() + TIMEOUT
    line = b""
    while not line.endswith(b"\n"):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([process.stderr], [], [], remaining)[0]:
            raise TimeoutError(f"Listener not ready: {line!r}")
        byte = os.read(process.stderr.fileno(), 1)
        if not byte:
            raise AssertionError(f"Listener exited early: {line!r}")
        line += byte
    expected = f"{prefix} {HOST} ".encode()
    if not line.startswith(expected):
        raise AssertionError(f"Unexpected listener address: {line!r}")
    return int(line[len(expected):])


class ReleaseSmoke(unittest.TestCase):
    def test_help_and_usage(self):
        for args, status, message in [(["-h"], 0, b"Bloodcat"), ([], 1, b"usage:")]:
            with self.subTest(args=args):
                result = subprocess.run(
                    [PROGRAM, *args], input=b"", capture_output=True, timeout=TIMEOUT
                )
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(result.stdout, b"")
                self.assertIn(message, result.stderr)

    def check_client(self, server, *args):
        server.settimeout(TIMEOUT)
        server.listen()
        with bloodcat("-nN", *args) as process, server.accept()[0] as peer:
            process.stdin.write(REQUEST)
            process.stdin.close()
            process.stdin = None
            self.assertEqual(receive_eof(peer), REQUEST)
            peer.sendall(REPLY)
            peer.shutdown(socket.SHUT_WR)
            out, err = process.communicate(timeout=TIMEOUT)
            self.assertEqual(process.returncode, 0, err)
            self.assertEqual((out, err), (REPLY, b""))

    def test_tcp_client(self):
        with socket.socket() as server:
            server.bind((HOST, 0))
            self.check_client(server, "-4", HOST, str(server.getsockname()[1]))

    def test_ipv6_client(self):
        try:
            server = socket.socket(socket.AF_INET6)
            self.addCleanup(server.close)
            server.bind(("::1", 0))
        except OSError as error:
            if error.errno in (errno.EADDRNOTAVAIL, errno.EAFNOSUPPORT, errno.EPROTONOSUPPORT):
                self.skipTest(f"IPv6 loopback unavailable: {error}")
            raise
        self.check_client(server, "-6", "::1", str(server.getsockname()[1]))

    def test_unix_client(self):
        # macOS runner temp directories can exceed sockaddr_un.sun_path.
        with tempfile.TemporaryDirectory(dir="/tmp") as directory, socket.socket(
            socket.AF_UNIX
        ) as server:
            path = directory + "/socket"
            server.bind(path)
            self.check_client(server, "-U", path)

    def test_tcp_listener(self):
        with bloodcat("-nvlN", HOST, "0") as process:
            port = listener_port(process, "Listening on")
            with socket.create_connection((HOST, port), timeout=TIMEOUT) as peer:
                peer.sendall(REQUEST)
                peer.shutdown(socket.SHUT_WR)
                out, err = process.communicate(REPLY, timeout=TIMEOUT)
                self.assertEqual(process.returncode, 0, err)
                self.assertEqual(out, REQUEST)
                self.assertEqual(receive_eof(peer), REPLY)

    def test_udp_client(self):
        with socket.socket(type=socket.SOCK_DGRAM) as peer:
            peer.bind((HOST, 0))
            peer.settimeout(TIMEOUT)
            with bloodcat("-nuW1", HOST, str(peer.getsockname()[1])) as process:
                process.stdin.write(REQUEST)
                process.stdin.flush()
                data, source = peer.recvfrom(1024)
                self.assertEqual(data, REQUEST)
                peer.sendto(REPLY, source)
                out, err = process.communicate(timeout=TIMEOUT)
                self.assertEqual(process.returncode, 0, err)
                self.assertEqual((out, err), (REPLY, b""))

    def test_udp_listener(self):
        with bloodcat("-nvludW1", HOST, "0") as process, socket.socket(
            type=socket.SOCK_DGRAM
        ) as peer:
            port = listener_port(process, "Bound on")
            peer.settimeout(TIMEOUT)
            peer.sendto(REQUEST, (HOST, port))
            out, err = process.communicate(timeout=TIMEOUT)
            self.assertEqual(process.returncode, 0, err)
            self.assertEqual(out, REQUEST)

    @unittest.skipUnless(sys.platform == "darwin", "macOS-specific diagnostics")
    def test_unsupported_on_macos(self):
        with socket.socket() as reserved:
            reserved.bind((HOST, 0))
            target = [HOST, str(reserved.getsockname()[1])]
            cases = [
                ["-Z", *target], ["-S", *target], ["-m", "1", *target],
                ["-U", "@abstract"],
            ]
            for args in cases:
                with self.subTest(args=args):
                    result = subprocess.run(
                        [PROGRAM, *args], stdin=subprocess.DEVNULL, capture_output=True,
                        start_new_session=True, timeout=TIMEOUT,
                    )
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertEqual(result.stdout, b"")
                    self.assertIn(b"not supported on macOS", result.stderr)
                    self.assertNotIn(b"password", result.stderr.lower())


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    PROGRAM = Path(sys.argv.pop()).absolute()
    if not PROGRAM.is_file() or not os.access(PROGRAM, os.X_OK):
        sys.exit(f"Not an executable: {PROGRAM}")
    unittest.main(verbosity=2)
