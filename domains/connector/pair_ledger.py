"""Host-owned, durable two-check reservations; no HTTP grants or refunds."""
import hashlib
import json
from pathlib import Path
import re
import sqlite3

LIMIT = 2
MAX_MANIFEST = 3 * 1024 * 1024 + 32768
MAX_RESPONSE = 5 * 1024 * 1024
ID_PATTERN = re.compile(r'[A-Za-z0-9_.:-]{1,64}\Z')
HASH_PATTERN = re.compile(r'[0-9a-f]{64}\Z')


class LedgerError(ValueError):
    """A sanitized fail-closed ledger error."""


def canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True,
                      separators=(',', ':'), allow_nan=False)


def valid_id(value):
    return type(value) is str and ID_PATTERN.fullmatch(value) is not None


def validate_manifest(manifest):
    try:
        if (type(manifest) is not dict or set(manifest) != {'cycleId', 'userInput', 'auditRequest'}
                or not valid_id(manifest['cycleId']) or type(manifest['userInput']) is not str
                or len(manifest['userInput'].encode('utf-8')) > 16 * 1024
                or type(manifest['auditRequest']) is not dict):
            raise LedgerError('INVALID_MANIFEST')
        raw = canonical(manifest)
        if len(raw.encode('ascii')) > MAX_MANIFEST:
            raise LedgerError('MANIFEST_TOO_LARGE')
        return raw
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise LedgerError('INVALID_MANIFEST') from None


def connect_existing(path):
    # URI mode=rw prevents an absent/renamed ledger from silently being recreated.
    connection = sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=5,
                                 isolation_level=None)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA synchronous=FULL')
    except BaseException:
        connection.close()
        raise
    return connection


def create(path, manifest):
    """Provision one grant offline, exclusively; never reuse/reset an existing DB."""
    raw = validate_manifest(manifest)
    destination = Path(path).resolve()
    try:
        with destination.open('xb'):
            pass
        connection = connect_existing(destination)
        try:
            connection.execute('BEGIN IMMEDIATE')
            connection.execute('''CREATE TABLE grant_record (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                manifest TEXT NOT NULL, digest TEXT NOT NULL,
                check_limit INTEGER NOT NULL CHECK(check_limit=2))''')
            connection.execute('''CREATE TABLE attempts (
                request_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL,
                cost INTEGER NOT NULL CHECK(cost IN (1,2)),
                state TEXT NOT NULL CHECK(state IN ('pending','completed')),
                http_status INTEGER, response TEXT,
                CHECK((state='pending' AND http_status IS NULL AND response IS NULL)
                   OR (state='completed' AND http_status BETWEEN 100 AND 599 AND response IS NOT NULL)))''')
            connection.execute('INSERT INTO grant_record VALUES (1,?,?,2)',
                               (raw, hashlib.sha256(raw.encode('ascii')).hexdigest()))
            connection.commit()
        finally:
            connection.close()
        return Ledger(destination)
    except (OSError, sqlite3.Error, ValueError):
        # Failed initialization stays unusable. Never delete or replace a ledger.
        raise LedgerError('LEDGER_CREATE_FAILED') from None


