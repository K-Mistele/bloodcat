# Bloodcat

Bloodcat copies bytes between a TCP connection and standard input and output. It implements a small subset of Netcat in Blood.

## Build and test

Use [Blood 0.0.29](https://github.com/anomalyco/blood/releases/tag/v0.0.29) and Clang 16 or newer. Tested on Linux x86-64 with Clang 18.1.3. Blood is pre-alpha, so newer versions may not compile this code. The `ffi` entry in `package.blood` permits the standard library's POSIX `poll` binding.

Run from the project root:

```sh
blood test
blood check
blood lint
blood build -o ./bloodcat
python3 tests/loopback.py
```

Only the loopback tests require Python (3.8+). They use standard-library TCP peers to check binary transfers, both EOF orders, live exchange, and command-line errors.

## Try it

In one terminal, listen for one connection on `127.0.0.1`:

```sh
printf 'from listener\n' | ./bloodcat -l 45454
```

In another terminal, connect to it:

```sh
printf 'from client\n' | ./bloodcat 127.0.0.1 45454
```

The first terminal prints `from client`, the second prints `from listener`, and both exit. Omit the `printf` pipelines to type messages instead. End input in each terminal with Ctrl+D on an empty line.

## Usage

```text
bloodcat HOST PORT
bloodcat -l [HOST] PORT
bloodcat -h | --help
```

`HOST` can be a hostname or IP address. `PORT` is a decimal integer from 1 to 65535. To listen on a specific local address, use `./bloodcat -l 127.0.0.1 45454`. Avoid exposing the listener to untrusted networks: traffic is plaintext, with no authentication.

Stdin EOF shuts down only the socket's write side. Bloodcat keeps receiving until the peer finishes. If the peer finishes first, Bloodcat can still send until stdin ends. There is no idle timeout. Keep stdout draining, since a blocked output pipe can pause the relay.

Exit codes: `0` for success or help, `1` for network or I/O errors, `2` for invalid arguments. Diagnostics go to stderr. No UDP, repeated accepts, TLS, or command execution.

## License

[MIT](LICENSE) © 2026 k-mistele.
