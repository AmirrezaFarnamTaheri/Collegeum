"""Bounded robots checks for newly reviewed official vacancy sources."""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from ...ingest.http import _safe_robots_lines
from ..http import FetchError, HttpClient


class PublicAccess:
    """Stop a source's requests to a denied host, including concurrent details."""

    def __init__(self, http: HttpClient, *,
                 user_agent: str = "Collegeum/1.0 (official vacancy monitor)"):
        self.http = http
        self.user_agent = user_agent
        self._robots: dict[str, RobotFileParser] = {}
        self._blocked: set[str] = set()
        self._lock = asyncio.Lock()

    async def _permit(self, url: str) -> None:
        """Called under the request lock for the original URL and every redirect."""
        parts = urlsplit(url)
        host = parts.netloc.lower()
        if host in self._blocked:
            raise FetchError("Official provider access restricted", status=403)
        if host not in self._robots:
            robot = RobotFileParser()

            async def same_origin(target: str) -> None:
                redirected = urlsplit(target)
                if (redirected.scheme, redirected.netloc.lower()) != (parts.scheme, host):
                    raise FetchError("Official robots redirect leaves source origin", status=403)

            try:
                response = await self.http.request(
                    "GET",
                    f"{parts.scheme}://{host}/robots.txt",
                    headers={"User-Agent": self.user_agent},
                    url_policy=same_origin,
                )
                robot.parse(_safe_robots_lines(response.content))
            except FetchError as exc:
                if exc.status in (404, 410):
                    robot.parse(["User-agent: *", "Allow: /"])
                else:
                    self._blocked.add(host)
                    raise
            except ValueError as exc:
                self._blocked.add(host)
                raise FetchError("Official robots permission unavailable") from exc
            self._robots[host] = robot
        if not self._robots[host].can_fetch("Collegeum", url):
            self._blocked.add(host)
            raise FetchError("Official robots disallows vacancy access", status=403)

    async def request(self, method: str, url: str, **kwargs: Any) -> Any:
        async with self._lock:
            current_host = urlsplit(url).netloc.lower()
            supplied_policy = kwargs.pop("url_policy", None)

            async def permit(target: str) -> None:
                nonlocal current_host
                current_host = urlsplit(target).netloc.lower()
                if supplied_policy is not None:
                    await supplied_policy(target)
                await self._permit(target)

            await permit(url)
            try:
                headers = {
                    **kwargs.pop("headers", {}),
                    "User-Agent": self.user_agent,
                }
                return await self.http.request(
                    method, url, headers=headers, url_policy=permit, **kwargs,
                )
            except FetchError as exc:
                if exc.status in (401, 403, 429) or str(exc) == "access_interstitial":
                    self._blocked.add(current_host)
                raise
