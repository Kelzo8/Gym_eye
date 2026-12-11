"""GymEye server: the phone streams JPEG frames over a WebSocket and gets pose analysis back for each one."""

import argparse
import asyncio
import hashlib
import json
import shutil
import struct
import subprocess
import uuid
import weakref
from pathlib import Path

from aiohttp import WSCloseCode, WSMsgType, web

from gymeye import exercises, library
from gymeye.exercises.model import ANGLE_FEATURES, DURING, SEVERITIES, VIEWS
from gymeye.geometry import FEATURES, JOINTS
from gymeye.pose import DEFAULT_CONFIDENCE, DEFAULT_MODEL, ensure_model
from gymeye.reps import REP_FEATURES
from gymeye.session import Session

STATIC = Path(__file__).parent / "static"
SPEECH_CACHE = Path(__file__).parent / "cache" / "speech"
MAX_SPEECH_CHARS = 160
# Each binary message is a little-endian float64 capture timestamp (ms) followed by the JPEG
HEADER = struct.Struct("<d")


async def session_ws(request: web.Request) -> web.WebSocketResponse:
    name = request.query.get("exercise", "squat")
    if name not in exercises.all_exercises():
        raise web.HTTPNotFound(text=f"unknown exercise {name!r}")
    ws = web.WebSocketResponse(max_msg_size=8 * 1024 * 1024, heartbeat=20)
    await ws.prepare(request)
    request.app["websockets"].add(ws)
    loop = asyncio.get_running_loop()
    session = await loop.run_in_executor(None, Session, name, request.app["model"], request.app["confidence"])
    print(f"session started: {request.remote} ({name})")
    await ws.send_json({"type": "ready", "exercise": session.exercise.info()})
    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                (ts,) = HEADER.unpack_from(msg.data)
                result = await loop.run_in_executor(None, session.process, msg.data[HEADER.size:], ts)
                # The reply doubles as the ack that lets the phone send its next frame
                await ws.send_json(result)
            elif msg.type == WSMsgType.TEXT:
                await ws.send_json(control(session, json.loads(msg.data)))
    finally:
        await loop.run_in_executor(None, session.close)
        print(f"session ended: {request.remote}")
    return ws


async def close_websockets(app: web.Application) -> None:
    # Otherwise shutdown waits for the phone to disconnect, and Ctrl-C appears to hang
    for ws in set(app["websockets"]):
        await ws.close(code=WSCloseCode.GOING_AWAY, message=b"server shutdown")


def control(session: Session, msg: dict) -> dict:
    kind = msg.get("type")
    if kind == "record":
        return {"type": "record", "path": session.set_recording(bool(msg.get("on")))}
    if kind == "summary":
        return {"type": "summary", **session.summary()}
    if kind == "reset":
        session.reset()
        return {"type": "reset"}
    return {"type": "error", "message": f"unknown control message {kind!r}"}


async def speech(request: web.Request) -> web.FileResponse:
    """Cue audio rendered with macOS `say`. Played as a media file, it isn't muted by the iPhone's silent mode."""
    text = request.query.get("text", "").strip()
    if not text or len(text) > MAX_SPEECH_CHARS:
        raise web.HTTPBadRequest(text="text must be 1-160 characters")
    if shutil.which("say") is None:
        raise web.HTTPNotImplemented(text="speech needs macOS `say`")
    path = SPEECH_CACHE / f"{hashlib.sha1(text.encode()).hexdigest()}.m4a"
    if not path.exists():
        SPEECH_CACHE.mkdir(parents=True, exist_ok=True)
        # Unique per request: the page pre-fetches cues, so the same text can be rendered concurrently
        tmp = path.with_name(f"{uuid.uuid4().hex}.tmp.m4a")
        proc = await asyncio.create_subprocess_exec(
            "say", "--file-format=m4af", "--data-format=aac", "-o", str(tmp), "--", text
        )
        if await proc.wait() != 0:
            raise web.HTTPInternalServerError(text="say failed")
        tmp.replace(path)
    return web.FileResponse(path, headers={"Content-Type": "audio/mp4", "Cache-Control": "max-age=86400"})


@web.middleware
async def revalidate_static(request: web.Request, handler):
    # Without this Safari heuristically caches scripts, so a reload can keep running old code
    response = await handler(request)
    if request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


async def list_recordings(request: web.Request) -> web.Response:
    listing = await asyncio.get_running_loop().run_in_executor(None, library.list_recordings)
    return _compressed(web.json_response(listing))


async def get_recording(request: web.Request) -> web.Response:
    detail = await asyncio.get_running_loop().run_in_executor(None, library.recording_detail, request.match_info["name"])
    if detail is None:
        raise web.HTTPNotFound(text="no such recording")
    return _compressed(web.json_response(detail))


