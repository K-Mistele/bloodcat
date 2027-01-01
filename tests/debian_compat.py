"""Compare Debian netcat-openbsd and Bloodcat using only local sockets.

python3 tests/debian_compat.py /usr/bin/nc.openbsd ./bloodcat [-k test_name]
"""

import array
import errno
import fcntl
import os
import pty
import re
import select
import socket
import subprocess
import sys
import tempfile
import termios
import time
import unittest
from contextlib import contextmanager
from pathlib import Path


HOST = "127.0.0.1"
TIMEOUT = 4
DATA = b"one\ntwo\r\nthree\n\x00\xff\n"
REPLY = b"reply\x00\xfe"


@contextmanager
def command(binary, args, stdout=subprocess.PIPE):
    # Use the same command name even when comparing differently named builds.
    with subprocess.Popen(
        ["nc", *args], executable=binary, env=dict(os.environ, LC_ALL="C"),
        stdin=subprocess.PIPE, stdout=stdout, stderr=subprocess.PIPE, start_new_session=True,
    ) as process:
        try:
            yield process
        except TimeoutError as error:
            if process.poll() is not None:
                raise AssertionError((binary, args, process.returncode, process.stderr.read())) from error
            raise
        finally:
            if process.poll() is None:
                process.kill()


def finish(process, data=None):
    out, err = process.communicate(data, timeout=TIMEOUT)
    return process.returncode, out, err


def cli(binary, args):
    with command(binary, args) as process:
        return finish(process, b"")


def send_input(process, data=DATA):
    process.stdin.write(data)
    process.stdin.close()
    process.stdin = None


def read_all(peer):
    with peer.makefile("rb") as stream:
        return stream.read()


def bind(sock, directory=None):
    if sock.family == socket.AF_UNIX:
        sock.bind(directory + "/peer")
        return sock.getsockname()
    sock.bind(("::1" if sock.family == socket.AF_INET6 else HOST, 0))
    return sock.getsockname()[:2]


def destination(addr):
    if isinstance(addr, str):
        return ["-U", addr]
    host, port = addr
    return ["-6" if host == "::1" else "-4", host, str(port)]


def connect(family, addr, process):
    deadline = time.monotonic() + TIMEOUT
    while True:
        peer = socket.socket(family)
        peer.settimeout(TIMEOUT)
        try:
            peer.connect(addr)
            return peer
        except (ConnectionRefusedError, FileNotFoundError):
            peer.close()
            if process.poll() is not None:
                raise AssertionError(process.stderr.read())
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.01)
        except OSError:
            peer.close()
            raise


@contextmanager
def scan_ports():
    # Bind without listen for a real refusal. Never scan an unreserved neighbor.
    for _ in range(20):
        with socket.socket() as opened, socket.socket() as closed:
            _, port = bind(opened)
            try:
                closed.bind((HOST, port - 1 if port == 65535 else port + 1))
            except OSError as error:
                if error.errno != errno.EADDRINUSE:
                    raise
                continue
            opened.listen()
            opened.settimeout(TIMEOUT)
            yield opened, port, closed.getsockname()[1]
            return
    raise RuntimeError("No adjacent loopback ports available")


@contextmanager
def stream(binary, flags, family=socket.AF_INET, listen=False):
    with tempfile.TemporaryDirectory() as directory, socket.socket(family) as server:
        if listen:
            addr = directory + "/peer" if family == socket.AF_UNIX else bind(server, directory)
            server.close()
        else:
            addr = bind(server, directory)
            server.listen()
            server.settimeout(TIMEOUT)
        args = ["-nl" if listen else "-n", *flags, *destination(addr)]
        with command(binary, args) as process:
            peer = connect(family, addr, process) if listen else server.accept()[0]
            with peer:
                peer.settimeout(TIMEOUT)
                yield process, peer


