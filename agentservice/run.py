"""Windows-safe entry point. `python -m uvicorn app.main:app` doesn't work
here: psycopg's async mode (used by the LangGraph checkpointer) cannot run
on Windows' default ProactorEventLoop -- confirmed via live testing:
"Psycopg cannot use the 'ProactorEventLoop' to run in async mode."

Just setting asyncio.set_event_loop_policy() before calling uvicorn.run()
is NOT enough -- confirmed via live testing that uvicorn.run()'s own
internal asyncio.run() call still ends up on a ProactorEventLoop regardless
(uvicorn manages its own loop creation). The only fix that actually works:
drive the server ourselves via asyncio.run(..., loop_factory=...) (Python
3.12+), which lets US pick the loop uvicorn's Server.serve() actually runs on.

Run with: python run.py
(Linux/macOS are unaffected -- the win32 branch is a no-op there.)"""
import asyncio
import sys

import uvicorn


async def _serve() -> None:
    config = uvicorn.Config("app.main:app", host="0.0.0.0", port=8000)
    server = uvicorn.Server(config)
    await server.serve()


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.run(_serve(), loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(_serve())
