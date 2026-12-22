import logging.handlers
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'klippy'))

from extras.afc_pn532_impl import log as afc_log


class _Printer:
    def __init__(self, log_file):
        self._log_file = log_file

    def get_start_args(self):
        return {'log_file': self._log_file}


def test_dedicated_log_uses_afc_style_size_rotation(tmp_path):
    afc_log.shutdown_logger()
    klippy_log = tmp_path / 'klippy.log'
    log_file = afc_log.configure_logger(_Printer(str(klippy_log)))
    try:
        assert log_file == tmp_path / 'afc_pn532.log'
        assert afc_log.logger.propagate is False
        assert afc_log.tag_logger.propagate is True
        assert len(afc_log.logger.handlers) == 1
        assert isinstance(afc_log.logger.handlers[0], logging.handlers.QueueHandler)
        file_handler = afc_log._listener.handlers[0]
        assert isinstance(file_handler, logging.handlers.RotatingFileHandler)
        assert file_handler.baseFilename == str(log_file)
        assert file_handler.maxBytes == 10 * 1024 * 1024
        assert file_handler.backupCount == 1
        afc_log.logger.info('dedicated log test')
    finally:
        afc_log.shutdown_logger()
    assert 'dedicated log test' in log_file.read_text(encoding='utf-8')
