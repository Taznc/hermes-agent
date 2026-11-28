"""A loopback fake Mattermost server plus a gateway-loop thread, for native-card tests.

The fake speaks the REST calls the adapter and ``hermes_fork.mattermost_native`` make (posts,
patch, files, dialogs/open) and relays clicks/dialog submissions to the integration URL exactly as
the Mattermost server does: it looks the action up by id in the stored post, POSTs the stored
context, and applies the ``update`` the integration returns.
"""
from __future__ import annotations

import asyncio
import socket
import threading
from types import SimpleNamespace

import aiohttp
from aiohttp import web


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class FakeMattermost:
    def __init__(self):
        self.posts: dict[str, dict] = {}
        self.created: list[dict] = []
        self.patches: list[tuple[str, dict]] = []
        self.dialogs: list[dict] = []
        self.uploads: list[str] = []

    def app(self):
        app = web.Application()
        app.router.add_get("/api/v4/posts/{id}", self._get)
        app.router.add_post("/api/v4/posts", self._create)
        app.router.add_put("/api/v4/posts/{id}/patch", self._patch)
        app.router.add_post("/api/v4/actions/dialogs/open", self._dialog)
        app.router.add_post("/api/v4/files", self._upload)
        return app

    async def _get(self, request):
        post = self.posts.get(request.match_info["id"], {})
        return web.json_response({"id": request.match_info["id"], "root_id": post.get("root_id", "")})

    async def _create(self, request):
        body = await request.json()
        post = {**body, "id": f"post{len(self.created) + 1}"}
        self.posts[post["id"]] = post
        self.created.append(post)
        return web.json_response(post, status=201)

    async def _patch(self, request):
        body = await request.json()
        post = self.posts[request.match_info["id"]]
        post.update(body)
        self.patches.append((post["id"], body))
        return web.json_response(post)

    async def _dialog(self, request):
        self.dialogs.append(await request.json())
        return web.json_response({"status": "OK"})

    async def _upload(self, request):
        form = await request.post()
        self.uploads.append(form["files"].filename)
        return web.json_response({"file_infos": [{"id": f"file{len(self.uploads)}"}]}, status=201)

    # -- the server's side of an interaction ------------------------------------------------------

    def action(self, post_id: str, action_id: str) -> dict:
        for attachment in self.posts[post_id]["props"]["attachments"]:
            for action in attachment.get("actions") or []:
                if action["id"] == action_id:
                    return action
        raise KeyError(f"no action {action_id!r} on {post_id}: "
                       f"{[a['id'] for att in self.posts[post_id]['props']['attachments'] for a in att.get('actions') or []]}")

    def action_ids(self, post_id: str) -> list[str]:
        return [a["id"] for att in self.posts[post_id]["props"].get("attachments") or []
                for a in att.get("actions") or []]

    async def click(self, post_id: str, action_id: str = "", *, user_id="u1", selected=None, context=None,
                    action=None):
        """Relay a click. ``action`` replays a previously captured action (a stale client, or a
        retry after the card was rewritten without buttons)."""
        action = action or self.action(post_id, action_id)
        ctx = dict(context if context is not None else action["integration"]["context"])
        if selected is not None:
            ctx["selected_option"] = selected
        body = {"user_id": user_id, "user_name": "josh", "post_id": post_id, "trigger_id": "trigger-1",
                "channel_id": self.posts[post_id]["channel_id"], "type": action["type"], "context": ctx}
        async with aiohttp.ClientSession() as session:
            async with session.post(action["integration"]["url"], json=body) as resp:
                reply = await resp.json()
        if isinstance(reply.get("update"), dict):
            self.posts[post_id].update(reply["update"])
        return reply

    async def submit(self, dialog: dict, submission: dict, *, user_id="u1", cancelled=False):
        body = {"type": "dialog_submission", "callback_id": dialog["dialog"]["callback_id"],
                "state": dialog["dialog"]["state"], "user_id": user_id, "user_name": "josh",
                "channel_id": "ch1", "submission": submission, "cancelled": cancelled}
        async with aiohttp.ClientSession() as session:
            async with session.post(dialog["url"], json=body) as resp:
                return await resp.json()


class Harness:
    """Gateway loop thread + fake server + a real ``MattermostAdapter`` pointed at it."""

    def __init__(self, *, callbacks=True):
        from gateway.config import PlatformConfig
        from plugins.platforms.mattermost.adapter import MattermostAdapter
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self._thread.start()
        self.fake = FakeMattermost()
        self._runner, port = self.run(self._start())
        self.adapter = MattermostAdapter(PlatformConfig(
            enabled=True, token="test-token", extra={"url": f"http://127.0.0.1:{port}", "reply_mode": "thread"}))
        self.adapter._session = self.run(self._session())
        self.adapter._bot_user_id = "bot1"
        self.adapter.set_authorization_check(lambda user_id, *_a, **_k: user_id == "u1")
        self.callback_port = free_port()
        self.config = {"fork": {"mattermost_native": (
            {"callback_url": f"http://127.0.0.1:{self.callback_port}"} if callbacks else {})}}

    async def _start(self):
        runner = web.AppRunner(self.fake.app())
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        return runner, site._server.sockets[0].getsockname()[1]

    @staticmethod
    async def _session():
        return aiohttp.ClientSession()

    def run(self, coro, timeout=15):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def turn(self, *, platform=None, user_id="u1", session_key="sk1"):
        from gateway.config import Platform
        ctx = SimpleNamespace(
            source=SimpleNamespace(platform=platform or Platform.MATTERMOST, user_id=user_id),
            _status_adapter=self.adapter, _status_chat_id="ch1",
            _status_thread_metadata={"thread_id": "root1"}, session_key=session_key)
        return SimpleNamespace(_ctx=ctx, _schedule=lambda coro, _msg: asyncio.run_coroutine_threadsafe(coro, self.loop))

    def close(self):
        from hermes_fork.mattermost_native.callbacks import stop_listener
        self.run(stop_listener())
        self.run(self.adapter._session.close())
        self.run(self._runner.cleanup())
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=5)
