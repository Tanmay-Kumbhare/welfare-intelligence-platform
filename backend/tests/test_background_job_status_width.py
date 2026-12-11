"""Regression checks for the persisted worker progress state width."""

from app.models.background_job import BackgroundJob


def test_status_column_fits_longest_worker_stage():
    status_column = BackgroundJob.__table__.c.status
    assert status_column.type.length >= len("DOWNLOADING_DOCUMENTS")
