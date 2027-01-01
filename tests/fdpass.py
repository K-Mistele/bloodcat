"""Check -F with local sockets. Set BLOODCAT to run a different binary."""

import os
import socket
import struct
import subprocess
import sys
import unittest
from contextlib import nullcontext
from pathlib import Path


PROGRAM = os.environ.get("BLOODCAT", Path(__file__).resolve().parents[1] / "bloodcat")
HOST = "127.0.0.1"
TIMEOUT = 5


def run_client(server, stdout, flag="-F", command=(PROGRAM,)):
    return subprocess.run(
        [*command, flag, HOST, str(server.getsockname()[1])],
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=subprocess.PIPE,
        timeout=TIMEOUT,
        env={**os.environ, "LC_ALL": "C"},
    )


def python_sender():
    flag, host, port = sys.argv[2:]
    kind = socket.SOCK_DGRAM if flag == "-Fu" else socket.SOCK_STREAM
    with socket.socket(fileno=1) as carrier, socket.socket(type=kind) as client:
        client.connect((host, int(port)))
        client.setblocking(False)
        socket.send_fds(carrier, [b"\0"], [client.fileno()])


class PassFd(unittest.TestCase):
    def receive(self, server, flag, command=(PROGRAM,), close_first=sys.platform != "darwin"):
        receiver, sender = socket.socketpair()
        with receiver, sender:
            # XNU may flush an in-flight socket when the last carrier endpoint closes.
            with sender if close_first else nullcontext():
                result = run_client(server, sender, flag, command)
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

    def tcp_exchange(self, **kwargs):
        with socket.create_server((HOST, 0)) as server:
            server.settimeout(TIMEOUT)
            client = self.receive(server, "-F", **kwargs)
            peer, _ = server.accept()
            with peer, client:
                peer.settimeout(TIMEOUT)
                client.sendall(b"\xff")
                self.assertEqual(peer.recv(1), b"\xff")
                peer.sendall(b"\0")
                return client.recv(1)

    def udp_exchange(self, **kwargs):
        with socket.socket(type=socket.SOCK_DGRAM) as server:
            server.bind((HOST, 0))
            server.settimeout(TIMEOUT)
            with self.receive(server, "-Fu", **kwargs) as client:
                client.send(b"query")
                data, source = server.recvfrom(64)
                self.assertEqual(data, b"query")
                server.sendto(b"reply", source)
                return client.recv(64)

    def test_tcp_after_exit(self):
        self.assertEqual(self.tcp_exchange(), b"\0")

    def test_udp_after_exit(self):
        self.assertEqual(self.udp_exchange(), b"reply")

    @unittest.skipUnless(sys.platform == "darwin", "Darwin carrier teardown control")
    def test_early_carrier_close(self):
        # Only the child executable differs. Both run to completion before recvmsg.
        control = (sys.executable, "-I", __file__, "send")
        for exchange, expected in [(self.tcp_exchange, b"\0"), (self.udp_exchange, b"reply")]:
            early = {}
            for name, command in [("Python", control), ("Bloodcat", (PROGRAM,))]:
                replies = [exchange(command=command, close_first=True) for _ in range(20)]
                self.assertTrue(all(reply in (expected, b"") for reply in replies))
                count = replies.count(b"")
                early[name] = count
                print(f"{name} {exchange.__name__}: {count}/20 early EOFs before recvmsg", flush=True)
            if early["Bloodcat"]:
                self.assertGreater(early["Python"], 0, "Only Bloodcat lost data in the old close order")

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
    if sys.argv[1:2] == ["send"]:
        python_sender()
        sys.exit(0)
    unittest.main(verbosity=2)
