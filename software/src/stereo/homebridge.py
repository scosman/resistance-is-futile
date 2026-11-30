"""`HomebridgeRest`: the Homebridge UI's REST API, for the outdoor smart plug (`PlugSwitch`) and
doctor. The plug is a TP-Link in Homebridge, addressed by its accessory `uniqueId`."""

import logging
from collections.abc import Sequence

import httpx

from stereo.outdoor import PlugError

log = logging.getLogger("stereo.homebridge")


class HomebridgeRest:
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

    async def switch(self, accessory_id: str, on: bool) -> None:
        """Sets the accessory's `On` characteristic. Raises PlugError for anything but a 2xx
        answer."""
        response = await self._request(
            "PUT",
            f"/api/accessories/{accessory_id}",
            json={"characteristicType": "On", "value": on},
        )
        if not response.is_success:
            raise PlugError(f"set On={on} on {accessory_id}: HTTP {response.status_code}")

    async def check(self, accessory_ids: Sequence[str]) -> str | None:
        """For doctor: None if the token works and every accessory exists, else the problem."""
        try:
            auth = await self._request("GET", "/api/auth/check")
            if auth.status_code == 401:
                return "HOMEBRIDGE_TOKEN rejected (401)"
            if not auth.is_success:
                return f"/api/auth/check answered HTTP {auth.status_code}"
            missing = []
            for accessory in accessory_ids:
                if not (await self._request("GET", f"/api/accessories/{accessory}")).is_success:
                    missing.append(accessory)
        except PlugError as e:
            return str(e)
        return f"no such accessory: {', '.join(missing)}" if missing else None

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, path: str, **kwargs: object) -> httpx.Response:
        if not self._token:
            raise PlugError("HOMEBRIDGE_TOKEN is not set in .env")
        try:
            return await self._http.request(method, path, **kwargs)  # type: ignore[arg-type]
        except httpx.HTTPError as e:
            raise PlugError(f"{method} {path}: {str(e) or type(e).__name__}") from e
