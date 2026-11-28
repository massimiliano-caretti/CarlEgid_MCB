"""
Relay of the "limited" sandbox network, run INSIDE the sandbox before the command (engine/sandbox/network/proxy.py).

    python -I net_relay.py <proxy unix socket> <CA certificate | -> -- <command> [arguments...]

The sandbox has its own network namespace with only a loopback (bubblewrap --unshare-net): this relay listens on
127.0.0.1:<free port> of that loopback and forwards every connection to the Unix socket of CarlEgid's filtering proxy
(a Unix socket bound into the sandbox is the only way out). The command runs as a child with HTTP_PROXY /
HTTPS_PROXY pointing at the relay and the certificate variables pointing at the proxy's CA certificate; its exit
code (or 128 + signal) becomes the relay's. Signals sent to the relay are passed on to the command.

Standard library only, no import of CarlEgid: it runs with `python -I` in the sandbox.
"""

import os
import signal
import socket
import subprocess
import sys
import threading

BUFFER = 65536
PROXY_VARIABLES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy",
                   "npm_config_proxy", "npm_config_https_proxy", "YARN_HTTP_PROXY", "YARN_HTTPS_PROXY")
NO_PROXY = "localhost,127.0.0.1,::1"
# Certificate stores honoured by the common tools (a tool with its own store fails the handshake: fails closed)
CA_VARIABLES = ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "PIP_CERT", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS",
                "GIT_SSL_CAINFO", "CARGO_HTTP_CAINFO", "npm_config_cafile", "AWS_CA_BUNDLE", "UV_NATIVE_TLS")


def _pump(source: socket.socket, target: socket.socket) -> None:
    try:
        while True:
            data = source.recv(BUFFER)
            if not data:
                break
            target.sendall(data)
    except OSError:
        pass
    finally:
        try:
            target.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def _serve(client: socket.socket, socket_path: str) -> None:
    upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        upstream.connect(socket_path)
    except OSError:
        client.close()
        upstream.close()
        return
    back = threading.Thread(target=_pump, args=(upstream, client), daemon=True)
    back.start()
    _pump(client, upstream)
    back.join()
    client.close()
    upstream.close()


def _accept(listener: socket.socket, socket_path: str) -> None:
    while True:
        try:
            client, _ = listener.accept()
        except OSError:
            return
        threading.Thread(target=_serve, args=(client, socket_path), daemon=True).start()


def environment(port: int, ca_file: str | None, base: dict | None = None) -> dict:
    """The command's environment: the proxy variables, the CA certificate, CARLEGID_NETWORK=limited."""
    env = dict(os.environ if base is None else base)
    address = f"http://127.0.0.1:{port}"
    for name in PROXY_VARIABLES:
        env[name] = address
    env["NO_PROXY"] = env["no_proxy"] = NO_PROXY
    if ca_file:
        for name in CA_VARIABLES:
            env[name] = "true" if name == "UV_NATIVE_TLS" else ca_file
    env["CARLEGID_NETWORK"] = "limited"
    return env


def main(argv: list[str]) -> int:
    if len(argv) < 5 or argv[3] != "--":
        sys.stderr.write("usage: net_relay.py SOCKET CA|- -- COMMAND...\n")
        return 2
    socket_path, ca_file, command = argv[1], (None if argv[2] == "-" else argv[2]), argv[4:]
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    threading.Thread(target=_accept, args=(listener, socket_path), daemon=True).start()
    try:
        child = subprocess.Popen(command, env=environment(listener.getsockname()[1], ca_file))
    except OSError as exc:
        sys.stderr.write(f"{command[0]}: {exc.strerror or exc}\n")
        return 127
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGQUIT):
        signal.signal(number, lambda received, _frame: child.send_signal(received))
    while True:
        try:
            code = child.wait()
            break
        except InterruptedError:
            continue
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.stdout.flush()
    os._exit(main(sys.argv))