class Ledger:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.manifest()  # Refuse absent, incomplete or corrupt storage immediately.

    def _open(self):
        try:
            return connect_existing(self.path)
        except (OSError, sqlite3.Error, ValueError):
            raise LedgerError('LEDGER_UNAVAILABLE') from None

    @staticmethod
    def _manifest(connection):
        rows = connection.execute('SELECT * FROM grant_record').fetchall()
        if len(rows) != 1 or rows[0]['singleton'] != 1 or rows[0]['check_limit'] != LIMIT:
            raise LedgerError('INVALID_GRANT')
        raw = rows[0]['manifest']
        manifest = json.loads(raw)
        if (validate_manifest(manifest) != raw
                or hashlib.sha256(raw.encode('ascii')).hexdigest() != rows[0]['digest']):
            raise LedgerError('GRANT_BINDING_CHANGED')
        return manifest

    @staticmethod
    def _snapshot(connection):
        rows = connection.execute('SELECT cost,state FROM attempts').fetchall()
        if (len(rows) > 2 or any(row['cost'] not in (1, 2)
                or row['state'] not in ('pending', 'completed') for row in rows)):
            raise LedgerError('INVALID_LEDGER_STATE')
        reserved = sum(row['cost'] for row in rows)
        if reserved > LIMIT:
            raise LedgerError('BUDGET_INVARIANT_FAILED')
        completed = sum(row['state'] == 'completed' for row in rows)
        return {'limit': LIMIT, 'reserved': reserved, 'remaining': LIMIT - reserved,
                'attempts': len(rows), 'completed': completed, 'pending': len(rows) - completed}

    def manifest(self):
        connection = self._open()
        try:
            connection.execute('BEGIN')
            manifest = self._manifest(connection)
            self._snapshot(connection)
            return manifest
        except (sqlite3.Error, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
            raise LedgerError('INVALID_LEDGER') from None
        finally:
            connection.close()

    def snapshot(self):
        connection = self._open()
        try:
            connection.execute('BEGIN')
            self._manifest(connection)
            return self._snapshot(connection)
        except (sqlite3.Error, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
            raise LedgerError('INVALID_LEDGER') from None
        finally:
            connection.close()

    def reserve(self, cycle_id, request_id, fingerprint, cost=2):
        connection = self._open()
        try:
            connection.execute('BEGIN IMMEDIATE')
            manifest = self._manifest(connection)
            current = self._snapshot(connection)

            def denied(reason):
                return {'kind': 'denied', 'reason': reason, 'budget': current}

            if (not valid_id(cycle_id) or not valid_id(request_id)
                    or type(fingerprint) is not str or HASH_PATTERN.fullmatch(fingerprint) is None
                    or type(cost) is not int or cost not in (1, 2)):
                return denied('INVALID_RESERVATION')
            if cycle_id != manifest['cycleId']:
                return denied('UNKNOWN_CYCLE')
            prior = connection.execute('SELECT * FROM attempts WHERE request_id=?', (request_id,)).fetchone()
            if prior is not None:
                if prior['fingerprint'] != fingerprint or prior['cost'] != cost:
                    return denied('REQUEST_ID_CONFLICT')
                if prior['state'] == 'pending':
                    return {'kind': 'pending', 'reason': 'IN_PROGRESS_OR_UNCERTAIN', 'budget': current}
                return {'kind': 'cached', 'httpStatus': prior['http_status'],
                        'response': json.loads(prior['response']), 'budget': current}
            if current['remaining'] < cost:
                return denied('BUDGET_EXHAUSTED')
            connection.execute('INSERT INTO attempts VALUES (?,?,?,\'pending\',NULL,NULL)',
                               (request_id, fingerprint, cost))
            current = self._snapshot(connection)
            connection.commit()  # The charge is durable before any caller dispatches work.
            return {'kind': 'reserved', 'requestId': request_id, 'budget': current}
        except (sqlite3.Error, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
            raise LedgerError('RESERVATION_FAILED') from None
        finally:
            connection.close()

    def finish(self, request_id, fingerprint, http_status, response):
        try:
            raw = canonical(response)
            if (not valid_id(request_id) or type(fingerprint) is not str
                    or HASH_PATTERN.fullmatch(fingerprint) is None
                    or type(http_status) is not int or not 100 <= http_status <= 599
                    or len(raw.encode('ascii')) > MAX_RESPONSE):
                raise LedgerError('INVALID_COMPLETION')
        except (ValueError, TypeError, UnicodeError, RecursionError):
            raise LedgerError('INVALID_COMPLETION') from None
        connection = self._open()
        try:
            connection.execute('BEGIN IMMEDIATE')
            self._manifest(connection)
            self._snapshot(connection)
            changed = connection.execute('''UPDATE attempts SET state='completed', http_status=?, response=?
                WHERE request_id=? AND fingerprint=? AND state='pending' ''',
                (http_status, raw, request_id, fingerprint)).rowcount
            if changed != 1:
                raise LedgerError('COMPLETION_NOT_PENDING')
            current = self._snapshot(connection)
            connection.commit()
            return current
        except (sqlite3.Error, ValueError, TypeError, KeyError, UnicodeError, RecursionError):
            raise LedgerError('COMPLETION_FAILED') from None
        finally:
            connection.close()
