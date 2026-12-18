#!/usr/bin/env python3
"""
Lightweight LAN Relay for OmniRoute.
Binds to 0.0.0.0:20129 and transparently forwards all traffic to local OmniRoute on 127.0.0.1:20128.
Allows edge devices (e.g. ThinkPad) to access OmniRoute over LAN without modifying OmniRoute AppImage internals.
"""

import asyncio
import logging
import sys

logging.basicConfig(level=logging.INFO, format="%(asctime)s [OmniRoute-Relay] %(message)s")
logger = logging.getLogger("omniroute_relay")

LISTEN_HOST = "0.0.0.0"
LISTEN_PORT = 20129
TARGET_HOST = "127.0.0.1"
TARGET_PORT = 20128


async def pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    try:
        while not reader.at_eof():
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except Exception:
        pass
    finally:
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


async def handle_client(client_reader: asyncio.StreamReader, client_writer: asyncio.StreamWriter):
    # Retry briefly on connection failure in case OmniRoute is busy or initializing
    target_reader, target_writer = None, None
    for _ in range(10):
        try:
            target_reader, target_writer = await asyncio.open_connection(TARGET_HOST, TARGET_PORT)
            break
        except Exception:
            await asyncio.sleep(0.3)

    if not target_writer:
        logger.error(f"Failed to connect to local OmniRoute on {TARGET_HOST}:{TARGET_PORT}")
        try:
            client_writer.close()
            await client_writer.wait_closed()
        except Exception:
            pass
        return

    await asyncio.gather(
        pipe(client_reader, target_writer),
        pipe(target_reader, client_writer),
        return_exceptions=True,
    )


async def main():
    server = await asyncio.start_server(handle_client, LISTEN_HOST, LISTEN_PORT, reuse_address=True)
    logger.info(f"🚀 OmniRoute LAN Relay active on {LISTEN_HOST}:{LISTEN_PORT} -> {TARGET_HOST}:{TARGET_PORT}")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Relay stopped.")
