"""Loopback proxy fixtures. Set BLOODCAT to run against a different binary."""

import base64
import fcntl
import os
import pty
import select
import socket
import struct
import subprocess
import termios
import unittest
from contextlib import contextmanager
from pathlib import Path


PROGRAM = Path(os.environ.get("BLOODCAT", Path(__file__).resolve().parents[1] / "bloodcat"))
HOST = "127.0.0.1"
TIMEOUT = 4
PAYLOAD = bytes(range(256)) * 17
CONNECT = b"CONNECT localhost:443 HTTP/1.0\r\n"
CHALLENGE = b"HTTP/1.1 407 Proxy Authentication Required\r\n\r\n"


@contextmanager
def client(*flags, target="localhost", terminal=None, ipv6=False):
    bind = ("::1", 0) if ipv6 else (HOST, 0)
    with socket.create_server(bind, family=socket.AF_INET6 if ipv6 else socket.AF_INET) as server:
        server.settimeout(TIMEOUT)
        address = ("[::1]" if ipv6 else HOST) + ":" + str(server.getsockname()[1])

        def take_terminal():
            os.setsid()
            fcntl.ioctl(terminal, termios.TIOCSCTTY, 0)

        session = {"start_new_session": True} if terminal is None else {
            "preexec_fn": take_terminal, "pass_fds": (terminal,),
        }
        with subprocess.Popen(
            [PROGRAM, "-N", *flags, "-x", address, target, "443"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **session,
        ) as process:
            try:
                yield server, process
            finally:
                if process.poll() is None:
                    process.kill()


def accept(server):
    peer, _ = server.accept()
    peer.settimeout(TIMEOUT)
    return peer


def read_request(peer):
    data = b""
    while len(data) < 4096 and not data.endswith(b"\r\n\r\n"):
        part = peer.recv(4096)
        if not part:
            break
        data += part
    return data


class Proxy(unittest.TestCase):
    def expect_failure(self, process, message):
        out, err = process.communicate(timeout=TIMEOUT)
        self.assertEqual(process.returncode, 1)
        self.assertEqual(out, b"")
        self.assertEqual(err, f"{PROGRAM.name}: {message}\n".encode())

    def tunnel(self, peer, process, response):
        peer.sendall(response + PAYLOAD)
        process.stdin.write(b"from stdin\xff\x00")
        process.stdin.close()
        with peer.makefile("rb") as stream:
            self.assertEqual(stream.read(), b"from stdin\xff\x00")
        peer.shutdown(socket.SHUT_WR)
        self.assertEqual(process.wait(timeout=TIMEOUT), 0)
        self.assertEqual(process.stdout.read(), PAYLOAD)
        self.assertEqual(process.stderr.read(), b"")

    def test_socks4_local_resolution(self):
        with client("-X", "4", "-P", "demo") as (server, process), accept(server) as peer:
            self.assertEqual(peer.recv(9, socket.MSG_WAITALL), b"\x04\x01\x01\xbb\x7f\0\0\x01\0")
            self.tunnel(peer, process, b"\0\x5a" + bytes(6))

    def test_socks4_rejected(self):
        with client("-X", "4") as (server, process), accept(server) as peer:
            self.assertEqual(len(peer.recv(9, socket.MSG_WAITALL)), 9)
            peer.sendall(b"\0\x5b" + bytes(6))
            self.expect_failure(process, "connection failed, SOCKSv4 error: Request rejected or failed")

    def test_socks4_ipv6_destination(self):
        with client("-X", "4", target="::1") as (server, process), accept(server):
            self.expect_failure(process, 'getaddrinfo("::1", "443"): Address family for hostname not supported')

    def greeting(self, peer):
        self.assertEqual(peer.recv(3, socket.MSG_WAITALL), b"\x05\x01\0")
        peer.sendall(b"\x05")
        peer.sendall(b"\0")

    def test_socks5_default_and_explicit_addresses(self):
        for flags, target, encoded in [
            ([], "localhost", b"\x03\x09localhost"),
            (["-X", "5", "-n", "-P", "demo"], "proxy-target.invalid", b"\x03\x14proxy-target.invalid"),
            (["-X", "5"], HOST, b"\x01\x7f\0\0\x01"),
            ([], "::1", b"\x04" + bytes(15) + b"\x01"),
            ([], "x" * 255, b"\x03\xff" + b"x" * 255),
        ]:
            with self.subTest(target=target), client(*flags, target=target) as (server, process), accept(server) as peer:
                self.greeting(peer)
                expected = b"\x05\x01\0" + encoded + b"\x01\xbb"
                self.assertEqual(peer.recv(len(expected), socket.MSG_WAITALL), expected)
                self.tunnel(peer, process, b"\x05\0\0\x04" + bytes(18))

    def test_socks5_oversize_name(self):
        with client(target="x" * 256) as (server, process), accept(server) as peer:
            self.greeting(peer)
            self.expect_failure(process, "host name too long for SOCKS5")

    def test_socks5_no_acceptable_method(self):
        with client() as (server, process), accept(server) as peer:
            self.assertEqual(peer.recv(3, socket.MSG_WAITALL), b"\x05\x01\0")
            peer.sendall(b"\x05\xff")
            self.expect_failure(process, "authentication method negotiation failed")

    def test_socks5_rejected_or_truncated(self):
        for response, reason in [
            (b"\x05\x05\0\x01", "connection failed, SOCKSv5 error: Connection refused"),
            (b"\x05\0\0\x03", "connection failed, unsupported address type"),
            (b"\x05\0\0\x01foo", "read failed (3/6): Broken pipe"),
        ]:
            with self.subTest(response=response), client() as (server, process), accept(server) as peer:
                self.greeting(peer)
                self.assertEqual(len(peer.recv(16, socket.MSG_WAITALL)), 16)
                peer.sendall(response)
                peer.shutdown(socket.SHUT_WR)
                self.expect_failure(process, reason)

    def test_socks5_reset_during_greeting(self):
        with client() as (server, process):
            with accept(server) as peer:
                self.assertEqual(peer.recv(3, socket.MSG_WAITALL), b"\x05\x01\0")
                peer.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            self.expect_failure(process, "read failed (0/3): Connection reset by peer")

    def test_connect_ipv6_target_and_headers(self):
        with client("-X", "CoNnEcT", target="::1") as (server, process), accept(server) as peer:
            self.assertEqual(read_request(peer), b"CONNECT [::1]:443 HTTP/1.0\r\n\r\n")
            self.tunnel(peer, process, b"HTTP/1.1 200 Connected\r\nX-Test: abc\r\n\r\n")

    def test_ipv6_proxy(self):
        with client("-X", "connect", ipv6=True) as (server, process), accept(server) as peer:
            self.assertEqual(read_request(peer), CONNECT + b"\r\n")
            self.tunnel(peer, process, b"HTTP/1.0 200 OK\n\n")

    def test_connect_protocol_errors(self):
        for reply, reason in [
            (b"HTTP/1.1 403 Denied\r\n\r\n", 'Proxy error: "HTTP/1.1 403 Denied"'),
            (CHALLENGE, 'Proxy error: "HTTP/1.1 407 Proxy Authentication Required"'),
            (b"HTTP/1.0 200 OK\n" + b"H\n" * 64 + b"\n", "Too many proxy headers received"),
            (b"HTTP/1.0 200 OK\n" + b"A" * 1024, "proxy read too long"),
            (b"HTTP/1.1 200 OK\r\n", "proxy read: Broken pipe"),
        ]:
            with self.subTest(reason=reason), client("-X", "connect") as (server, process), accept(server) as peer:
                self.assertEqual(read_request(peer), CONNECT + b"\r\n")
                peer.sendall(reply)
                peer.shutdown(socket.SHUT_WR)
                self.expect_failure(process, reason)

    def test_connect_rejects_header_injection(self):
        with client("-X", "connect", target="bad\r\nX-Test: injected") as (server, process), accept(server) as peer:
            self.expect_failure(process, "Invalid hostname")
            self.assertEqual(peer.recv(1), b"")

    def test_no_terminal_never_reads_password_from_stdin(self):
        with client("-X", "connect", "-P", "demo") as (server, process):
            with accept(server) as peer:
                self.assertEqual(read_request(peer), CONNECT + b"\r\n")
                peer.sendall(CHALLENGE)
            with accept(server) as peer:
                self.assertEqual(read_request(peer), CONNECT)
                self.expect_failure(process, "Unable to read proxy passphrase")

    def terminal(self):
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        return master, slave, termios.tcgetattr(slave)

    def authenticate(self, peer, master, slave, original):
        prompt = b""
        while not prompt.endswith(b": "):
            self.assertTrue(select.select([master], [], [], TIMEOUT)[0])
            chunk = os.read(master, 1024)
            self.assertTrue(chunk)
            prompt += chunk
        self.assertTrue(prompt.lstrip(b"\r\n") == b"Proxy password for demo@127.0.0.1: ")
        self.assertFalse(termios.tcgetattr(slave)[3] & termios.ECHO)
        synthetic = os.urandom(8).hex().encode()
        os.write(master, synthetic + b"\n")
        token = base64.b64encode(b"demo:" + synthetic)
        expected = CONNECT + b"Proxy-Authorization: Basic " + token + b"\r\n\r\n"
        self.assertTrue(read_request(peer) == expected)
        self.assertEqual(termios.tcgetattr(slave), original)

    def test_connect_authentication_uses_controlling_terminal(self):
        master, slave, original = self.terminal()
        with client("-X", "connect", "-P", "demo", terminal=slave) as (server, process):
            with accept(server) as peer:
                self.assertEqual(read_request(peer), CONNECT + b"\r\n")
                peer.sendall(CHALLENGE)
            with accept(server) as peer:
                self.authenticate(peer, master, slave, original)
                self.tunnel(peer, process, b"HTTP/1.0 200 OK\r\n\r\n")

    def test_connect_authentication_retry_limit(self):
        master, slave, original = self.terminal()
        with client("-X", "connect", "-P", "demo", terminal=slave) as (server, process):
            with accept(server) as peer:
                self.assertEqual(read_request(peer), CONNECT + b"\r\n")
                peer.sendall(CHALLENGE)
            for _ in range(3):
                with accept(server) as peer:
                    self.authenticate(peer, master, slave, original)
                    peer.sendall(CHALLENGE)
            out, err = process.communicate(timeout=TIMEOUT)
            self.assertEqual(process.returncode, 1)
            self.assertEqual(out, b"")
            expected = b"Proxy authentication failed\n" * 3
            expected += f"{PROGRAM.name}: Too many authentication failures\n".encode()
            self.assertTrue(err == expected)
            self.assertEqual(termios.tcgetattr(slave), original)

    def test_bad_proxy_brackets(self):
        for address, reason in [("[::1", "missing closing bracket in proxy"), ("[::1]x", "garbage proxy port delimiter")]:
            with self.subTest(address=address):
                result = subprocess.run([PROGRAM, "-x", address, HOST, "443"], capture_output=True, timeout=TIMEOUT)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr, f"{PROGRAM.name}: {reason}\n".encode())


if __name__ == "__main__":
    unittest.main(verbosity=2)
