"""Paginators with Laravel's JSON shape.

A LengthAwarePaginator serialises to the same keys Laravel's does, so a frontend
written against a Laravel API reads a Venom one unchanged.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Iterator
from urllib.parse import urlencode

from venomorm.collection import Collection

_pageResolver: Callable[[str], Any] | None = None
_pathResolver: Callable[[], str] | None = None
_queryStringResolver: Callable[[], dict[str, Any]] | None = None


class Paginator:
    """Simple pagination: knows whether there is a next page, not how many pages exist."""

    def __init__(this, items: Collection, perPage: int, currentPage: int = 1, pageName: str = "page", path: str | None = None) -> None:
        this.perPage = int(perPage)
        this.currentPage_ = max(1, int(currentPage))
        this.pageName = pageName
        this.path = path if path is not None else Paginator.resolveCurrentPath()
        this.query: dict[str, Any] = {}
        this.hasMorePages_ = len(items) > this.perPage
        this.items = Collection(list(items)[: this.perPage])

    # Resolvers, as Laravel has them: a framework tells the paginator which page and path the request is on.

    @staticmethod
    def currentPageResolver(resolver: Callable[[str], Any] | None) -> None:
        global _pageResolver
        _pageResolver = resolver

    @staticmethod
    def currentPathResolver(resolver: Callable[[], str] | None) -> None:
        global _pathResolver
        _pathResolver = resolver

    @staticmethod
    def queryStringResolver(resolver: Callable[[], dict[str, Any]] | None) -> None:
        global _queryStringResolver
        _queryStringResolver = resolver

    @staticmethod
    def resolveCurrentPage(pageName: str = "page", default: int = 1) -> int:
        if _pageResolver is None:
            return default
        value = _pageResolver(pageName)
        try:
            page = int(value)
        except (TypeError, ValueError):
            return default
        return page if page >= 1 else default

    @staticmethod
    def resolveCurrentPath(default: str = "/") -> str:
        return _pathResolver() if _pathResolver is not None else default

    @staticmethod
    def resolveQueryString() -> dict[str, Any]:
        return dict(_queryStringResolver()) if _queryStringResolver is not None else {}

    def withQueryString(this) -> "Paginator":
        """Keep the request's other query parameters in every page link."""
        this.query.update({key: value for key, value in Paginator.resolveQueryString().items() if key != this.pageName})
        return this

    def __iter__(this) -> Iterator[Any]:
        return iter(this.items)

    def __len__(this) -> int:
        return len(this.items)

    def __getitem__(this, index: int) -> Any:
        return this.items[index]

    def count(this) -> int:
        return len(this.items)

    def isEmpty(this) -> bool:
        return len(this.items) == 0

    def isNotEmpty(this) -> bool:
        return len(this.items) > 0

    def hasMorePages(this) -> bool:
        return this.hasMorePages_

    def hasPages(this) -> bool:
        return this.currentPage_ != 1 or this.hasMorePages()

    def currentPage(this) -> int:
        return this.currentPage_

    def onFirstPage(this) -> bool:
        return this.currentPage_ <= 1

    def firstItem(this) -> int | None:
        return None if not this.items else (this.currentPage_ - 1) * this.perPage + 1

    def lastItem(this) -> int | None:
        first = this.firstItem()
        return None if first is None else first + len(this.items) - 1

    def withPath(this, path: str) -> "Paginator":
        this.path = path
        return this

    def appends(this, key: str | dict, value: Any = None) -> "Paginator":
        if isinstance(key, dict):
            this.query.update(key)
        else:
            this.query[key] = value
        return this

    def url(this, page: int) -> str:
        if page < 1:
            page = 1
        params = {**this.query, this.pageName: page}
        return f"{this.path}?{urlencode(params)}"

    def previousPageUrl(this) -> str | None:
        return this.url(this.currentPage_ - 1) if this.currentPage_ > 1 else None

    def nextPageUrl(this) -> str | None:
        return this.url(this.currentPage_ + 1) if this.hasMorePages() else None

    def getCollection(this) -> Collection:
        return this.items

    def through(this, callback) -> "Paginator":
        this.items = this.items.map(callback)
        return this

    def toDict(this) -> dict[str, Any]:
        return {
            "current_page": this.currentPage_,
            "data": this.items.toDict(),
            "first_page_url": this.url(1),
            "from": this.firstItem(),
            "next_page_url": this.nextPageUrl(),
            "path": this.path,
            "per_page": this.perPage,
            "prev_page_url": this.previousPageUrl(),
            "to": this.lastItem(),
        }

    def toArray(this) -> dict[str, Any]:
        return this.toDict()

    def toResponse(this):
        from starlette.responses import (
            JSONResponse,  # Venom installs starlette; standalone users never hit this.
        )

        return JSONResponse(this.toDict())


class LengthAwarePaginator(Paginator):
    def __init__(this, items: Collection, total: int, perPage: int, currentPage: int = 1, pageName: str = "page", path: str | None = None) -> None:
        this.total_ = int(total)
        super().__init__(items, perPage, currentPage, pageName, path)
        this.items = Collection(list(items))
        this.lastPage_ = max(1, math.ceil(this.total_ / this.perPage)) if this.perPage else 1
        this.hasMorePages_ = this.currentPage_ < this.lastPage_

    def total(this) -> int:
        return this.total_

    def lastPage(this) -> int:
        return this.lastPage_

    def lastPageUrl(this) -> str:
        return this.url(this.lastPage_)

    def getUrlRange(this, start: int, end: int) -> dict[int, str]:
        return {page: this.url(page) for page in range(start, end + 1)}

    def links(this, onEachSide: int = 3) -> list[dict[str, Any]]:
        """Laravel's links array: previous, a window of pages, next."""
        pages = []
        window = range(max(1, this.currentPage_ - onEachSide), min(this.lastPage_, this.currentPage_ + onEachSide) + 1)
        pages.append({"url": this.previousPageUrl(), "label": "&laquo; Previous", "active": False})
        if window.start > 1:
            pages.append({"url": this.url(1), "label": "1", "active": this.currentPage_ == 1})
            if window.start > 2:
                pages.append({"url": None, "label": "...", "active": False})
        for page in window:
            pages.append({"url": this.url(page), "label": str(page), "active": page == this.currentPage_})
        if window.stop <= this.lastPage_:
            if window.stop < this.lastPage_:
                pages.append({"url": None, "label": "...", "active": False})
            pages.append({"url": this.url(this.lastPage_), "label": str(this.lastPage_), "active": this.currentPage_ == this.lastPage_})
        pages.append({"url": this.nextPageUrl(), "label": "Next &raquo;", "active": False})
        return pages

    def toDict(this) -> dict[str, Any]:
        return {
            "current_page": this.currentPage_,
            "data": this.items.toDict(),
            "first_page_url": this.url(1),
            "from": this.firstItem(),
            "last_page": this.lastPage_,
            "last_page_url": this.lastPageUrl(),
            "links": this.links(),
            "next_page_url": this.nextPageUrl(),
            "path": this.path,
            "per_page": this.perPage,
            "prev_page_url": this.previousPageUrl(),
            "to": this.lastItem(),
            "total": this.total_,
        }
