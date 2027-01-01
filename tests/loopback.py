"""Exercise the release binary against independent TCP peers on loopback."""

import select
import socket
import subprocess
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path


PROGRAM = Path(__file__).resolve().parents[1] / "bloodcat"
HOST = "127.0.0.1"
TIMEOUT = 5
DATA = bytes(range(256)) * 257


@contextmanager
def bloodcat(*args, stdin=subprocess.PIPE):
    with subprocess.Popen(
        [PROGRAM, *args], stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.kill()


def connect_when_ready(address, process):
    deadline = time.monotonic() + TIMEOUT
    while True:
        try:
            return socket.create_connection(address, timeout=TIMEOUT)
        except ConnectionRefusedError:
            if process.poll() is not None:
                raise AssertionError(process.stderr.read())
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)


def read_to_eof(peer):
    with peer.makefile("rb") as stream:
        return stream.read()


class Loopback(unittest.TestCase):
    def test_redirected_file_reaches_the_peer_unchanged(self):
        with tempfile.TemporaryFile() as source, socket.create_server((HOST, 0)) as server:
            source.write(DATA)
            source.seek(0)
            server.settimeout(TIMEOUT)
            with bloodcat(HOST, str(server.getsockname()[1]), stdin=source) as process:
                peer, _ = server.accept()
                with peer:
                    peer.settimeout(TIMEOUT)
                    self.assertEqual(read_to_eof(peer), DATA)
                self.assertEqual(process.communicate(timeout=TIMEOUT), (b"", b""))
                self.assertEqual(process.returncode, 0)

    def test_client_receives_reply_after_stdin_eof(self):
        with socket.create_server((HOST, 0)) as server:
            server.settimeout(TIMEOUT)
            with bloodcat("localhost", str(server.getsockname()[1])) as process:
                peer, _ = server.accept()
                with peer:
                    peer.settimeout(TIMEOUT)
                    process.stdin.write(DATA)
                    process.stdin.close()
                    self.assertEqual(read_to_eof(peer), DATA)
                    peer.sendall(b"reply\x00\xff")
                self.assertEqual(process.wait(TIMEOUT), 0)
                self.assertEqual(process.stdout.read(), b"reply\x00\xff")
                self.assertEqual(process.stderr.read(), b"")

    def test_listener_receives_before_stdin_and_sends_after_peer_eof(self):
        for host in [(), (HOST,)]:
            with self.subTest(host=host):
                with socket.socket() as reservation:
                    reservation.bind((HOST, 0))
                    address = reservation.getsockname()
                with bloodcat("-l", *host, str(address[1])) as process:
                    with connect_when_ready(address, process) as peer:
                        peer.sendall(DATA)
                        peer.shutdown(socket.SHUT_WR)
                        output, errors = process.communicate(b"ack\x00\xfe", timeout=TIMEOUT)
                        self.assertEqual(process.returncode, 0, errors)
                        self.assertEqual(output, DATA)
                        self.assertEqual(errors, b"")
                        self.assertEqual(read_to_eof(peer), b"ack\x00\xfe")

    def test_live_exchange_without_eof(self):
        with socket.create_server((HOST, 0)) as server:
            server.settimeout(TIMEOUT)
            with bloodcat(HOST, str(server.getsockname()[1])) as process:
                peer, _ = server.accept()
                with peer:
                    peer.settimeout(TIMEOUT)
                    for value in [b"1", b"\0", b"\xff"]:
                        peer.sendall(value)
                        self.assertTrue(select.select([process.stdout], [], [], TIMEOUT)[0])
                        self.assertEqual(process.stdout.read(1), value)
                        process.stdin.write(value)
                        process.stdin.flush()
                        self.assertEqual(peer.recv(1), value)
                    peer.shutdown(socket.SHUT_WR)
                    self.assertEqual(process.communicate(timeout=TIMEOUT), (b"", b""))
                    self.assertEqual(process.returncode, 0)
                    self.assertEqual(peer.recv(1), b"")

    def test_help_and_errors(self):
        with socket.socket() as unused:
            unused.bind((HOST, 0))
            port = str(unused.getsockname()[1])
            cases = [
                (["--help"], 0, b"Usage:"),
                ([], 2, b"Usage:"),
                (["-l", "0"], 2, b"65535"),
                (["-e", "123"], 2, b"Usage:"),
                (["bad host", port], 1, b"cannot resolve"),
                ([HOST, port], 1, b"refused"),
            ]
            for args, status, message in cases:
                with self.subTest(args=args):
                    result = subprocess.run(
                        [PROGRAM, *args], input=b"", capture_output=True, timeout=TIMEOUT
                    )
                    self.assertEqual(result.returncode, status, result.stderr)
                    self.assertIn(message, result.stderr if status else result.stdout)
                    self.assertEqual(result.stdout if status else result.stderr, b"")


if __name__ == "__main__":
    unittest.main(verbosity=2)
