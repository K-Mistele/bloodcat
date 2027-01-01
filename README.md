# Bloodcat

Bloodcat is a Netcat implementation in [Blood](https://github.com/anomalyco/blood) for Linux and macOS. It targets the CLI of [Debian 13 netcat-openbsd 1.229-1](https://manpages.debian.org/trixie/netcat-openbsd/nc.openbsd.1.en.html), not traditional Netcat or Ncat. It does not execute commands or provide TLS.

## Download

Choose an archive from [Releases](https://github.com/K-Mistele/bloodcat/releases) using `uname -sm`. Download `SHA256SUMS` from the same release.

| Host | Archive suffix |
| --- | --- |
| Linux x86-64 | `linux-x86_64.tar.gz` |
| Linux ARM64 (`aarch64`) | `linux-arm64.tar.gz` |
| macOS 15+ Apple Silicon | `macos-arm64.tar.gz` |
| macOS 15+ Intel | `macos-x86_64.tar.gz` |

For example, to verify and unpack the Linux x86-64 archive in an empty directory:

```sh
archive=bloodcat-v0.1.0-linux-x86_64.tar.gz
awk -v file="$archive" '$2 == file' SHA256SUMS | shasum -a 256 -c -
gh attestation verify "$archive" --repo K-Mistele/bloodcat
tar -xzf "$archive"
./bloodcat -h
```

The attestation check uses the GitHub CLI. Archives contain `bloodcat`, `LICENSE`, and this README. The Linux builds use glibc on Ubuntu 24.04 and request generic CPU code generation. The macOS builds are ad-hoc signed, not notarized.

## Build

Use Blood 0.0.29 and Clang 16+ on Linux or the Xcode Command Line Tools on an Apple Silicon Mac. The official Linux x86-64 **compiler** requires x86-64-v3. Blood does not ship an Intel Mac compiler: cross-build with `blood build --target x86_64-apple-darwin -o ./bloodcat` on Apple Silicon instead. From the checkout root on a native build host:

```sh
blood test
blood check
blood lint
blood build -o ./bloodcat
./bloodcat -h
```

Help and diagnostics go to stderr. Stdout carries received bytes, except with `-F`, which passes a connected descriptor over a Unix socket.

On macOS, collect the descriptor with `recvmsg` before closing the last copy of the sending control socket. Darwin can otherwise flush a socket that is still in transit. After collection, both directions of the transferred socket work independently of the Bloodcat process.

## Try it on loopback

In one terminal, listen for a single TCP connection:

```sh
printf 'from listener\n' | ./bloodcat -lN 127.0.0.1 45454
```

In a second terminal:

```sh
printf 'from client\n' | ./bloodcat -N 127.0.0.1 45454
```

Each terminal prints the other side's message and exits. By default, stdin EOF alone does **not** shut down the connection. Use `-N` when the peer needs EOF before it replies. For interactive input, end stdin with Ctrl+D on an empty line.

For UDP, start the receiver first:

```sh
./bloodcat -nuldW1 127.0.0.1 45455
```

Then send one datagram:

```sh
printf 'hello\n' | ./bloodcat -nu -q0 127.0.0.1 45455
```

**Specify a loopback address for local tests.** Like Debian Netcat, `-l PORT` listens on a wildcard address. Traffic is plaintext. Only connect to systems you are authorized to use. HTTP CONNECT proxy credentials use Basic authentication, not encryption.

## Options

| Flags | Behavior |
| --- | --- |
| `-4`, `-6`, `-u`, `-U`, `-Z` | IPv4 or IPv6, datagrams, Unix sockets (including Linux `@` abstract names), or kernel DCCP |
| `-l`, `-k`, `-s`, `-p` | Listen, accept repeatedly, or set source address and port |
| `-n`, `-v`, `-r`, `-z` | Numeric addresses, verbose output, shuffle destination ports, or check ports without a relay |
| `-N`, `-q`, `-d`, `-w`, `-W`, `-i` | Half-close on EOF, quit delay, ignore stdin, timeout, receive limit, or line interval |
| `-C`, `-t` | Translate outgoing bare LF to CRLF or reject Telnet option negotiation |
| `-I`, `-O`, `-M`, `-m`, `-T`, `-b`, `-D` | Buffer sizes, TTL/hop limits, traffic class, broadcast permission, or socket debugging |
| `-X`, `-x`, `-P` | SOCKS4, SOCKS5 (default), or HTTP CONNECT proxy, address and optional HTTP user |
| `-S`, `-F`, `-V`, `-h` | Kernel TCP MD5 option, descriptor passing, alternate routing table (unsupported on Debian), or help |

Use a numeric port, a service name from `/etc/services`, or a list of ports and inclusive ranges. `-w` does not time out a TCP listener waiting to accept. It applies to the outbound connection and idle relay, not proxy negotiation. `-k -u` accepts datagrams from multiple senders without choosing a single reply address.

## Checks

The [build workflow](.github/workflows/release.yml) runs on pull requests, pushes to main and version tags. It tests the extracted binary on each matching OS and architecture, including Intel macOS. To repeat the native socket tests locally:

```sh
python3 tests/release_smoke.py ./bloodcat
BLOODCAT="$PWD/bloodcat" python3 tests/fdpass.py
```

The standalone tests use Python 3.10+ and local peers. The differential suite takes a Debian `nc.openbsd` executable as its first argument. On Debian 13 with `netcat-openbsd` installed:

```sh
python3 tests/loopback.py
python3 tests/proxy.py
python3 tests/fdpass.py
python3 tests/debian_compat.py /usr/bin/nc.openbsd ./bloodcat
```

The suite starts both programs as `nc`, compares exit codes, bytes, error messages and timing, and uses synthetic data in private pseudo-terminals for credential prompts. Help must cover the same switches and usage and use the same stream and exit status. `STRICT_HELP=1` also compares the full help text and will report the intentional Bloodcat branding and wording difference.

## Compatibility limits

- macOS rejects Linux abstract Unix names (`@name`), DCCP (`-Z`), TCP MD5 (`-S`) and minimum TTL (`-m`). On Linux these features and socket debugging depend on the host kernel and permissions. Descriptor transfer (`-F`) uses platform-specific 64-bit `sendmsg` layouts.
- The tests exercise loopback, not live infrastructure. DNS order, configured service databases, arbitrary option combinations, privileged settings, and timing under load can differ. `-r` shuffles remote ports, not a range of local bind ports.
- Bloodcat does not echo an HTTP proxy's status line after sending credentials. A malicious proxy could otherwise reflect them into stderr.
- Unix socket files are not unlinked before binding. Remove a stale socket you own before reusing its name.

## License

[MIT](LICENSE) © 2026 k-mistele.
