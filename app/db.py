from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg import errors as e
from psycopg import generators, pq
from psycopg.rows import dict_row

from app.config import get_database_url

logger = logging.getLogger(__name__)

_COMMAND_OK = pq.ExecStatus.COMMAND_OK
_TUPLES_OK = pq.ExecStatus.TUPLES_OK
_FATAL_ERROR = pq.ExecStatus.FATAL_ERROR
_TEXT = pq.Format.TEXT


class LexGraphConnection(psycopg.Connection):
    """psycopg connection tolerant of duplicate benign command results.

    Neon's connection pooler can return an extra successful result for
    simple-query transaction commands such as COMMIT. psycopg's default
    ``_exec_command`` rejects any internal command that does not yield exactly
    one result. All results have already been drained here, so accepting the
    final successful result keeps the connection in sync without hiding any
    database error.
    """

    def _exec_command(self, command, result_format=pq.Format.TEXT):
        self._check_connection_ok()

        if self._pipeline:
            return (yield from super()._exec_command(command, result_format))

        if isinstance(command, str):
            command = command.encode(self.pgconn._encoding)
        elif not isinstance(command, (bytes, bytearray)):
            command = command.as_bytes(self)
        command = bytes(command)

        if result_format == _TEXT:
            self.pgconn.send_query(command)
        else:
            self.pgconn.send_query_params(command, None, result_format=result_format)

        results = yield from generators.execute(self.pgconn)
        label = command.decode(errors="replace")
        if not results:
            raise e.InternalError(f"received 0 results from command {label!r}")

        for result in results:
            if result.status == _FATAL_ERROR:
                raise e.error_from_result(result, encoding=self.pgconn._encoding)

        unexpected = next(
            (r for r in results if r.status not in (_COMMAND_OK, _TUPLES_OK)), None
        )
        if unexpected is not None:
            raise e.InterfaceError(
                f"unexpected result {pq.ExecStatus(unexpected.status).name}"
                f" from command {label!r}"
            )

        if len(results) > 1:
            logger.warning(
                "ignoring %d extra successful result(s) from command %r",
                len(results) - 1,
                label,
            )
        return results[-1]


def connect() -> psycopg.Connection:
    return LexGraphConnection.connect(get_database_url(), row_factory=dict_row)


@contextmanager
def connection() -> Iterator[psycopg.Connection]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()