async def delete_recording(request: web.Request) -> web.Response:
    if not library.delete_recording(request.match_info["name"]):
        raise web.HTTPNotFound(text="no such recording")
    return web.Response(status=204)


def _compressed(response: web.Response) -> web.Response:
    # A recording's timeline is mostly landmark arrays, which compress ~5x
    response.enable_compression()
    return response


async def list_exercises(request: web.Request) -> web.Response:
    return web.json_response([ex.info() for ex in exercises.all_exercises().values()])


async def exercise_files(request: web.Request) -> web.Response:
    return web.json_response({
        "exercises": [ex.to_dict() for ex in exercises.all_exercises().values()],
        "broken": exercises.broken_files(),
    })


async def exercise_schema(request: web.Request) -> web.Response:
    describe = lambda table: [{"name": k, "unit": u, "description": d} for k, (u, d) in table.items()]
    return web.json_response({
        "features": describe(FEATURES),
        "rep_features": describe(REP_FEATURES),
        "angle_features": list(ANGLE_FEATURES),
        "joints": list(JOINTS),
        "during": list(DURING),
        "views": list(VIEWS),
        "severities": list(SEVERITIES),
    })


def _exercise_or_404(name: str):
    try:
        return exercises.get(name)
    except KeyError:
        raise web.HTTPNotFound(text="no such exercise") from None


async def get_exercise(request: web.Request) -> web.Response:
    return web.json_response(_exercise_or_404(request.match_info["name"]).to_dict())


async def download_exercise(request: web.Request) -> web.Response:
    exercise = _exercise_or_404(request.match_info["name"])
    return web.Response(
        text=json.dumps(exercise.to_dict(), indent=2, ensure_ascii=False) + "\n",
        content_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{exercise.name}.json"'},
    )


async def save_exercise(request: web.Request) -> web.Response:
    replacing = request.match_info.get("name")
    if replacing is not None:
        _exercise_or_404(replacing)
    try:
        data = await request.json()
    except json.JSONDecodeError as err:
        return web.json_response({"errors": [f"not valid JSON: {err}"]}, status=422)
    try:
        exercise = exercises.save(data, replacing=replacing)
    except exercises.ExerciseError as err:
        return web.json_response({"errors": err.errors}, status=422)
    return web.json_response(exercise.to_dict(), status=200 if replacing else 201)


async def delete_exercise(request: web.Request) -> web.Response:
    if not exercises.delete(request.match_info["name"]):
        raise web.HTTPNotFound(text="no such exercise")
    return web.Response(status=204)


def page(name: str):
    async def handler(request: web.Request) -> web.FileResponse:
        return web.FileResponse(STATIC / name, headers={"Cache-Control": "no-cache"})

    return handler


def tailnet_hint(port: int) -> str:
    try:
        status = json.loads(subprocess.run(["tailscale", "status", "--json"], capture_output=True, timeout=3).stdout)
        host = status["Self"]["DNSName"].rstrip(".")
    except Exception:
        host = "<machine>.<tailnet>.ts.net"
    return f"Expose over HTTPS with `tailscale serve --bg {port}`, then open https://{host}/ on your phone"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--model", choices=["lite", "full", "heavy"], default=DEFAULT_MODEL)
    parser.add_argument("--confidence", type=float, default=DEFAULT_CONFIDENCE,
                        help="pose detection/tracking threshold; lower keeps tracking partly hidden people")
    args = parser.parse_args()

    ensure_model(args.model)
    app = web.Application(middlewares=[revalidate_static])
    app["model"] = args.model
    app["confidence"] = args.confidence
    app["websockets"] = weakref.WeakSet()
    app.on_shutdown.append(close_websockets)
    app.add_routes([
        web.get("/", page("index.html")),
        web.get("/app", page("app.html")),
        web.get("/recordings", page("recordings.html")),
        web.get("/exercises", page("exercises.html")),
        web.get("/settings", page("settings.html")),
        web.get("/manifest.webmanifest", page("manifest.webmanifest")),
        web.get("/api/exercises", list_exercises),
        web.post("/api/exercises", save_exercise),
        web.get("/api/exercises/{name}", get_exercise),
        web.put("/api/exercises/{name}", save_exercise),
        web.delete("/api/exercises/{name}", delete_exercise),
        web.get("/api/exercises/{name}/file", download_exercise),
        web.get("/api/exercise-files", exercise_files),
        web.get("/api/exercise-schema", exercise_schema),
        web.get("/api/speech", speech),
        web.get("/api/recordings", list_recordings),
        web.get("/api/recordings/{name}", get_recording),
        web.delete("/api/recordings/{name}", delete_recording),
        web.get("/ws/session", session_ws),
        web.static("/static", STATIC),
    ])
    print(tailnet_hint(args.port))
    web.run_app(app, host=args.host, port=args.port, print=lambda s: print(s.strip()))


if __name__ == "__main__":
    main()