class DebianCompat(unittest.TestCase):
    def compare(self, exercise, *args):
        expected = exercise(REFERENCE, *args)
        self.assertEqual(exercise(CANDIDATE, *args), expected)

    def test_cli(self):
        with socket.socket() as closed, tempfile.TemporaryDirectory() as directory:
            closed.bind((HOST, 0))
            target = [HOST, str(closed.getsockname()[1])]
            cases = [
                [], ["--help"], ["-e"], ["-nv?"], ["-w"], ["-S"], [HOST],
                ["-U"], ["-UF", directory + "/missing"], ["-Uv", directory + "/missing"],
                ["-V", "1"], ["-T", "nonsense"], ["-T", "256"], ["-w", "-1"],
                ["-w", "0.5"], ["-i", "-1"], ["-q", "bad"], ["-M", "256"],
                ["-m", "-1"], ["-O", "0"], ["-I", "0"], ["-W", "0"],
                ["-w", "2147484"], ["-n", HOST, "65536"], ["-n", HOST, "0"],
                ["-n", HOST, "bad"], ["-n", HOST, "65536-65537"],
                ["-n", HOST, "999999999999999999999999999999999999"],
                ["-n", *target, "-zv"], ["-nvz", "--", *target],
                ["-nk", *target], ["-nlz", *target], ["-n", *target],
                ["-nv", *target], ["-6n", *target], ["-nz", "localhost", target[1]],
            ]
            for args in cases:
                with self.subTest(args=args):
                    self.compare(cli, args)

    def test_help(self):
        expected = cli(REFERENCE, ["-h"])
        actual = cli(CANDIDATE, ["-h"])
        if os.environ.get("STRICT_HELP") == "1":
            self.assertEqual(actual, expected)
        self.assertEqual(actual[:2], expected[:2])
        self.assertEqual(actual[:2], (0, b""))
        usage = cli(REFERENCE, [])[2]

        def options(text):
            header, summary = text.split(usage, 1)
            self.assertIn(b"1.229-1", header)
            return sorted(re.findall(rb"(?<!\S)-([A-Za-z46])(?=\s)", summary))

        self.assertEqual(options(actual[2]), options(expected[2]))

    def test_socket_options(self):
        with socket.socket() as closed:
            port = str(bind(closed)[1])
            for flags in [
                ["-b"], ["-D"], ["-Z"], ["-S"], ["-M0"], ["-I1073741825"],
                ["-T0x10"], ["-Tef"], ["-Tcs3"], ["-Taf43"], ["-M64", "-m1"],
                ["-p0", "-s", HOST], ["-6"], ["-w0"], ["-w1"],
                ["-x", "127.0.0.1", "-u"], ["-k"], ["-i4294967296"],
            ]:
                with self.subTest(flags=flags):
                    self.compare(cli, [*flags, "-nzv", HOST, port])

    def test_datagram_line_boundaries(self):
        def client(binary, flags):
            with socket.socket(type=socket.SOCK_DGRAM) as peer:
                addr = bind(peer)
                with command(binary, ["-un", "-q0", *flags, *destination(addr)]) as process:
                    result = finish(process, b"a\nb\r\n\nend")
                    packets = []
                    while select.select([peer], [], [], 0)[0]:
                        packets.append(peer.recv(1024))
                    return result, packets

        for flags in ([], ["-C"], ["-v"]):
            with self.subTest(flags=flags):
                self.compare(client, flags)

    def test_interval(self):
        def interval(binary):
            with stream(binary, ["-i1"]) as (process, peer):
                send_input(process, b"one\ntwo\n")
                start = time.monotonic()
                self.assertEqual(peer.recv(4, socket.MSG_WAITALL), b"one\n")
                self.assertLess(time.monotonic() - start, 0.7)
                self.assertEqual(peer.recv(4, socket.MSG_WAITALL), b"two\n")
                self.assertTrue(0.8 < time.monotonic() - start < 1.8)
                peer.shutdown(socket.SHUT_WR)
                return finish(process)

        self.compare(interval)

    def test_abstract_unix(self):
        def abstract(binary):
            path = "@bloodcat-" + os.urandom(8).hex()
            with socket.socket(socket.AF_UNIX) as peer:
                peer.bind("\0" + path[1:])
                peer.listen()
                peer.settimeout(TIMEOUT)
                with command(binary, ["-UN", path]) as process, peer.accept()[0] as conn:
                    conn.settimeout(TIMEOUT)
                    send_input(process)
                    payload = read_all(conn)
                    conn.sendall(REPLY)
                    conn.shutdown(socket.SHUT_WR)
                    return finish(process), payload

        self.compare(abstract)

    def test_signed_tcp(self):
        @contextmanager
        def signed(binary, args, synthetic):
            master, slave = pty.openpty()
            original = termios.tcgetattr(slave)

            def take_terminal():
                os.setsid()
                fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

            try:
                with subprocess.Popen(
                    [binary, "-SnN", *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, pass_fds=(slave,), preexec_fn=take_terminal,
                ) as process:
                    try:
                        self.assertTrue(select.select([master], [], [], TIMEOUT)[0])
                        self.assertEqual(os.read(master, 128), b"TCP MD5SIG password: ")
                        self.assertFalse(termios.tcgetattr(slave)[3] & termios.ECHO)
                        os.write(master, synthetic + b"\n")
                        yield process
                        self.assertEqual(termios.tcgetattr(slave), original)
                    finally:
                        if process.poll() is None:
                            process.kill()
            finally:
                os.close(master)
                os.close(slave)

        for server, client in [(REFERENCE, CANDIDATE), (CANDIDATE, REFERENCE)]:
            with self.subTest(server=server):
                with socket.socket() as reservation:
                    port = str(bind(reservation)[1])
                synthetic = os.urandom(12).hex().encode()
                with signed(server, ["-lv", HOST, port], synthetic) as listener:
                    self.assertTrue(select.select([listener.stderr], [], [], TIMEOUT)[0])
                    self.assertTrue(listener.stderr.readline().startswith(b"Listening on"))
                    send_input(listener, REPLY)
                    with signed(client, ["-w2", HOST, port], synthetic) as connection:
                        self.assertEqual(finish(connection, DATA), (0, REPLY, b""))
                    self.assertEqual(finish(listener)[:2], (0, DATA))

    def test_scan(self):
        with scan_ports() as (opened, port, closed):
            def scan(binary, args):
                result = cli(binary, args)
                self.assertTrue(select.select([opened], [], [], 0)[0], result)
                with opened.accept()[0] as peer:
                    peer.settimeout(TIMEOUT)
                    return result, read_all(peer)

            for args in [
                ["-nz", HOST, str(port)], ["-nvz", HOST, str(port), str(closed)],
                ["-nvz", HOST, f"{closed}-{port}"],
                ["-nvz", HOST, f"{port}-{closed}"],
                ["-nrz", HOST, str(port)], ["-nvz", "-T", "lowdelay", HOST, str(port)],
            ]:
                with self.subTest(args=args):
                    self.compare(scan, args)

    def test_udp_scan(self):
        with socket.socket(type=socket.SOCK_DGRAM) as server:
            server.bind((HOST, 0))

            def scan(binary):
                result = cli(binary, ["-nuzvw1", HOST, str(server.getsockname()[1])])
                packets = []
                while select.select([server], [], [], 0)[0]:
                    packets.append(server.recv(1024))
                return result, packets

            self.compare(scan)

    def test_service_name(self):
        # Reserve the service port before either program tries it.
        with socket.socket() as server:
            for name in ["http-alt", "git", "xmpp-client", "sip", "x11"]:
                try:
                    port = socket.getservbyname(name, "tcp")
                    server.bind((HOST, port))
                    break
                except OSError:
                    continue
            else:
                self.skipTest("No known unprivileged service port free on loopback")
            server.listen()
            server.settimeout(TIMEOUT)
            for flag in ["-z", "-nz"]:
                def named(binary):
                    result = cli(binary, [flag, HOST, name])
                    with server.accept()[0]:
                        return result

                self.compare(named)

    def test_udp_keep_open(self):
        def listen(binary):
            with socket.socket(type=socket.SOCK_DGRAM) as reservation:
                addr = bind(reservation)
            with command(binary, ["-nulkdW1", *destination(addr)]) as process:
                for data in (b"first", b"second"):
                    with socket.socket(type=socket.SOCK_DGRAM) as peer:
                        bind(peer)
                        for _ in range(20):
                            peer.sendto(data, addr)
                            if select.select([process.stdout], [], [], 0.1)[0]:
                                break
                        else:
                            self.fail("Listener did not receive data")
                        self.assertEqual(process.stdout.read(len(data)), data)
                process.terminate()
                return finish(process)

        self.compare(listen)

    def test_stream(self):
        def exchange(binary, family, listen, flags):
            with stream(binary, ["-N", *flags], family, listen) as (process, peer):
                send_input(process)
                payload = read_all(peer)
                peer.sendall(REPLY)
                peer.shutdown(socket.SHUT_WR)
                return finish(process), payload

        for family in (socket.AF_INET, socket.AF_INET6, socket.AF_UNIX):
            for listen in (False, True):
                with self.subTest(family=family, listen=listen):
                    self.compare(exchange, family, listen, [])
        for flags in [["-C"], ["-s", HOST, "-p", "0"], ["-I4096", "-O4096", "-M64", "-m1"]]:
            with self.subTest(flags=flags):
                self.compare(exchange, socket.AF_INET, False, flags)

    def test_eof(self):
        def exchange(binary, flags):
            with stream(binary, flags) as (process, peer):
                send_input(process, b"x")
                first = peer.recv(1) if "-d" not in flags else b""
                # Default EOF leaves the write side open. -N and -q0 do not.
                readable = bool(select.select([peer], [], [], 0.2)[0])
                peer.sendall(REPLY)
                peer.shutdown(socket.SHUT_WR)
                return finish(process), first, readable, read_all(peer)

        for flags in ([], ["-N"], ["-q0"], ["-q-1"], ["-d"]):
            with self.subTest(flags=flags):
                self.compare(exchange, flags)

    def test_peer_eof(self):
        def exchange(binary):
            with stream(binary, []) as (process, peer):
                peer.sendall(REPLY)
                peer.shutdown(socket.SHUT_WR)
                self.assertTrue(select.select([process.stdout], [], [], TIMEOUT)[0])
                first = os.read(process.stdout.fileno(), len(REPLY))
                return first, finish(process, DATA), read_all(peer)

        self.compare(exchange)

    def test_telnet(self):
        def exchange(binary):
            with stream(binary, ["-t"]) as (process, peer):
                peer.sendall(b"\xff\xfb\x01\xff\xfd\x03")
                peer.shutdown(socket.SHUT_WR)
                return finish(process), read_all(peer)

        self.compare(exchange)

    def test_timeout(self):
        def timed(binary, flag):
            with stream(binary, [flag]) as (process, peer):
                start = time.monotonic()
                if flag == "-q1":
                    peer.shutdown(socket.SHUT_WR)
                result = finish(process, b"")
                elapsed = time.monotonic() - start
                self.assertGreaterEqual(elapsed, 0.8)
                self.assertLess(elapsed, 1.8)
                return result

        for flag in ("-w1", "-q1"):
            with self.subTest(flag=flag):
                self.compare(timed, flag)

    def test_idle_timeout_with_backpressure(self):
        def stalled(binary):
            with stream(binary, ["-d", "-w1"]) as (process, peer):
                capacity = fcntl.fcntl(process.stdout.fileno(), fcntl.F_GETPIPE_SZ)
                # Debian can block on a single 16 KiB write into a narrower pipe.
                if capacity < 16384:
                    self.skipTest("Reference requires a pipe with room for one network chunk")
                peer.sendall(bytes(capacity * 2))
                process.wait(timeout=2.5)
                return finish(process)

        self.compare(stalled)

    def test_datagram(self):
        def exchange(binary, family):
            with tempfile.TemporaryDirectory() as directory, socket.socket(
                family, socket.SOCK_DGRAM
            ) as peer:
                addr = bind(peer, directory)
                peer.settimeout(TIMEOUT)
                args = ["-nuW1", "-w2"]
                if family == socket.AF_UNIX:
                    args.extend(["-s", directory + "/client"])
                with command(binary, args + destination(addr)) as process:
                    send_input(process)
                    payload, client = peer.recvfrom(1024)
                    peer.sendto(REPLY, client)
                    self.assertTrue(select.select([process.stdout], [], [], TIMEOUT)[0])
                    process.wait(timeout=1)
                    return finish(process), payload

        for family in (socket.AF_INET, socket.AF_INET6, socket.AF_UNIX):
            with self.subTest(family=family):
                self.compare(exchange, family)

    def test_udp_listener(self):
        def listen(binary):
            with socket.socket(type=socket.SOCK_DGRAM) as reservation:
                addr = bind(reservation)
            with socket.socket(type=socket.SOCK_DGRAM) as peer, command(
                binary, ["-nuldW1", *destination(addr)]
            ) as process:
                deadline = time.monotonic() + TIMEOUT
                while process.poll() is None and time.monotonic() < deadline:
                    peer.sendto(DATA, addr)
                    if select.select([process.stdout], [], [], 0.05)[0]:
                        break
                return finish(process)

        self.compare(listen)

    def test_keep_open(self):
        def listen(binary):
            with socket.socket() as reservation:
                host, port = bind(reservation)
            with command(binary, ["-nlkd", "-s", host, "-p", str(port)]) as process:
                for value in (b"A", b"B"):
                    with connect(socket.AF_INET, (host, port), process) as peer:
                        peer.sendall(value)
                        peer.shutdown(socket.SHUT_WR)
                        self.assertEqual(read_all(peer), b"")
                    self.assertTrue(select.select([process.stdout], [], [], TIMEOUT)[0])
                    self.assertEqual(process.stdout.read(1), value)
                process.terminate()
                return finish(process)

        self.compare(listen)

    def test_fd_pass(self):
        def transfer(binary):
            with socket.create_server((HOST, 0)) as server:
                server.settimeout(TIMEOUT)
                sender, receiver = socket.socketpair()
                args = ["-nF", *destination(server.getsockname())]
                with sender, receiver, command(binary, args, sender) as process:
                    receiver.settimeout(TIMEOUT)
                    fds = array.array("i")
                    data, control, _, _ = receiver.recvmsg(1, socket.CMSG_SPACE(fds.itemsize))
                    for level, kind, value in control:
                        if (level, kind) == (socket.SOL_SOCKET, socket.SCM_RIGHTS):
                            fds.frombytes(value)
                    self.assertEqual(len(fds), 1)
                    with socket.socket(fileno=fds[0]) as passed, server.accept()[0] as peer:
                        passed.sendall(DATA)
                        passed.shutdown(socket.SHUT_WR)
                        peer.settimeout(TIMEOUT)
                        return finish(process), data, read_all(peer)

        self.compare(transfer)


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    REFERENCE, CANDIDATE = (str(Path(path).absolute()) for path in sys.argv[1:3])
    unittest.main(argv=[sys.argv[0], *sys.argv[3:]], verbosity=2)
