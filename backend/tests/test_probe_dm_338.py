"""Probe of DM-338 (protocol 1.19): a stack's warnings -- lines of a stack
that works, in ``warnings`` of ``/health``; ``status``, ``checks`` and
``/ready`` as they are."""

import logging
from collections.abc import Callable, Sequence

import pytest
from fastapi import FastAPI
from starlette.types import ASGIApp

from primer_report import (
    WARNING_LONGEST,
    WARNINGS_MOST,
    Health,
    Limits,
    PrimerReport,
    Seams,
)
from tests.conftest import COMMIT, RELEASE, client_for

LINE = "The key LEGACY_KEY in the secrets is not used: remove it from the passport."


async def ok() -> bool:
    return True


async def boom() -> bool:
    raise ConnectionError("redis: connection refused")


def app_of(
    warnings: Callable[[], Sequence[str]] | None,
    check: Callable[[], object] = ok,
) -> ASGIApp:
    return PrimerReport(
        service="blank",
        release=RELEASE,
        commit=COMMIT,
        edition="core",
        modules=[],
        limits=Limits(max_upload_mb=1),
        seams=Seams(provides=[], requires_satisfied=True),
        checks={"redis": check},  # type: ignore[dict-item]
        warnings=warnings,
    ).install(FastAPI())


def answers(app: ASGIApp) -> tuple[dict[str, object], int, dict[str, object]]:
    """``/health`` (always 200), the status of ``/ready`` and its body."""
    for client in client_for(app):
        health = client.get("/health")
        assert health.status_code == 200
        ready = client.get("/ready")
        return health.json(), ready.status_code, ready.json()
    raise AssertionError("the client did not start")


def refusals(caplog: pytest.LogCaptureFixture) -> list[object]:
    return [
        r.__dict__["ctx"]
        for r in caplog.records
        if r.__dict__.get("event") == "health.warnings_refused"
    ]


def test_probe_dm_338_a_warning_leaves_health_ok() -> None:
    """A warning: ``/health`` 200 ``ok`` with the line in ``warnings``,
    ``/ready`` 200 -- the document as the model has it. The pair: a check in
    ``error`` is ``degraded`` and 503 with the warning still said."""
    health, status, ready = answers(app_of(lambda: [LINE]))
    assert health["status"] == "ok"
    assert health["checks"] == {"redis": "ok"}
    assert health["warnings"] == [LINE]
    assert (status, ready) == (200, {"status": "ready", "failing": []})
    assert Health.model_validate(health).warnings == [LINE]
    health, status, _ = answers(app_of(lambda: [LINE], boom))
    assert (health["status"], status, health["warnings"]) == ("degraded", 503, [LINE])


@pytest.mark.parametrize("said", [None, lambda: [], lambda: ()])
def test_no_warning_leaves_the_key_out(
    said: Callable[[], Sequence[str]] | None,
) -> None:
    """No builder, or no line: no key -- a machine before 1.19 reads the
    answer as before."""
    health, status, _ = answers(app_of(said))
    assert "warnings" not in health
    assert status == 200


def test_the_most_lines_of_the_longest_are_sent() -> None:
    lines = ["x" * WARNING_LONGEST] * WARNINGS_MOST
    health, _, _ = answers(app_of(lambda: lines))
    assert health["warnings"] == lines


@pytest.mark.parametrize(
    ("lines", "reason"),
    [
        (["x"] * (WARNINGS_MOST + 1), {"reason": "count", "count": WARNINGS_MOST + 1}),
        (["x" * (WARNING_LONGEST + 1)], {"reason": "line"}),
        ([""], {"reason": "line"}),
        (["  "], {"reason": "line"}),
        (["one\ntwo"], {"reason": "line"}),
        (["\x1b[31mred"], {"reason": "line"}),
        ([1], {"reason": "line"}),
    ],
    ids=["eleven", "301", "empty", "spaces", "newline", "escape", "not-text"],
)
def test_warnings_not_in_their_form_are_left_out_and_named(
    lines: list[object], reason: dict[str, object], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING, logger="primer_report.health")
    health, status, _ = answers(app_of(lambda: lines))  # type: ignore[arg-type,return-value]
    assert "warnings" not in health
    assert (health["status"], status) == ("ok", 200)
    assert refusals(caplog) == [reason]


def test_a_failing_warnings_builder_leaves_them_out(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def build() -> Sequence[str]:
        raise KeyError("x")

    caplog.set_level(logging.WARNING, logger="primer_report.health")
    health, status, _ = answers(app_of(build))
    assert "warnings" not in health
    assert status == 200
    assert refusals(caplog) == [{"reason": "error", "error": "KeyError"}]
