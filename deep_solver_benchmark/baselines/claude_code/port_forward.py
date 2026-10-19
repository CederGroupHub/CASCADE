#!/usr/bin/env python3
# Copy of docker/port_forward.py (the Docker build context of this baseline
# image is this directory, so the file is duplicated here).
"""Minimal stdlib TCP port forwarder:
port_forward.py <listen_port> <host> <port> [listen_host (default 127.0.0.1)]
"""
import asyncio
import sys


async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except Exception:
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def handle(client_r, client_w, host, port):
    try:
        remote_r, remote_w = await asyncio.open_connection(host, port)
    except Exception:
        client_w.close()
        return
    await asyncio.gather(pipe(client_r, remote_w), pipe(remote_r, client_w))


async def main():
    listen_port, host, port = int(sys.argv[1]), sys.argv[2], int(sys.argv[3])
    listen_host = sys.argv[4] if len(sys.argv) > 4 else "127.0.0.1"
    server = await asyncio.start_server(
        lambda r, w: handle(r, w, host, port), listen_host, listen_port)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
