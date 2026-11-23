#!/usr/bin/env python3
"""
Lightweight LAN Relay for OmniRoute.
Binds to 0.0.0.0:20129 and transparently forwards all traffic to local OmniRoute on 127.0.0.1:20128.
Allows Raspberry Pi 5 to access OmniRoute over LAN without modifying OmniRoute AppImage internals.
"""

import socket
import threading
import sys
import logging

logging.basicConfig(level=logging.INFO, format="%(asctime)s [OmniRoute-Relay] %(message)s")
logger = logging.getLogger("omniroute_relay")

LISTEN_HOST = "0.0.0.0"
LISTEN_PORT = 20129
TARGET_HOST = "127.0.0.1"
TARGET_PORT = 20128


SOCKET_TIMEOUT_SEC = 120.0


def pipe_sockets(source: socket.socket, destination: socket.socket):
    try:
        while True:
            data = source.recv(8192)
            if not data:
                break
            destination.sendall(data)
    except Exception:
        pass
    finally:
        try:
            destination.shutdown(socket.SHUT_WR)
        except Exception:
            pass


def handle_client(client_sock: socket.socket, client_addr):
    target_sock = None
    # Retry briefly on ConnectionRefusedError so requests sent while OmniRoute is waking from sleep succeed seamlessly
    import time
    t_end = time.monotonic() + 12.0
    last_err = None
    while time.monotonic() < t_end:
        try:
            target_sock = socket.create_connection((TARGET_HOST, TARGET_PORT), timeout=5.0)
            break
        except ConnectionRefusedError as e:
            last_err = e
            time.sleep(0.35)
        except Exception as e:
            last_err = e
            break

    if target_sock is None:
        logger.error(f"Failed to connect to local OmniRoute on {TARGET_HOST}:{TARGET_PORT}: {last_err}")
        try:
            client_sock.close()
        except Exception:
            pass
        return

    try:
        client_sock.settimeout(SOCKET_TIMEOUT_SEC)
        target_sock.settimeout(SOCKET_TIMEOUT_SEC)

        # Bi-directional piping in background daemon threads; join before closing FDs
        t1 = threading.Thread(target=pipe_sockets, args=(client_sock, target_sock), daemon=True)
        t2 = threading.Thread(target=pipe_sockets, args=(target_sock, client_sock), daemon=True)
        t1.start()
        t2.start()
        t1.join()
        t2.join()
    finally:
        for sock in (client_sock, target_sock):
            try:
                sock.close()
            except Exception:
                pass


def main():
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

    try:
        server.bind((LISTEN_HOST, LISTEN_PORT))
        server.listen(128)
        logger.info(f"🚀 OmniRoute LAN Relay active on {LISTEN_HOST}:{LISTEN_PORT} -> forwarding to {TARGET_HOST}:{TARGET_PORT}")
        logger.info(f"Raspberry Pi can connect to: http://192.168.50.210:{LISTEN_PORT}/v1")
    except Exception as e:
        logger.error(f"Failed to bind relay to port {LISTEN_PORT}: {e}")
        sys.exit(1)

    try:
        while True:
            client_sock, client_addr = server.accept()
            threading.Thread(target=handle_client, args=(client_sock, client_addr), daemon=True).start()
    except KeyboardInterrupt:
        logger.info("Relay stopped.")
    finally:
        server.close()


if __name__ == "__main__":
    main()
