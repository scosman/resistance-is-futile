"""`HaRest`: Home Assistant's REST API, for the outdoor smart plug (`PlugSwitch`) and doctor."""

import logging
from collections.abc import Sequence

import httpx

from stereo.outdoor import PlugError

log = logging.getLogger("stereo.ha")


class HaRest:
    def __init__(
        self,
        url: str,
        token: str | None,
        *,
        timeout_s: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._token = token
        self._http = httpx.AsyncClient(
            base_url=url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"} if token else {},
            timeout=timeout_s,
            transport=transport,
        )

    async def switch(self, entity_id: str, on: bool) -> None:
        """`switch.turn_on` / `turn_off` (the service domain is the entity's). Raises
        PlugError for anything but a 2xx answer."""
        domain = entity_id.partition(".")[0]
        service = "turn_on" if on else "turn_off"
        response = await self._request(
            "POST", f"/api/services/{domain}/{service}", json={"entity_id": entity_id}
        )
        if not response.is_success:
            raise PlugError(f"{domain}.{service} {entity_id}: HTTP {response.status_code}")

    async def check(self, entity_ids: Sequence[str]) -> str | None:
        """For doctor: None if the token works and every entity exists, else the problem."""
        try:
            api = await self._request("GET", "/api/")
            if api.status_code == 401:
                return "HA_TOKEN rejected (401)"
            if not api.is_success:
                return f"/api/ answered HTTP {api.status_code}"
            missing = []
            for entity in entity_ids:
                if (await self._request("GET", f"/api/states/{entity}")).status_code == 404:
                    missing.append(entity)
        except PlugError as e:
            return str(e)
        return f"no such entity: {', '.join(missing)}" if missing else None

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, path: str, **kwargs: object) -> httpx.Response:
        if not self._token:
            raise PlugError("HA_TOKEN is not set in .env")
        try:
            return await self._http.request(method, path, **kwargs)  # type: ignore[arg-type]
        except httpx.HTTPError as e:
            raise PlugError(f"{method} {path}: {str(e) or type(e).__name__}") from e
