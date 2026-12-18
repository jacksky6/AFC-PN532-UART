"""Klipper-compatible logging for the extracted PN532 driver."""

import logging

logger = logging.getLogger("klippy")
tag_logger = logging.getLogger("klippy.afc_pn532.tag_parser")
