"""Check -F with local sockets. Set BLOODCAT to run a different binary."""

import os
import socket
import struct
import subprocess
import sys
import unittest
from pathlib import Path


PROGRAM = os.environ.get("BLOODCAT", Path(__file__).resolve().parents[1] / "bloodcat")
HOST = "127.0.0.1"
TIMEOUT = 5


def run_client(server, stdout, flag="-F"):
    return subprocess.run(
        [PROGRAM, flag, HOST, str(server.getsockname()[1])],
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=subprocess.PIPE,
        timeout=TIMEOUT,
        env={**os.environ, "LC_ALL": "C"},
    )


def darwin_control():
    """Measure receive-side EOF after closing the carrier, without running Bloodcat."""
    eof = 0
    for _ in range(20):
        with socket.create_server((HOST, 0)) as server, socket.socket() as stream:
            stream.connect(server.getsockname())
            sender, receiver = socket.socketpair()
            with server.accept()[0] as peer, sender, receiver:
                socket.send_fds(sender, [b"\0"], [stream.fileno()])
                stream.close()
                sender.close()
                _, fds, _, _ = socket.recv_fds(receiver, 1, 1)
                with socket.socket(fileno=fds[0]) as received:
                    received.settimeout(TIMEOUT)
                    peer.sendall(b"x")
                    if received.recv(1) == b"":
                        eof += 1
    print(f"Python-only control: {eof}/20 early EOFs with carrier closed before recvmsg", flush=True)


class PassFd(unittest.TestCase):
    def receive(self, server, flag):
        receiver, sender = socket.socketpair()
        with receiver, sender:
            result = run_client(server, sender, flag)
            # XNU may flush an in-flight socket when the last carrier endpoint closes.
            if sys.platform != "darwin":
                sender.close()
            self.assertEqual((result.returncode, result.stderr), (0, b""))
            receiver.settimeout(TIMEOUT)
            data, control, flags, _ = receiver.recvmsg(2, socket.CMSG_SPACE(struct.calcsize("i")))
            sender.close()
            self.assertEqual((data, flags), (b"\0", 0))
            self.assertEqual(receiver.recv(1), b"")
            self.assertEqual(len(control), 1)
            level, kind, payload = control[0]
            self.assertEqual((level, kind), (socket.SOL_SOCKET, socket.SCM_RIGHTS))
            fd, = struct.unpack("i", payload)
            client = socket.socket(fileno=fd)
            self.addCleanup(client.close)
            self.assertFalse(os.get_blocking(fd))
            self.assertEqual(client.getpeername(), server.getsockname())
            client.settimeout(TIMEOUT)
            return client

    def test_tcp_after_exit(self):
        with socket.create_server((HOST, 0)) as server:
            server.settimeout(TIMEOUT)
            client = self.receive(server, "-F")
            peer, _ = server.accept()
            with peer:
                peer.settimeout(TIMEOUT)
                client.sendall(b"\xff")
                self.assertEqual(peer.recv(1), b"\xff")
                peer.sendall(b"\0")
                self.assertEqual(client.recv(1), b"\0")

    def test_udp_after_exit(self):
        with socket.socket(type=socket.SOCK_DGRAM) as server:
            server.bind((HOST, 0))
            server.settimeout(TIMEOUT)
            client = self.receive(server, "-Fu")
            client.send(b"query")
            data, source = server.recvfrom(64)
            self.assertEqual(data, b"query")
            server.sendto(b"reply", source)
            self.assertEqual(client.recv(64), b"reply")

    def test_non_socket_stdout(self):
        with socket.create_server((HOST, 0)) as server:
            result = run_client(server, subprocess.PIPE)
            self.assertEqual((result.returncode, result.stdout), (1, b""))
            self.assertEqual(result.stderr.partition(b": ")[2], b"sendmsg: Socket operation on non-socket\n")

    def test_closed_stdout_peer(self):
        receiver, sender = socket.socketpair()
        receiver.close()
        with sender, socket.create_server((HOST, 0)) as server:
            result = run_client(server, sender)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stderr.partition(b": ")[2], b"sendmsg: Broken pipe\n")


if __name__ == "__main__":
    if sys.platform == "darwin":
        darwin_control()
    unittest.main(verbosity=2)
