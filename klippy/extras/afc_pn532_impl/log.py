"""Dedicated asynchronous logging for the AFC PN532 adapter."""

import atexit
import logging
import logging.handlers
from pathlib import Path
import queue
import threading


LOG_FILENAME = 'afc_pn532.log'
LOG_MAX_BYTES = 10 * 1024 * 1024
LOG_BACKUP_COUNT = 1

logger = logging.getLogger('afc_pn532')
tag_logger = logging.getLogger('afc_pn532.tag_parser')

# Keep adapter records out of Klipper's root logger. The NullHandler prevents
# early import-time records from being emitted through logging.lastResort before
# the manager has a printer object from which to obtain Klipper's log directory.
logger.setLevel(logging.DEBUG)
logger.propagate = False
_null_handler = logging.NullHandler()
_null_handler._afc_pn532_null = True
logger.addHandler(_null_handler)
tag_logger.setLevel(logging.DEBUG)
tag_logger.propagate = True

_listener = None
_queue_handler = None
_lock = threading.Lock()
_atexit_registered = False


def _klippy_log_path(printer):
    """Return the configured Klipper log path, or None when unavailable."""
    try:
        start_args = printer.get_start_args()
    except Exception:
        start_args = getattr(printer, 'start_args', None)
    if not isinstance(start_args, dict):
        return None
    log_path = start_args.get('log_file')
    if not isinstance(log_path, str) or not log_path:
        return None
    return Path(log_path)


def configure_logger(printer):
    """Attach one queued, size-rotating file handler beside klippy.log.

    The logger is deliberately configured after the Klipper config object is
    available. This keeps module imports harmless and makes repeated config
    loading idempotent. The returned path is useful for startup diagnostics.
    """
    global _listener, _queue_handler, _atexit_registered
    with _lock:
        if _listener is not None:
            return Path(_listener.handlers[0].baseFilename)

        klippy_log = _klippy_log_path(printer)
        if klippy_log is None:
            return None
        log_file = klippy_log.parent / LOG_FILENAME

        try:
            handler = logging.handlers.RotatingFileHandler(
                str(log_file), maxBytes=LOG_MAX_BYTES,
                backupCount=LOG_BACKUP_COUNT, encoding='utf-8')
            handler.setFormatter(logging.Formatter(
                '%(asctime)s %(levelname)s %(message)s', datefmt='%H:%M:%S'))
            records = queue.Queue(-1)
            _listener = logging.handlers.QueueListener(
                records, handler, respect_handler_level=False)
            _listener.start()
            _queue_handler = logging.handlers.QueueHandler(records)
            logger.handlers[:] = [
                item for item in logger.handlers
                if not getattr(item, '_afc_pn532_null', False)]
            logger.addHandler(_queue_handler)
            logger.setLevel(logging.DEBUG)
            logger.propagate = False
            tag_logger.setLevel(logging.DEBUG)
            tag_logger.propagate = True
            if not _atexit_registered:
                atexit.register(shutdown_logger)
                _atexit_registered = True
            logger.info('[afc_pn532] dedicated log file: %s', log_file)
            return log_file
        except Exception:
            # Logging must not prevent Klipper from loading the adapter. Keep a
            # NullHandler and let the normal G-Code/status paths report errors.
            if _listener is not None:
                try:
                    _listener.stop()
                except Exception:
                    pass
            _listener = None
            _queue_handler = None
            if not any(getattr(item, '_afc_pn532_null', False)
                       for item in logger.handlers):
                null_handler = logging.NullHandler()
                null_handler._afc_pn532_null = True
                logger.addHandler(null_handler)
            return None


def shutdown_logger():
    """Stop the background writer during Klipper shutdown or test cleanup."""
    global _listener, _queue_handler, _atexit_registered
    with _lock:
        if _atexit_registered:
            try:
                atexit.unregister(shutdown_logger)
            except Exception:
                pass
            _atexit_registered = False
        if _queue_handler is not None:
            try:
                logger.removeHandler(_queue_handler)
            except Exception:
                pass
        if _listener is not None:
            handler = _listener.handlers[0]
            try:
                _listener.stop()
            except Exception:
                pass
            try:
                handler.close()
            except Exception:
                pass
        _listener = None
        _queue_handler = None
        if not any(getattr(item, '_afc_pn532_null', False)
                   for item in logger.handlers):
            null_handler = logging.NullHandler()
            null_handler._afc_pn532_null = True
            logger.addHandler(null_handler)
