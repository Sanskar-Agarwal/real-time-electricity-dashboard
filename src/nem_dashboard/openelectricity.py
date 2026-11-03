"""Thin client for the OpenElectricity v4 REST API.

Only the three endpoints the pipeline needs are wrapped. The client handles
the parts that matter when polling every few minutes for hours on end:
request throttling, retries with backoff (honouring ``Retry-After``), the
30-codes-per-request cap on facility queries, and the API's habit of
answering 404 when a query simply matched no rows.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from datetime import datetime
from types import TracebackType
from typing import Any, Self

import httpx

from nem_dashboard import __version__
from nem_dashboard.nem import format_api_datetime

log = logging.getLogger(__name__)

JsonDict = dict[str, Any]
Params = list[tuple[str, str | int | float | bool | None]]

#: The API rejects facility queries naming more than this many facility codes.
MAX_CODES_PER_REQUEST = 30

_RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})
_MAX_BACKOFF_SECONDS = 60.0


class OpenElectricityError(RuntimeError):
    """The API refused a request or kept failing after all retries."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code

    @property
    def is_auth_error(self) -> bool:
        return self.status_code in (401, 403)


def chunked(items: Sequence[str], size: int) -> Iterator[Sequence[str]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


class OpenElectricityClient:
    def __init__(
        self,
        *,
        api_key: str | None,
        base_url: str = "https://api.openelectricity.org.au/v4",
        timeout: float = 30.0,
        max_retries: int = 5,
        min_request_interval: float = 0.5,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], object] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        headers = {"Accept": "application/json", "User-Agent": f"nem-dashboard/{__version__}"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._http = httpx.Client(
            base_url=base_url.rstrip("/") + "/",
            headers=headers,
            timeout=timeout,
            transport=transport,
        )
        self._max_retries = max_retries
        self._min_interval = min_request_interval
        self._sleep = sleep
        self._monotonic = monotonic
        self._last_request_at: float | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    # Endpoints ---------------------------------------------------------------

    def get_facilities(
        self, network: str, *, statuses: Iterable[str] = ("operating",)
    ) -> list[JsonDict]:
        """Facility metadata (location, units, fuel technology) for a network."""
        params: Params = [("network_id", network)]
        params += [("status_id", status) for status in statuses]
        return self._data(self._request("facilities/", params))

    def get_facility_data(
        self,
        network: str,
        facility_codes: Sequence[str],
        metrics: Sequence[str],
        *,
        start: datetime,
        end: datetime | None = None,
        interval: str = "5m",
    ) -> list[JsonDict]:
        """Per-unit time series for many facilities, batched to the API's limit."""
        series: list[JsonDict] = []
        for batch in chunked(facility_codes, MAX_CODES_PER_REQUEST):
            params = self._series_params(metrics, interval, start, end)
            params += [("facility_code", code) for code in batch]
            series += self._data(self._request(f"data/facilities/{network}", params))
        return series

    def get_market(
        self,
        network: str,
        metrics: Sequence[str],
        *,
        start: datetime,
        end: datetime | None = None,
        interval: str = "5m",
    ) -> list[JsonDict]:
        """Market metrics (price, demand, ...) split by network region."""
        params = self._series_params(metrics, interval, start, end)
        params.append(("primary_grouping", "network_region"))
        return self._data(self._request(f"market/network/{network}", params))

    # Plumbing ----------------------------------------------------------------

    @staticmethod
    def _series_params(
        metrics: Sequence[str], interval: str, start: datetime, end: datetime | None
    ) -> Params:
        params: Params = [("metrics", metric) for metric in metrics]
        params += [("interval", interval), ("date_start", format_api_datetime(start))]
        if end is not None:
            params.append(("date_end", format_api_datetime(end)))
        return params

    @staticmethod
    def _data(body: JsonDict) -> list[JsonDict]:
        data = body.get("data") or []
        if not isinstance(data, list):
            raise OpenElectricityError(f"unexpected response shape: data is {type(data).__name__}")
        return data

    def _throttle(self) -> None:
        if self._last_request_at is not None:
            wait = self._min_interval - (self._monotonic() - self._last_request_at)
            if wait > 0:
                self._sleep(wait)
        self._last_request_at = self._monotonic()

    def _request(self, path: str, params: Params) -> JsonDict:
        for attempt in range(self._max_retries + 1):
            self._throttle()
            try:
                response = self._http.get(path, params=params)
            except httpx.TransportError as exc:
                if attempt == self._max_retries:
                    raise OpenElectricityError(f"GET {path} failed: {exc}") from exc
                delay = self._backoff(attempt)
                log.warning("GET %s failed (%s); retrying in %.1fs", path, exc, delay)
                self._sleep(delay)
                continue

            if response.status_code == 404:
                # The API answers 404 when the filters match no records.
                return {"data": []}
            if response.status_code in _RETRYABLE_STATUS and attempt < self._max_retries:
                delay = self._retry_after(response) or self._backoff(attempt)
                log.warning(
                    "GET %s returned %s; retrying in %.1fs", path, response.status_code, delay
                )
                self._sleep(delay)
                continue
            if response.is_error:
                raise OpenElectricityError(
                    f"GET {path} returned {response.status_code}: {self._error_text(response)}",
                    status_code=response.status_code,
                )

            body = response.json()
            if not isinstance(body, dict):
                raise OpenElectricityError(f"GET {path} returned a non-object JSON body")
            if body.get("success") is False:
                raise OpenElectricityError(f"GET {path} failed: {body.get('error')}")
            return body
        raise AssertionError("unreachable: the retry loop always returns or raises")

    @staticmethod
    def _backoff(attempt: int) -> float:
        return float(min(_MAX_BACKOFF_SECONDS, 2**attempt))

    @staticmethod
    def _retry_after(response: httpx.Response) -> float | None:
        header = response.headers.get("Retry-After")
        if header is None:
            return None
        try:
            return min(_MAX_BACKOFF_SECONDS, max(0.0, float(header)))
        except ValueError:
            return None

    @staticmethod
    def _error_text(response: httpx.Response) -> str:
        try:
            body = response.json()
        except ValueError:
            return response.text[:200]
        if isinstance(body, dict):
            return str(body.get("error") or body.get("detail") or body)
        return str(body)[:200]
