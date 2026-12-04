"""Run Family Hub's two HTTP servers in one process.

* MAIN_PORT (8000): the full app + UI. Only reachable through HA Ingress,
  which handles authentication.
* DEVICE_PORT (8099): the small device API for paired displays on the LAN.
  Exposed on the host via config.yaml `ports`. Token-authenticated.
"""
import asyncio
import os

import uvicorn


async def main() -> None:
    main_port = int(os.environ.get("MAIN_PORT", "8000"))
    device_port = int(os.environ.get("DEVICE_PORT", "8099"))

    # Importing app.main runs schema setup once, before either server starts.
    from app.main import app
    from app.devices import device_app

    servers = [
        uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=main_port, log_level="info")),
        uvicorn.Server(uvicorn.Config(device_app, host="0.0.0.0", port=device_port, log_level="info")),
    ]
    await asyncio.gather(*(s.serve() for s in servers))


if __name__ == "__main__":
    asyncio.run(main())
