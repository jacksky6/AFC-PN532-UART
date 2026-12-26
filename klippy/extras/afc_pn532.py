# AFC-PN532-UART adapter for AFC BoxTurtle lanes.
#
# Copyright (C) 2026 jacksky6
# This file may be distributed under the terms of the GNU GPLv3 license, or
# (at your option) any later version.

from collections import OrderedDict
import json
import math
import re
import threading
from urllib.parse import quote, urljoin
from urllib.request import Request, urlopen

from .afc_pn532_impl.pn532_uart import PN532UARTDriver
from .afc_pn532_impl.transport import MCUUARTTransport
from .afc_pn532_impl.log import configure_logger, logger
from .afc_pn532_impl import tag_parser
from .afc_pn532_impl.espooler import (
    DEFAULT_NEIGHBOR_CLEAR_TIME, DEFAULT_NEIGHBOR_CLEAR_SPEED,
    pulse_forward, pulse_reverse, validate_duration, validate_speed)

DEFAULT_SCAN_DISTANCE = 700.0
DEFAULT_SCAN_TIMEOUT = 0.5
DEFAULT_SPOOL_WEIGHT_G = 1000.0
TEMPERATURE_FIELDS = ('min_temp', 'max_temp', 'extruder_temp', 'bed_temp')
TAG_SUMMARY_FIELDS = ('tag_format', 'brand', 'material', 'material_detail',
                      'color_hex', 'spoolman_id') + TEMPERATURE_FIELDS
# Fluidd's AFC reel renders an empty SVG fill as black. Use a valid fully
# transparent CSS hex color for an unclassified lane instead of an empty
# string. This remains presentation-only and is not sent to Spoolman.
EMPTY_FILAMENT_COLOR = '#00000000'
PROBE_POLL_INTERVAL = 0.020
STARTUP_CONSOLE_DELAY = 2.0
MANUAL_SCAN_WAIT = 15.0
NEIGHBOR_LOOKUP_TIMEOUT = 5.0
RX_GAIN_DB = (18, 23, 33, 38, 43, 48)
CMD_INIT = 'RFID_HUB_INIT'
CMD_READ = 'RFID_HUB_READ'
CMD_STATUS = 'RFID_HUB_STATUS'
CMD_POST_PREP = '_RFID_HUB_POST_PREP'
CMD_MOTOR_TEST = 'RFID_HUB_MOTOR_TEST'


def _mifare_usable(blocks, requested_sectors, allow_partial):
    """Return whether an authenticated MIFARE read produced usable blocks."""
    if not blocks or not blocks.get('blocks'):
        return False
    failed = blocks.get('auth_failed_sectors') or []
    if allow_partial:
        return len(failed) < len(requested_sectors)
    return not failed


def _validate_rx_gain(config, value):
    if value not in RX_GAIN_DB:
        raise config.error(
            'rx_gain must be one of: %s dB' %
            ', '.join(str(gain) for gain in RX_GAIN_DB))
    return value


def _firmware_summary(version):
    if not isinstance(version, dict):
        return 'version=unknown'
    return 'IC=0x%02X Ver=%d.%d Support=0x%02X' % (
        version['ic'], version['version'], version['revision'],
        version['support'])


class AFCPN532Error(Exception):
    pass


def _uid_normalize(value):
    return ''.join(ch for ch in str(value or '').strip().upper()
                   if ch in '0123456789ABCDEF')


def _extra_uid_values(value):
    """Decode the string, JSON, or comma-separated UID forms used by AFC/HH."""
    if isinstance(value, (list, tuple)):
        return list(value)
    if not isinstance(value, str):
        return []
    try:
        decoded = json.loads(value)
    except (ValueError, TypeError):
        decoded = None
    if isinstance(decoded, (list, tuple)):
        return list(decoded)
    if isinstance(decoded, str):
        value = decoded
    return value.split(',')


def _find_spool_matches(spools, uid, key='rfid'):
    """Return exact native-tag or legacy extra-field UID matches."""
    uid = _uid_normalize(uid)
    matches = []
    for spool in spools if isinstance(spools, list) else []:
        if not isinstance(spool, dict):
            continue
        native_tags = spool.get('tags') or []
        if any(_uid_normalize(tag.get('uid')) == uid
               for tag in native_tags if isinstance(tag, dict)):
            matches.append(spool)
            continue
        extra = spool.get('extra') or {}
        if not isinstance(extra, dict):
            continue
        extra_keys = list(dict.fromkeys((key, 'rfid_tag', 'rfid')))
        values = (value for field in extra_keys for value in
                  _extra_uid_values(extra.get(field)))
        if any(_uid_normalize(value) == uid for value in values):
            matches.append(spool)
    return matches


def _metadata_spoolman_id(metadata):
    """Return a valid embedded spool ID, rejecting malformed conflicts."""
    if not isinstance(metadata, dict):
        return None
    values = []
    for key in ('spoolman_id', 'spool_id'):
        value = metadata.get(key)
        if type(value) is int and value > 0:
            values.append(value)
        elif isinstance(value, str) and value.strip().isdigit():
            parsed = int(value.strip())
            if parsed > 0:
                values.append(parsed)
    if len(set(values)) > 1:
        return None
    return values[0] if values else None


def _gcode_value(value):
    """Quote a value when its tag text cannot be a single G-code token."""
    if value is None:
        return None
    value = str(value).strip()
    if not value:
        return None
    if any(char.isspace() for char in value) or '"' in value:
        value = value.replace('\\', '\\\\').replace('"', '\\"')
        return '"%s"' % value
    return value


def _metadata_color(value):
    """Return an AFC-compatible six-digit RGB value, or None."""
    if value is None:
        return None
    color = str(value).strip().lstrip('#')
    if not re.fullmatch(r'[0-9A-Fa-f]{6}', color):
        return None
    return color.upper()


class AFCPN532Endstop:
    """A host-polled Klipper endstop backed by one PN532 presence probe."""

    def __init__(self, reader):
        self.reader = reader
        self.printer = reader.printer
        self.reactor = self.printer.get_reactor()
        self._steppers = []
        self._completion = None
        self._timer = None
        self._triggered = False
        self._active = False
        self._trigger_time = 0.
        self._poll_interval = reader.manager.probe_poll_interval

    def get_mcu(self):
        for stepper in self._steppers:
            try:
                return stepper.get_mcu()
            except Exception:
                pass
        return self.printer.lookup_object('mcu')

    def add_stepper(self, stepper):
        if stepper not in self._steppers:
            self._steppers.append(stepper)

    def get_steppers(self):
        return list(self._steppers)

    def query_endstop(self, print_time):
        return bool(self.reader.present)

    def home_start(self, print_time, sample_time, sample_count, rest_time,
                   triggered=True):
        if self._active:
            raise self.printer.command_error(
                'PN532 scan is already active on lane %s' % self.reader.lane)
        self._active = True
        self._triggered = True
        self._trigger_time = 0.
        self.reader.present = False
        self._completion = self.reactor.completion()
        try:
            self.reader.start_probe()
        except Exception as exc:
            self._active = False
            self._completion = None
            raise self.printer.command_error(str(exc))
        self._timer = self.reactor.register_timer(self._poll, self.reactor.NOW)
        return self._completion

    def _poll(self, eventtime):
        if not self._active:
            return self.reactor.NEVER
        try:
            result = self.reader.poll_probe()
        except Exception as exc:
            logger.warning('[afc_pn532 %s] probe failed: %s',
                           self.reader.lane, exc)
            result = False
        if result is True:
            self._trigger_time = self.get_mcu().estimated_print_time(eventtime)
            self.reader.present = True
            if self._completion is not None:
                self._completion.complete(True)
            return self.reactor.NEVER
        if result is False:
            try:
                self.reader.start_probe()
            except Exception as exc:
                logger.warning('[afc_pn532 %s] probe restart failed: %s',
                               self.reader.lane, exc)
                return self.reactor.NEVER
        return eventtime + self._poll_interval

    def home_wait(self, home_end_time):
        if self._timer is not None:
            self.reactor.unregister_timer(self._timer)
            self._timer = None
        self._active = False
        try:
            self.reader.stop_probe()
        finally:
            self._completion = None
        # Klipper turns zero into the normal "No trigger on ..." result
        # that AFC distinguishes from a homing/communication error.
        return self._trigger_time


class AFCPN532Reader:
    def __init__(self, config, manager):
        self.config = config
        self.manager = manager
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.lane = config.get_name().split()[-1]
        self.name = config.get_name()
        self.present = False
        self.initialized = False
        self.last_uid = None
        self.last_error = None
        self.firmware_version = None
        self._probe_active = False

        self.uart_mcu = config.get('uart_mcu', '').strip()
        if not self.uart_mcu:
            raise config.error('[%s] uart_mcu is required' % self.name)
        self.uart_channel = config.getint('uart_channel', 0, minval=0, maxval=3)
        self.rx_gain = _validate_rx_gain(
            config, config.getint('rx_gain', manager.default_rx_gain))
        self.scan_timeout = DEFAULT_SCAN_TIMEOUT
        self.scan_distance = config.getfloat(
            'scan_distance', manager.default_scan_distance, minval=0.)
        self.auto_scan = config.getboolean('auto_scan', manager.auto_scan)
        self.scan_speed = config.getfloat(
            'scan_speed', manager.default_scan_speed, above=0.)
        self.scan_accel = config.getfloat(
            'scan_accel', manager.default_scan_accel, above=0.)
        self.tag_parsing = config.getboolean(
            'tag_parsing', manager.default_tag_parsing)
        self.debug = config.getint(
            'debug', manager.default_debug, minval=0, maxval=4)
        self.transport = MCUUARTTransport(config)
        self.driver = PN532UARTDriver(
            '', self.name, transceive_delay=self.scan_timeout,
            debug=self.debug, sleep_fn=self._reactor_sleep,
            uart_transport=self.transport)
        self.endstop = AFCPN532Endstop(self)
        manager.add_reader(self)

    def _reactor_sleep(self, seconds):
        self.reactor.pause(self.reactor.monotonic() + seconds)

    def _debug_log(self, level, message, *args):
        """Write reader diagnostics when the configured debug level allows it."""
        if getattr(self, 'debug', 0) < level:
            return
        logger.info('[afc_pn532 %s] ' + message, self.lane, *args)

    def initialize(self):
        self.firmware_version = None
        try:
            self.driver.init()
            self.firmware_version = self.driver.firmware_version
            if not self.driver.set_rx_gain(self.rx_gain):
                raise AFCPN532Error('unable to set rx_gain=%d dB' % self.rx_gain)
            self.initialized = True
            self.last_error = None
            logger.info('[afc_pn532 %s] initialized on %s: rx_gain=%d dB',
                        self.lane, self.transport.port_name, self.rx_gain)
            return True
        except Exception as exc:
            self.initialized = False
            self.last_error = str(exc)
            logger.warning('[afc_pn532 %s] initialization failed: %s',
                           self.lane, exc)
            return False

    def start_probe(self):
        if not self.initialized:
            raise AFCPN532Error('reader is not initialized')
        self._probe_active = bool(self.driver.probe_start())
        if not self._probe_active:
            raise AFCPN532Error('reader is busy')

    def poll_probe(self):
        if not self._probe_active:
            return False
        result = self.driver.probe_poll()
        if result is not None:
            self._probe_active = False
            if result:
                self.present = True
                self.last_uid = self.driver.current_uid_hex
            else:
                self.present = False
        return result

    def stop_probe(self):
        if self._probe_active:
            self._probe_active = False
        self.driver.probe_stop()

    def read_uid(self):
        if not self.initialized:
            raise AFCPN532Error('reader is not initialized')
        self._debug_log(2, 'UID read started timeout=%.3fs',
                        self.scan_timeout + .1)
        uid = self.driver.read_tag(timeout=self.scan_timeout + .1)
        self.present = uid is not None
        self.last_uid = uid
        self._debug_log(2, 'UID read result=%s', uid or '-')
        return uid

    def read_tag(self, parse_metadata=None):
        """Read a UID first, then best-effort rich metadata from supported tags."""
        if not self.initialized:
            raise AFCPN532Error('reader is not initialized')
        if parse_metadata is None:
            parse_metadata = self.tag_parsing
        self._debug_log(1, 'deep tag read started parse_metadata=%s',
                        parse_metadata)
        target = self.driver.read_target(timeout=self.scan_timeout + .1)
        if target is None:
            self.present = False
            self.last_uid = None
            self._debug_log(1, 'deep tag read result=no target')
            return None, None
        uid = target.get('uid')
        self.present = uid is not None
        self.last_uid = uid
        self._debug_log(1, 'deep tag target uid=%s sak=0x%02X',
                        uid or '-', int(target.get('sak', 0) or 0) & 0xff)
        if not uid or not parse_metadata:
            self.driver._release_current_target(reason='afc_uid_read_complete')
            self._debug_log(1, 'deep tag read result=uid_only uid=%s',
                            uid or '-')
            return uid, None
        metadata = None
        try:
            self._debug_log(1, 'deep tag memory read started uid=%s', uid)
            raw = self._read_tag_memory(target)
            if raw:
                self._debug_log(1, 'deep tag memory read result=%d bytes',
                                len(raw))
                metadata = tag_parser.parse_tag(raw, uid_hex=uid)
                if tag_parser.is_parse_error(metadata):
                    self._debug_log(
                        1, 'deep tag read result=parse_error uid=%s error=%s',
                        uid, metadata.get('error') or 'unknown')
                    metadata = None
                elif metadata:
                    temperatures = ''.join(
                        ' %s=%s' % (key, metadata[key]) for key in TEMPERATURE_FIELDS
                        if metadata.get(key) is not None)
                    self._debug_log(
                        1, 'deep tag read result=metadata uid=%s format=%s material=%s%s',
                        uid, metadata.get('tag_format') or '-',
                        metadata.get('material') or '-', temperatures)
                else:
                    self._debug_log(1, 'deep tag read result=unparsed uid=%s', uid)
            else:
                self._debug_log(1, 'deep tag memory read result=empty uid=%s', uid)
        except Exception as exc:
            logger.warning('[afc_pn532 %s] UID=%s rich-tag read failed: %s',
                           self.lane, uid, exc)
            self._debug_log(1, 'deep tag read result=error uid=%s error=%s',
                            uid, exc)
        finally:
            self.driver._release_current_target(reason='afc_rich_read_complete')
        return uid, metadata

    def _read_tag_memory(self, target):
        sak = int(target.get('sak', 0) or 0) & 0xff
        uid_bytes = bytes(target.get('uid_bytes') or [])
        if sak == 0 and len(uid_bytes) in (4, 7, 10):
            return self.driver.ntag_read_ndef_user_memory(start_page=4,
                                                           max_pages=32)
        if not (sak & 0x08) or len(uid_bytes) < 4:
            return None

        try:
            keys = tag_parser._bambu_derive_keys(uid_bytes)
        except Exception as exc:
            logger.info('[afc_pn532 %s] Bambu key derivation unavailable: %s',
                        self.lane, exc)
            keys = None
        if keys is not None:
            blocks = self.driver.mifare_read_authenticated_blocks(
                keys, sectors=[0, 1, 2, 3, 4], uid_bytes=uid_bytes)
            if _mifare_usable(blocks, [0, 1, 2, 3, 4], allow_partial=True):
                return blocks

        blocks = self.driver.mifare_read_authenticated_blocks(
            [b'\xff' * 6] * 16, sectors=[0, 1, 2, 3, 4], uid_bytes=uid_bytes)
        if _mifare_usable(blocks, [0, 1, 2, 3, 4], allow_partial=False):
            return blocks

        try:
            key_b = tag_parser._creality_derive_key_b(uid_bytes)
        except Exception as exc:
            logger.info('[afc_pn532 %s] Creality key derivation unavailable: %s',
                        self.lane, exc)
            key_b = None
        if key_b is not None:
            keys = [None] * 16
            keys[1] = key_b
            blocks = self.driver.mifare_read_authenticated_blocks(
                keys, sectors=[1], uid_bytes=uid_bytes, use_key_b=True)
            if _mifare_usable(blocks, [1], allow_partial=False):
                return blocks
        return None

    def status(self):
        return {
            'lane': self.lane, 'port': self.transport.port_name,
            'initialized': self.initialized, 'present': self.present,
            'uid': self.last_uid, 'rx_gain': self.rx_gain,
            'firmware_version': self.firmware_version,
            'error': self.last_error, 'scan_distance': self.scan_distance,
        }


class AFCPN532Manager:
    def __init__(self, config):
        self.config = config
        self.printer = config.get_printer()
        configure_logger(self.printer)
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.readers = OrderedDict()
        self._lookup_generation = {}
        self._post_prep_macros = {}
        self._pending_scans = {}
        self._pending_manual_scans = {}
        self._startup_console_messages = []
        self._startup_console_reported = False
        self._startup_console_timer = None
        self.afc = None
        self.spoolman_lookup_requested = config.getboolean(
            'spoolman_lookup', True)
        self.spoolman_lookup = False
        self.spoolman_config_state = (
            'pending' if self.spoolman_lookup_requested else 'disabled')
        self.spoolman_auto_create = config.getboolean('spoolman_auto_create', False)
        self.auto_scan = config.getboolean('auto_scan', True)
        self.neighbor_clearance = config.getboolean('neighbor_clearance', False)
        self.neighbor_clear_time = config.getfloat(
            'neighbor_clear_time', DEFAULT_NEIGHBOR_CLEAR_TIME, minval=0.)
        try:
            validate_duration(self.neighbor_clear_time, allow_zero=True)
        except ValueError as exc:
            raise config.error('neighbor_clear_time: %s' % exc)
        self.neighbor_clear_speed = config.getfloat(
            'neighbor_clear_speed', DEFAULT_NEIGHBOR_CLEAR_SPEED,
            above=0., maxval=1.)
        try:
            validate_speed(self.neighbor_clear_speed)
        except ValueError as exc:
            raise config.error('neighbor_clear_speed: %s' % exc)
        # Match Happy Hare's non-blocking NFC homing poll interval. This is an
        # internal scheduling value for the single supported PN532 UART path.
        self.probe_poll_interval = PROBE_POLL_INTERVAL
        self.spoolman_rfid_key = config.get('spoolman_rfid_key', 'rfid')
        self.default_rx_gain = _validate_rx_gain(
            config, config.getint('rx_gain', 38))
        self.default_scan_distance = config.getfloat(
            'scan_distance', DEFAULT_SCAN_DISTANCE, minval=0.)
        self.default_scan_speed = config.getfloat('scan_speed', 50., above=0.)
        self.default_scan_accel = config.getfloat(
            'scan_accel', 300., above=0.)
        self.default_tag_parsing = config.getboolean('tag_parsing', True)
        self.default_debug = config.getint('debug', 1, minval=0, maxval=4)
        self._register_pin_chip()
        self.gcode.register_command(CMD_INIT, self.cmd_init,
                                    desc='Initialize AFC PN532 UART readers')
        self.gcode.register_command(CMD_READ, self.cmd_read,
                                    desc='Read one AFC PN532 UID and resolve Spoolman')
        self.gcode.register_command(CMD_STATUS, self.cmd_status,
                                    desc='Show AFC PN532 UART reader status')
        self.gcode.register_command(CMD_POST_PREP, self.cmd_post_prep)
        self.gcode.register_command(CMD_MOTOR_TEST, self.cmd_motor_test,
                                    desc='Run a timed forward N20 spool-motor test')
        self.printer.register_event_handler('klippy:connect', self._handle_connect)
        self.printer.register_event_handler('klippy:ready', self._handle_ready)
        self.printer.register_event_handler(
            'afc:moonraker_connect', self._handle_afc_moonraker_connect)

    def _register_pin_chip(self):
        pins = self.printer.lookup_object('pins')
        if 'afc_pn532' not in getattr(pins, 'chips', {}):
            pins.register_chip('afc_pn532', self)

    def add_reader(self, reader):
        if reader.lane in self.readers:
            raise reader.config.error('[afc_pn532 %s] duplicate lane' % reader.lane)
        self.readers[reader.lane] = reader

    def setup_pin(self, pin_type, pin_params):
        if pin_type != 'endstop':
            raise self.config.error('afc_pn532 pins support endstop only')
        lane = pin_params['pin']
        reader = self.readers.get(lane)
        if reader is None:
            raise self.config.error('unknown AFC PN532 lane %s' % lane)
        return reader.endstop

    def _handle_connect(self):
        self.afc = self.printer.lookup_object('AFC', None)
        self.initialize_all()
        if not self.spoolman_lookup_requested:
            message = ('[afc_pn532] spoolman_lookup is False in [afc_pn532]; '
                       'direct AFC metadata updates are enabled')
            self._startup_info(message)
        elif self.afc is None:
            self._set_spoolman_config_state(
                False, 'unavailable',
                'AFC is unavailable; Spoolman lookup is disabled')
        else:
            self._startup_info(
                '[afc_pn532] checking Moonraker config for [spoolman]')
            self._start_spoolman_config_check()

    @staticmethod
    def _spoolman_configured_from_response(response):
        """Return whether Moonraker server/config contains a usable Spoolman section."""
        if not isinstance(response, dict):
            return False
        result = response.get('result', response)
        if not isinstance(result, dict):
            return False
        original = result.get('orig')
        if not isinstance(original, dict):
            return False
        spoolman = original.get('spoolman')
        return (isinstance(spoolman, dict)
                and bool(str(spoolman.get('server', '')).strip()))

    def _set_spoolman_config_state(self, configured, state, detail=None,
                                   authoritative=False):
        """Apply Spoolman availability on the Klipper reactor thread."""
        if self.spoolman_config_state != 'pending' and not authoritative:
            return
        lookup_enabled = bool(self.spoolman_lookup_requested and configured)
        if (self.spoolman_config_state == state
                and self.spoolman_lookup == lookup_enabled):
            return
        self.spoolman_config_state = state
        self.spoolman_lookup = lookup_enabled
        if self.spoolman_lookup:
            message = 'Moonraker [spoolman] is configured; UID lookup is enabled'
        elif state == 'missing':
            message = ('No usable [spoolman] section found in Moonraker config; '
                       'spoolman_lookup is disabled and parsed fields will update AFC')
        elif state == 'unavailable':
            message = ('Moonraker Spoolman config could not be checked; '
                       'spoolman_lookup is disabled and parsed fields will update AFC')
        else:
            message = 'Spoolman lookup is disabled; parsed fields will update AFC'
        if detail:
            message += ' (%s)' % detail
        # A requested lookup becoming unavailable changes how tag data is
        # applied. Keep that fallback visible even with console details off.
        level = 0 if state in ('missing', 'unavailable') else 2
        self._startup_info('[afc_pn532] ' + message, level=level)

    def _handle_afc_moonraker_connect(self):
        """Use AFC's authoritative Moonraker configuration check when available."""
        if not self.spoolman_lookup_requested:
            return
        afc = self.afc or self.printer.lookup_object('AFC', None)
        configured = bool(getattr(afc, 'spoolman', None)) if afc else False
        self._set_spoolman_config_state(
            configured, 'configured' if configured else 'missing',
            'detected through AFC', authoritative=True)

    def _start_spoolman_config_check(self):
        """Check Moonraker config without blocking Klipper's reactor thread."""
        host = getattr(self.afc, 'moonraker_host', 'http://localhost')
        port = getattr(self.afc, 'moonraker_port', 7125)
        config_url = urljoin('%s:%s/' % (str(host).rstrip('/'), port),
                             'server/config')
        reactor = self.reactor
        retry_wait = threading.Event()

        def probe():
            # Klipper can connect before Moonraker finishes starting. Retry in
            # this worker and let AFC's own first-PREP check settle the result
            # sooner when it succeeds first.
            for attempt in range(30):
                try:
                    with urlopen(config_url, timeout=1.) as response:
                        payload = json.load(response)
                    if isinstance(payload, dict) and isinstance(
                            payload.get('result'), dict):
                        configured = self._spoolman_configured_from_response(
                            payload)
                        try:
                            reactor.register_async_callback(
                                lambda eventtime, configured=configured:
                                self._set_spoolman_config_state(
                                    configured,
                                    'configured' if configured else 'missing',
                                    'detected through Moonraker server/config'))
                        except Exception:
                            pass
                        return
                except Exception:
                    pass
                if attempt < 29:
                    retry_wait.wait(.5)
            try:
                reactor.register_async_callback(
                    lambda eventtime: self._set_spoolman_config_state(
                        False, 'unavailable', 'Moonraker server/config did not respond'))
            except Exception:
                pass

        threading.Thread(target=probe, name='afc_pn532_spoolman_config',
                         daemon=True).start()

    def _handle_ready(self):
        if self.afc is None:
            self.afc = self.printer.lookup_object('AFC', None)
        self._install_post_prep_hooks()
        if not self._startup_console_reported and self._startup_console_timer is None:
            self._startup_console_timer = self.reactor.register_timer(
                self._flush_startup_console_messages,
                self.reactor.monotonic() + STARTUP_CONSOLE_DELAY)

    def _startup_info(self, message, level=2, reader=None):
        """Log boot messages and buffer eligible console output until ready."""
        logger.info(message)
        debug = getattr(reader, 'debug', getattr(self, 'default_debug', 1))
        if debug < level:
            return
        if self._startup_console_reported:
            self._respond_info(None, message)
        else:
            self._startup_console_messages.append(message)

    def _flush_startup_console_messages(self, eventtime):
        self._startup_console_timer = None
        if self._startup_console_reported:
            return self.reactor.NEVER
        self._startup_console_reported = True
        messages = self._startup_console_messages
        self._startup_console_messages = []
        for message in messages:
            self._respond_info(None, message)
        return self.reactor.NEVER

    def _install_post_prep_hooks(self):
        """Chain the existing lane macro into the automatic post-prep scan."""
        if self.afc is None:
            logger.warning('[afc_pn532] AFC is unavailable; automatic scans are disabled')
            return
        lanes = getattr(self.afc, 'lanes', {})
        for lane_name, reader in self.readers.items():
            if not reader.auto_scan:
                continue
            lane = lanes.get(lane_name)
            if lane is None:
                logger.warning(
                    '[afc_pn532 %s] AFC lane is unavailable; automatic scan not attached',
                    lane_name)
                continue
            unit_type = getattr(getattr(lane, 'unit_obj', None), 'type', '')
            if unit_type.lower().replace('_', '') != 'boxturtle':
                logger.warning('[afc_pn532 %s] automatic scan requires BoxTurtle', lane_name)
                continue
            if getattr(lane, 'post_prep_macro', None) == CMD_POST_PREP:
                continue
            # AFC creates raw endstops in section order. If its include
            # came first, the PN532 pin chip did not exist at that time.
            drive = getattr(lane, 'drive_stepper', None) or lane
            key = 'afc_pn532:' + lane_name
            if (key in getattr(drive, '_extra_homing_pins', ())
                    and key not in drive._endstops):
                drive._add_endstop(key, None, lane_name, mcu_endstop=reader.endstop)
            previous = getattr(lane, 'post_prep_macro', None)
            if (previous is not None
                    and not self.afc.function.check_macro_present(previous)):
                previous = None
            self._post_prep_macros[lane_name] = previous
            lane.post_prep_macro = CMD_POST_PREP
            logger.info('[afc_pn532 %s] automatic post-prep scan attached', lane_name)

    def initialize_all(self):
        ready = 0
        for reader in self.readers.values():
            if reader.initialize():
                ready += 1
                level = 2
                message = ('[afc_pn532 %s] initialized rx_gain=%d dB firmware={%s}' %
                           (reader.lane, reader.rx_gain,
                            _firmware_summary(reader.firmware_version)))
            else:
                level = 0
                message = '[afc_pn532 %s] initialization failed: %s' % (
                    reader.lane, reader.last_error or 'unknown error')
            self._startup_info(message, level=level, reader=reader)
        summary = ('[afc_pn532] startup initialization complete: %d/%d readers ready' %
                   (ready, len(self.readers)))
        self._startup_info(summary, level=0)

    def _reader_from_gcmd(self, gcmd):
        lane = gcmd.get('LANE', None)
        if lane:
            reader = self.readers.get(lane)
            if reader is None:
                raise gcmd.error('unknown AFC PN532 lane %s' % lane)
            return reader
        if len(self.readers) != 1:
            raise gcmd.error('LANE is required when more than one PN532 reader is configured')
        return next(iter(self.readers.values()))

    def cmd_init(self, gcmd):
        lane = gcmd.get('LANE', None)
        if lane and lane not in self.readers:
            raise gcmd.error('unknown AFC PN532 lane %s' % lane)
        readers = [self.readers[lane]] if lane else list(self.readers.values())
        if not readers:
            raise gcmd.error('no [afc_pn532 <lane>] reader sections are configured')
        for reader in readers:
            if not reader.initialize():
                raise gcmd.error('%s initialization failed: %s' %
                                 (reader.lane, reader.last_error))
            gcmd.respond_info('[afc_pn532 %s] %s' %
                              (reader.lane,
                               _firmware_summary(reader.firmware_version)))
        gcmd.respond_info('AFC PN532 readers initialized')

    def cmd_read(self, gcmd):
        reader = self._reader_from_gcmd(gcmd)
        scan = gcmd.get_int('SCAN', 0, minval=0, maxval=1)
        if scan:
            self._manual_scan(gcmd, reader)
        else:
            self._dispatch_reader_read(gcmd, reader)

    def _check_motor_idle(self, lane, *, after_return=False):
        afc = self.afc
        drive = lane.drive_stepper or lane
        if (self.printer.is_shutdown()
                or afc.function.is_printing(check_movement=not after_return)
                or afc.function.is_paused()
                or getattr(afc, 'in_toolchange', False)
                or any(item.prep_active for item in afc.lanes.values())
                or lane.tool_loaded
                or getattr(drive, '_synced_to_extruder', None)
                or getattr(drive, '_manual_axis_pos', 0.) != 0.):
            raise AFCPN532Error('N20 control requires an idle, unpaused printer '
                                'and an inactive lane')
        if getattr(lane.unit_obj, 'type', None) != 'Box_Turtle':
            raise AFCPN532Error('N20 control supports BoxTurtle lanes only')

    def _pulse_motor(self, lane, duration, speed=None, *, reverse=False,
                     require_reverse=False):
        self._check_motor_idle(lane, after_return=reverse)
        if speed is None:
            speed = self.neighbor_clear_speed
        direction = 'reverse' if reverse else 'forward'
        logger.info('[afc_pn532 %s] N20 %s pulse requested '
                    'duration=%.3f s speed=%.3f', lane.name, direction, duration, speed)
        requested_at = self.reactor.monotonic()
        if reverse:
            start, stop = pulse_reverse(
                lane, duration, self.reactor, self.printer, speed=speed)
        else:
            start, stop = pulse_forward(
                lane, duration, self.reactor, self.printer, speed=speed,
                require_reverse=require_reverse)
        logger.info('[afc_pn532 %s] N20 %s pulse complete '
                    'scheduled_start=%.3f scheduled_stop=%.3f '
                    'host_elapsed=%.3f s', lane.name, direction, start, stop,
                    self.reactor.monotonic() - requested_at)

    def cmd_motor_test(self, gcmd):
        name = gcmd.get('LANE')
        afc = self.afc or self.printer.lookup_object('AFC', None)
        lane = getattr(afc, 'lanes', {}).get(name) if afc else None
        if lane is None:
            raise gcmd.error('unknown AFC lane %s' % name)
        self.afc = afc
        # DURATION is a one-command test value, never a per-reader override.
        # Keep the test usable when automatic neighbor clearance is disabled.
        duration = gcmd.get_float(
            'DURATION', self.neighbor_clear_time or DEFAULT_NEIGHBOR_CLEAR_TIME)
        speed = gcmd.get_float('SPEED', self.neighbor_clear_speed)
        try:
            validate_duration(duration)
            validate_speed(speed)
            self._pulse_motor(lane, duration, speed)
        except (ValueError, AFCPN532Error) as exc:
            raise gcmd.error(str(exc))
        self._respond_info(gcmd, '[afc_pn532 %s] N20 forward test complete '
                           'duration=%.3f s speed=%.3f' % (name, duration, speed))

    def _respond_info(self, gcmd, message):
        try:
            gcmd.respond_info(message)
        except Exception:
            self.gcode.respond_info(message)

    def _debug_report(self, reader, gcmd, message, level=1):
        """Log diagnostics and mirror level-one summaries to the web console."""
        debug = getattr(reader, 'debug', getattr(self, 'default_debug', 0))
        if debug < level:
            return
        message = '[afc_pn532 %s] %s' % (reader.lane, message)
        logger.info(message)
        if debug == 1:
            self._respond_info(gcmd, message)

    @staticmethod
    def _deep_read_result(parsed_uid, metadata):
        if parsed_uid is None:
            return 'deep tag read result=no UID'
        if not isinstance(metadata, dict):
            return 'deep tag read result=UID-only uid=%s metadata=none' % parsed_uid
        summary = ' '.join('%s=%s' % (key, metadata[key])
                           for key in TAG_SUMMARY_FIELDS if metadata.get(key) is not None)
        return 'deep tag read result=metadata uid=%s%s' % (
            parsed_uid, (' ' + summary) if summary else ' (no known fields)')

    def _dispatch_reader_read(self, gcmd, reader):
        """Read a UID first, then resolve Spoolman before reading tag memory."""
        if (self.spoolman_lookup_requested
                and self.spoolman_config_state == 'pending'):
            self._respond_info(
                gcmd, '[afc_pn532] Moonraker Spoolman config check is still pending; retry the read shortly')
            return
        uid = reader.read_uid()
        if uid is None:
            self._respond_info(gcmd, '[afc_pn532 %s] no tag' % reader.lane)
            return
        self._respond_info(gcmd, '[afc_pn532 %s] UID=%s' % (reader.lane, uid))
        if self.spoolman_lookup:
            queued = self.lookup_spool(reader, uid, None,
                                       parse_on_miss=reader.tag_parsing)
            if queued:
                return
        metadata = reader.read_tag(parse_metadata=reader.tag_parsing)[1]
        self._report_tag_metadata(gcmd, reader, metadata)
        if not self.spoolman_lookup:
            self._apply_tag_to_afc(reader, gcmd, metadata)

    def _manual_scan(self, gcmd, reader):
        """Run the bounded scan explicitly without requiring AFC prep_active.

        This is a deliberate test command.  It uses the same _auto_scan path as
        the post-prep hook, so the stationary read, Hub occupancy check, lane
        state checks, virtual-endstop validation, motion limits, and return
        handling remain identical.  SCAN=1 bypasses only the requirement that
        the command came from AFC's active prep callback.
        """
        afc = self.afc or self.printer.lookup_object('AFC', None)
        lane = getattr(afc, 'lanes', {}).get(reader.lane) if afc else None
        if lane is None:
            raise gcmd.error('AFC lane %s is not available' % reader.lane)
        self.afc = afc
        if not reader.initialized:
            raise gcmd.error('%s reader is not initialized' % reader.lane)
        if self.spoolman_lookup_requested and self.spoolman_config_state == 'pending':
            self._respond_info(
                gcmd, '[afc_pn532] Moonraker Spoolman config check is still pending; retry the scan shortly')
            return
        if (self.afc.function.is_printing(check_movement=True)
                or self.afc.function.is_paused()):
            raise gcmd.error('manual PN532 scan requires an idle, unpaused printer')
        if reader.lane in self._pending_scans:
            self._respond_info(
                gcmd, '[afc_pn532 %s] an AFC post-prep scan is already queued' %
                reader.lane)
            return
        if reader.lane in self._pending_manual_scans:
            self._respond_info(
                gcmd, '[afc_pn532 %s] a manual scan is already queued' % reader.lane)
            return

        self._respond_info(
            gcmd, '[afc_pn532 %s] manual scan queued; waiting for Klipper to become idle' %
            reader.lane)
        self._schedule_manual_scan(reader, lane, gcmd)

    def _schedule_manual_scan(self, reader, lane, gcmd):
        """Run a manual moving scan after the current G-code releases its mutex."""
        deadline = self.reactor.monotonic() + MANUAL_SCAN_WAIT

        def finish(message=None, error=False):
            self._pending_manual_scans.pop(reader.lane, None)
            self.reactor.unregister_timer(timer)
            if message:
                log = logger.error if error else logger.info
                log('[afc_pn532 %s] %s', reader.lane, message)
                self._respond_info(gcmd, '[afc_pn532 %s] %s' %
                                   (reader.lane, message))
            return self.reactor.NEVER

        def run(eventtime):
            if self.printer.is_shutdown():
                return finish('manual scan cancelled because Klipper is shut down',
                              error=True)
            if (self.afc.function.in_print()
                    or self.afc.function.is_paused()
                    or self.afc.function.is_printing(check_movement=True)):
                return finish('manual scan cancelled because the printer is no longer idle',
                              error=True)
            mutex = self.gcode.get_mutex()
            if (mutex.test()
                    or any(getattr(item, 'prep_active', False)
                           for item in self.afc.lanes.values())):
                if eventtime >= deadline:
                    return finish(
                        'manual scan timed out waiting for Klipper and AFC to become idle',
                        error=True)
                return eventtime + .25

            self._pending_manual_scans.pop(reader.lane, None)
            self.reactor.unregister_timer(timer)
            try:
                with mutex:
                    self._respond_info(
                        gcmd, '[afc_pn532 %s] manual scan started' % reader.lane)
                    self._auto_scan(reader, lane, gcmd)
            except Exception as exc:
                message = 'manual scan failed: %s' % exc
                logger.error('[afc_pn532 %s] %s', reader.lane, message)
                self._respond_info(
                    gcmd, '[afc_pn532 %s] %s' % (reader.lane, message))
            return self.reactor.NEVER

        timer = self.reactor.register_timer(
            run, self.reactor.monotonic() + .05)
        self._pending_manual_scans[reader.lane] = timer

    def cmd_post_prep(self, gcmd):
        lane_name = gcmd.get('LANE', None)
        reader = self.readers.get(lane_name)
        if reader is None:
            raise gcmd.error('unknown AFC PN532 lane %s' % lane_name)
        afc = self.afc or self.printer.lookup_object('AFC', None)
        lane = getattr(afc, 'lanes', {}).get(lane_name) if afc else None
        if lane is None:
            raise gcmd.error('AFC lane %s is not available' % lane_name)
        self.afc = afc

        previous = self._post_prep_macros.get(lane_name)
        if previous:
            afc.run_script('%s LANE=%s' % (previous, lane_name), gcmd=gcmd)
        # AFC still owns the prep mutex and may run TD-1 after this hook.
        # Only an actual prep callback may schedule a move.
        if reader.auto_scan and lane.prep_active:
            self._schedule_scan(reader, lane)

    def _schedule_scan(self, reader, lane):
        deadline = self.reactor.monotonic() + 15.
        prep_time = lane.last_prep_time
        previous = self._pending_scans.pop(reader.lane, None)
        if previous is not None:
            self.reactor.unregister_timer(previous)

        def run(eventtime):
            if (eventtime < deadline and not self.printer.is_shutdown()
                    and lane.last_prep_time == prep_time
                    and not self.afc.function.in_print()
                    and not self.afc.function.is_paused()):
                mutex = self.gcode.get_mutex()
                if (mutex.test() or self.afc.function.is_printing(check_movement=True)
                        or any(item.prep_active for item in self.afc.lanes.values())):
                    return eventtime + .25
                self._pending_scans.pop(reader.lane, None)
                self.reactor.unregister_timer(timer)
                try:
                    with mutex:
                        self._auto_scan(reader, lane, self.gcode)
                except Exception as exc:
                    logger.error('[afc_pn532 %s] automatic scan failed: %s',
                                 reader.lane, exc)
                    self.gcode.respond_info('[afc_pn532 %s] scan failed: %s'
                                            % (reader.lane, exc))
                return self.reactor.NEVER
            self._pending_scans.pop(reader.lane, None)
            self.reactor.unregister_timer(timer)
            return self.reactor.NEVER

        timer = self.reactor.register_timer(run, self.reactor.monotonic() + .25)
        self._pending_scans[reader.lane] = timer

    def _scan_travel(self, lane, reader):
        # The reader scan is always forward from the AFC lane parking position.
        # It may cross the shared hub endstop, so the physical Hub switch is
        # authoritative for whether the shared path is occupied. AFC's
        # loaded_to_hub flag means that this lane is staged at its calibrated
        # pre-Hub parking point. It does not mean the Hub switch is triggered.
        hub = lane.hub_obj
        if (not hub or not getattr(hub, 'switch_pin', None)
                or hub.is_virtual_pin() or hub.state
                or self.afc.current
                or not lane.prep_state or not lane.load_state
                or any(item.tool_loaded
                       or getattr(item, 'prep_active', False)
                       for item in self.afc.lanes.values())):
            return 0.
        drive = lane.drive_stepper or lane
        key = 'afc_pn532:' + reader.lane
        if (getattr(drive, '_synced_to_extruder', None)
                or getattr(drive, '_manual_axis_pos', 0.) != 0.
                or getattr(drive, '_endstops', {}).get(key, (None,))[0] is not reader.endstop):
            logger.warning('[afc_pn532 %s] check drive state and homing_endstop_pins',
                           reader.lane)
            return 0.
        limit = reader.scan_distance
        if not math.isfinite(limit) or limit <= 0.:
            return 0.
        return limit

    def _set_empty_lane_color(self, lane, reader):
        """Prevent Fluidd from rendering an empty lane fill as black."""
        spool_id = getattr(lane, 'spool_id', None)
        color = getattr(lane, 'color', '')
        if (spool_id not in (None, '', 0, '0')
                or (isinstance(color, str)
                    and color.strip() not in ('', '#'))):
            return False
        lane.color = EMPTY_FILAMENT_COLOR
        lane.multi_color = []
        lane.color_mode = ''
        logger.info('[afc_pn532 %s] using transparent color for unclassified lane',
                    reader.lane)
        return True

    @staticmethod
    def _left_neighbor(lane):
        """Use AFC unit membership and physical indices, independent of names."""
        lanes = list(getattr(lane.unit_obj, 'lanes', {}).values())
        if (not any(item is lane for item in lanes)
                or any(item.unit_obj is not lane.unit_obj
                       or type(getattr(item, 'index', None)) is not int
                       for item in lanes)
                or len({item.index for item in lanes}) != len(lanes)):
            raise AFCPN532Error('cannot identify left neighbor for %s '
                                'from AFC unit lane indices' % lane.name)
        lanes.sort(key=lambda item: item.index)
        position = next(i for i, item in enumerate(lanes) if item is lane)
        if position == 0:
            return None
        neighbor = lanes[position - 1]
        if neighbor.index != lane.index - 1:
            raise AFCPN532Error('missing adjacent AFC lane index before %s' % lane.name)
        return neighbor

    def _check_neighbor_path(self, lane, *, after_return=False):
        self._check_motor_idle(lane, after_return=after_return)
        hub = lane.hub_obj
        if (not lane.prep_state or not lane.load_state
                or not hub or not getattr(hub, 'switch_pin', None)
                or hub.is_virtual_pin() or hub.state or self.afc.current
                or any(item.tool_loaded for item in self.afc.lanes.values())):
            raise AFCPN532Error('neighbor clearance requires target PREP/LOAD '
                                'and an empty physical Hub and toolhead path')

    def _clear_neighbor(self, reader, lane, gcmd, uid, neighbor, duration, speed):
        self._check_neighbor_path(lane)
        self._debug_report(
            reader, gcmd, 'stationary UID=%s; clearing left neighbor %s '
            'for %.3f s at speed=%.3f' % (
                uid, neighbor.name, duration, speed))
        # A tray can hold a spool with no filament inserted. Do not gate the
        # neighboring motor on its PREP/LOAD sensors, weight, or spool_id.
        self._pulse_motor(neighbor, duration, speed, require_reverse=True)
        self._check_neighbor_path(lane)
        fresh_uid = reader.read_uid()
        self._debug_report(reader, gcmd, 'left-neighbor clearance reread UID=%s' %
                           (fresh_uid or 'none'))
        return fresh_uid

    def _auto_scan(self, reader, lane, gcmd):
        if (not reader.initialized or not lane.load_state or not lane.prep_state
                or lane.tool_loaded or lane.is_direct_hub()
                or self.afc.function.is_printing(check_movement=True)):
            return
        self._set_empty_lane_color(lane, reader)
        uid = reader.read_uid()
        duration, speed = self.neighbor_clear_time, self.neighbor_clear_speed
        neighbor = (self._left_neighbor(lane)
                    if uid and self.neighbor_clearance and duration else None)
        if neighbor is not None:
            uid = self._clear_neighbor(reader, lane, gcmd, uid, neighbor, duration, speed)
        if uid:
            self._report_auto_tag(gcmd, reader, uid, None,
                                  parse_on_miss=reader.tag_parsing,
                                  before_rewind=neighbor is not None)
        else:
            self._moving_scan(reader, lane, gcmd)

        # Only a normal return (including a miss) permits another motor move.
        # Klipper keeps idle_timeout in Printing while we hold the G-code
        # mutex. Drain our own motion directly and still check print_stats.
        if neighbor is not None:
            if self.printer.is_shutdown():
                raise AFCPN532Error('shutdown before left-neighbor rewind')
            self.printer.lookup_object('toolhead').wait_moves()
            self._check_neighbor_path(lane, after_return=True)
            self._debug_report(
                reader, gcmd, 'rewinding left neighbor %s for %.3f s at speed=%.3f'
                % (neighbor.name, duration, speed))
            self._pulse_motor(neighbor, duration, speed, reverse=True)

    def _moving_scan(self, reader, lane, gcmd):
        uid = None
        travel = self._scan_travel(lane, reader)
        if not travel:
            logger.info('[afc_pn532 %s] no safe travel for a moving scan', reader.lane)
            return
        self._debug_report(
            reader, gcmd,
            'stationary read missed; moving scan distance=%.1f speed=%.1f accel=%.1f' %
            (abs(travel), reader.scan_speed, reader.scan_accel), level=2)
        drive = lane.drive_stepper or lane
        # The callback holds the G-code mutex. AFC must not acquire it again.
        drive.do_enable(True)
        try:
            homed, moved, error = drive.home_to(
                'afc_pn532:' + reader.lane, travel, reader.scan_speed,
                reader.scan_accel, True, True, travel < 0., gcmd='sub_command')
            if error or not math.isfinite(moved) or abs(moved) > abs(travel) + .1:
                raise AFCPN532Error('homing failed, check lane position before continuing')
            self._debug_report(
                reader, gcmd,
                'moving scan completed homed=%s moved=%.2f' % (homed, moved), level=2)
            try:
                if homed:
                    detected = reader.last_uid
                    try:
                        uid, metadata = reader.read_tag(parse_metadata=True)
                    except Exception as exc:
                        # The virtual endstop already identified this UID. A
                        # rich-memory read can fail independently, so preserve
                        # the UID for Spoolman matching instead of losing the
                        # entire scan result.
                        logger.warning(
                            '[afc_pn532 %s] rich-tag read failed after probe UID %s: %s',
                            reader.lane, detected or '-', exc)
                        uid, metadata = detected, {}
                    if detected and uid and _uid_normalize(detected) != _uid_normalize(uid):
                        raise AFCPN532Error('tag changed after the probe stopped')
                    if detected and not uid:
                        uid = reader.last_uid = detected
                    if uid:
                        # Start the lane update or asynchronous Spoolman lookup
                        # while the tag is still at the reader. Direct AFC
                        # metadata updates finish here. Spoolman HTTP work stays
                        # asynchronous and is applied by its reactor callback.
                        self._report_auto_tag(
                            gcmd, reader, uid, metadata, parse_on_miss=False)
            finally:
                # AFC returns an absolute distance on a hit and may return
                # a signed distance on a normal full-travel miss.
                if moved:
                    if self.printer.is_shutdown() or not lane.prep_state or not lane.load_state:
                        raise AFCPN532Error('sensor or shutdown during scan, check lane position')
                    lane.move(-math.copysign(moved, travel), reader.scan_speed,
                              reader.scan_accel, assist_active=travel > 0.,
                              gcmd='sub_command')
        finally:
            drive.do_enable(False)
        if not uid:
            logger.info('[afc_pn532 %s] no readable tag within %.1f mm',
                        reader.lane, abs(travel))

    def _report_auto_tag(self, gcmd, reader, uid, metadata, parse_on_miss=False,
                         before_rewind=False):
        # With Spoolman disabled, rich parsing is the primary path. If the
        # lookup service is unavailable, fall back to the same local parse.
        if metadata is None and not self.spoolman_lookup:
            self._debug_report(reader, gcmd,
                               'deep tag read started (Spoolman lookup disabled)')
            parsed_uid, metadata = reader.read_tag(
                parse_metadata=reader.tag_parsing)
            self._debug_report(reader, gcmd,
                               self._deep_read_result(parsed_uid, metadata))
        self._respond_info(gcmd, '[afc_pn532 %s] UID=%s' % (reader.lane, uid))
        self._report_tag_metadata(gcmd, reader, metadata)
        if self.spoolman_lookup:
            wait_for_read = before_rewind and parse_on_miss
            queued = self.lookup_spool(reader, uid, metadata,
                                       parse_on_miss=parse_on_miss,
                                       wait_for_read=wait_for_read)
            if not queued and metadata is None:
                self._debug_report(reader, gcmd,
                                   'deep tag read started (Spoolman unavailable)')
                parsed_uid, metadata = reader.read_tag(
                    parse_metadata=reader.tag_parsing)
                self._debug_report(reader, gcmd,
                                   self._deep_read_result(parsed_uid, metadata))
                self._report_tag_metadata(gcmd, reader, metadata)
            elif queued and not wait_for_read:
                self._debug_report(reader, gcmd,
                                   'Spoolman lookup queued for UID=%s' % uid)
        else:
            self._apply_tag_to_afc(reader, gcmd, metadata)

    def _report_tag_metadata(self, gcmd, reader, metadata):
        if not isinstance(metadata, dict):
            return
        summary = ['%s=%s' % (key, metadata[key])
                   for key in TAG_SUMMARY_FIELDS if metadata.get(key) is not None]
        if summary:
            gcmd.respond_info('[afc_pn532 %s] %s' %
                              (reader.lane, ' '.join(summary)))

    @staticmethod
    def _tag_number(metadata, key):
        """Return a finite numeric tag field without inventing a value."""
        value = metadata.get(key)
        if value is None or isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(number):
            return None
        return number

    @classmethod
    def _tag_temperatures(cls, metadata):
        """Use the same nozzle recommendation for AFC and Spoolman."""
        def temperature(key, limit=500):
            value = cls._tag_number(metadata, key)
            if value is not None and value.is_integer() and 0 < value < limit:
                return int(value)
            return None

        nozzle = temperature('extruder_temp')
        if nozzle is None:
            low, high = temperature('min_temp'), temperature('max_temp')
            if low is None or high is None:
                nozzle = low or high
            elif low <= high:
                # Happy Hare uses the midpoint when both bounds are known.
                nozzle = round((low + high) / 2)
        bed = temperature('bed_temp', 200)
        settings = {}
        if nozzle is not None:
            settings['extruder_temp'] = nozzle
        if bed is not None:
            settings['bed_temp'] = bed
        return settings

    def _apply_tag_to_afc(self, reader, gcmd, metadata):
        """Apply parsed metadata through AFC's public lane commands.

        This path is used only when Spoolman lookup is disabled. It deliberately
        leaves an already assigned Spoolman lane untouched and omits every
        command argument whose tag field is absent or invalid.
        """
        if not isinstance(metadata, dict):
            self._debug_report(reader, gcmd,
                               'AFC metadata apply skipped: no parsed fields')
            return
        if (getattr(self, 'spoolman_lookup_requested', False)
                and getattr(self, 'spoolman_config_state', 'resolved') == 'pending'):
            self._debug_report(
                reader, gcmd,
                'AFC metadata apply deferred: Moonraker Spoolman config check is pending')
            return
        afc = self.afc or self.printer.lookup_object('AFC', None)
        lane = getattr(afc, 'lanes', {}).get(reader.lane) if afc else None
        if lane is None or afc is None:
            logger.warning('[afc_pn532 %s] AFC metadata apply skipped: lane unavailable',
                           reader.lane)
            return
        spool_id = getattr(lane, 'spool_id', None)
        if spool_id not in (None, '', 0, '0'):
            self._debug_report(
                reader, gcmd,
                'AFC metadata apply skipped: lane already has Spoolman spool %s' %
                spool_id)
            return

        lane_name = reader.lane
        commands = []
        applied_fields = []
        skipped_fields = []

        color = _metadata_color(metadata.get('color_hex'))
        second_color = _metadata_color(metadata.get('second_color_hex'))
        if color and second_color:
            commands.append(
                'SET_COLOR LANE=%s COLORS=%s,%s COLOR_MODE=gradient' %
                (lane_name, color, second_color))
            applied_fields.extend(('color_hex', 'second_color_hex'))
        elif color:
            commands.append('SET_COLOR LANE=%s COLOR=%s' % (lane_name, color))
            applied_fields.append('color_hex')
        else:
            for key in ('color_hex', 'second_color_hex'):
                if metadata.get(key) is not None:
                    skipped_fields.append(key)

        material = _gcode_value(metadata.get('material'))
        material_args = []
        if material:
            material_args.append('MATERIAL=%s' % material)
            applied_fields.append('material')
        optional_material = (
            ('density', 'DENSITY'),
            ('diameter_mm', 'DIAMETER'),
            ('spool_weight_g', 'EMPTY_SPOOL_WEIGHT'),
        )
        optional_values = []
        for key, argument in optional_material:
            number = self._tag_number(metadata, key)
            if number is None:
                if metadata.get(key) is not None:
                    skipped_fields.append(key)
                continue
            optional_values.append((key, argument, number))
        if not material and optional_values:
            existing_material = _gcode_value(getattr(lane, 'material', None))
            if existing_material:
                material_args.append('MATERIAL=%s' % existing_material)
                logger.info('[afc_pn532 %s] tag has no material; retaining AFC material %s',
                            lane_name, existing_material)
            else:
                skipped_fields.extend(item[0] for item in optional_values)
                optional_values = []
        for key, argument, number in optional_values:
            text = ('%g' % number)
            material_args.append('%s=%s' % (argument, text))
            applied_fields.append(key)
        if material_args:
            commands.append('SET_MATERIAL LANE=%s %s' %
                            (lane_name, ' '.join(material_args)))

        weight = self._tag_number(metadata, 'weight_g')
        if weight is not None:
            commands.append('SET_WEIGHT LANE=%s WEIGHT=%g' % (lane_name, weight))
            applied_fields.append('weight_g')
        elif metadata.get('weight_g') is not None:
            skipped_fields.append('weight_g')

        filament_args = []
        brand = _gcode_value(metadata.get('brand'))
        material_detail = _gcode_value(metadata.get('material_detail'))
        if brand:
            filament_args.append('VENDOR=%s' % brand)
            applied_fields.append('brand')
        elif metadata.get('brand') is not None:
            skipped_fields.append('brand')
        if material_detail:
            filament_args.append('NAME=%s' % material_detail)
            applied_fields.append('material_detail')
        elif metadata.get('material_detail') is not None:
            skipped_fields.append('material_detail')
        if filament_args:
            commands.append('SET_FILAMENT_INFO LANE=%s %s' %
                            (lane_name, ' '.join(filament_args)))

        temperatures = self._tag_temperatures(metadata)
        if temperatures:
            temp_args = ['%s=%d' % (key.upper(), value)
                         for key, value in temperatures.items()]
            applied_fields.extend(temperatures)
            commands.append('AFC_SET_SPOOL_TEMP LANE=%s %s' %
                            (lane_name, ' '.join(temp_args)))
        for key in ('bed_temp', 'extruder_temp'):
            if metadata.get(key) is not None and key not in temperatures:
                skipped_fields.append(key)

        if not commands:
            self._debug_report(reader, gcmd,
                               'AFC metadata apply skipped: no applicable fields'
                               + ((' skipped=' + ','.join(skipped_fields))
                                  if skipped_fields else ''))
            return

        logger.info('[afc_pn532 %s] applying tag metadata to AFC: %s',
                    lane_name, ', '.join(applied_fields) or '-')
        if skipped_fields:
            logger.info('[afc_pn532 %s] AFC metadata fields skipped: %s',
                        lane_name, ', '.join(skipped_fields))
        succeeded = []
        for command in commands:
            try:
                logger.info('[afc_pn532 %s] AFC command: %s', lane_name, command)
                afc.run_script(command, gcmd=gcmd)
                succeeded.append(command.split(' ', 1)[0])
            except Exception as exc:
                logger.warning('[afc_pn532 %s] AFC metadata command failed: %s (%s)',
                               lane_name, command, exc)
        self._debug_report(
            reader, gcmd,
            'AFC metadata apply complete commands=%s' %
            (','.join(succeeded) if succeeded else 'none'))

    def cmd_status(self, gcmd):
        for reader in self.readers.values():
            status = reader.status()
            gcmd.respond_info('[afc_pn532 %s] initialized=%s present=%s UID=%s gain=%s firmware={%s} error=%s'
                              % (status['lane'], status['initialized'],
                                 status['present'], status['uid'] or '-',
                                 status['rx_gain'],
                                 _firmware_summary(status['firmware_version']),
                                 status['error'] or '-'))

    def _spoolman_request(self, moonraker, method, path, body=None):
        payload = {'request_method': method, 'path': path}
        if body is not None:
            # Moonraker's Spoolman proxy forwards dict/list bodies as JSON and
            # adds the application/json header. A JSON string is forwarded
            # without that header, so Spoolman rejects create requests with 422.
            payload['body'] = body
        request = Request(
            urljoin(moonraker.host, 'server/spoolman/proxy'),
            json.dumps(payload).encode(),
            headers={'Content-Type': 'application/json'})
        return moonraker._get_results(request, print_error=False)

    @staticmethod
    def _spool_list(result):
        return result if isinstance(result, list) else []

    def lookup_spool(self, reader, uid, metadata=None, *, parse_on_miss=False,
                     wait_for_read=False):
        afc = self.afc or self.printer.lookup_object('AFC', None)
        moonraker = getattr(afc, 'moonraker', None) if afc is not None else None
        lane = getattr(afc, 'lanes', {}).get(reader.lane) if afc else None
        if moonraker is None or lane is None:
            logger.info('[afc_pn532 %s] AFC/Spoolman is not ready', reader.lane)
            return False
        generation = self._lookup_generation.get(reader.lane, 0) + 1
        self._lookup_generation[reader.lane] = generation
        previous_spool_id = getattr(lane, 'spool_id', None)
        # A stationary miss may still need the antenna. Keep the left tag
        # clear through that read, but leave all HTTP work on AFC's worker.
        completion = self.reactor.completion() if wait_for_read else None
        moonraker._write_queue.put_nowait((self._lookup_spool_worker,
                                           (moonraker, lane, reader, uid, metadata,
                                            generation, previous_spool_id,
                                            parse_on_miss, completion)))
        if completion is not None:
            matches = completion.wait(self.reactor.monotonic() + NEIGHBOR_LOOKUP_TIMEOUT)
            if matches is None:
                logger.warning('[afc_pn532 %s] Spoolman lookup timed out before '
                               'neighbor rewind, ignoring late result for UID %s',
                               reader.lane, uid)
            elif not self.printer.is_shutdown():
                self._apply_spool_result(lane, reader, _uid_normalize(uid), matches,
                                         generation, previous_spool_id,
                                         parse_on_miss, moonraker)
        return True

    def _lookup_spool_worker(self, moonraker, lane, reader, uid, metadata=None,
                             generation=None, previous_spool_id=None,
                             parse_on_miss=False, completion=None):
        uid = _uid_normalize(uid)
        result = self._spoolman_request(
            moonraker, 'GET', '/v1/spool?tag=%s' % quote(uid, safe=''))
        matches = _find_spool_matches(self._spool_list(result), uid,
                                      self.spoolman_rfid_key)
        # Older Spoolman versions and legacy AFC/HH extra fields do not honor
        # the native tag filter. Keep a compatibility fallback for those.
        if not matches:
            result = self._spoolman_request(moonraker, 'GET', '/v1/spool')
            matches = _find_spool_matches(self._spool_list(result), uid,
                                          self.spoolman_rfid_key)
        matches = self._resolve_metadata_spool_worker(
            moonraker, uid, metadata, matches)
        if not matches and metadata is not None and getattr(self, 'spoolman_auto_create', False):
            created = self._create_spool_worker(moonraker, uid, metadata)
            if created is not None:
                matches = [created]
        if completion is not None:
            # A late completion cannot trigger a new read after rewind.
            self.reactor.async_complete(completion, matches)
            return
        self._queue_spool_result(lane, reader, uid, matches, generation,
                                 previous_spool_id, parse_on_miss,
                                 moonraker)

    def _resolve_metadata_spool_worker(self, moonraker, uid, metadata, matches):
        spool_id = _metadata_spoolman_id(metadata)
        if matches and spool_id is not None:
            if len(matches) == 1 and matches[0].get('id') != spool_id:
                logger.warning('UID %s maps to spool %s, but tag names spool %s',
                               uid, matches[0].get('id'), spool_id)
                return []
        elif not matches and spool_id is not None:
            detail = self._spoolman_request(
                moonraker, 'GET', '/v1/spool/%d' % spool_id)
            if isinstance(detail, dict) and detail.get('id') == spool_id:
                return [detail]
        return matches

    def _find_or_create_vendor(self, moonraker, name):
        name = str(name or 'Generic').strip() or 'Generic'
        vendors = self._spoolman_request(
            moonraker, 'GET', '/v1/vendor?name=%s' % quote(name, safe=''))
        for vendor in self._spool_list(vendors):
            if str(vendor.get('name', '')).strip().casefold() == name.casefold():
                return vendor.get('id')
        created = self._spoolman_request(
            moonraker, 'POST', '/v1/vendor', {'name': name})
        return created.get('id') if isinstance(created, dict) else None

    def _find_or_create_filament(self, moonraker, metadata):
        material = str(metadata.get('material') or '').strip()
        if not material:
            return None
        brand = str(metadata.get('brand') or 'Generic').strip() or 'Generic'
        color = str(metadata.get('color_hex') or '').strip().lstrip('#').upper()
        tag_weight = self._tag_number(metadata, 'weight_g')
        default_weight = (tag_weight if tag_weight and tag_weight > 0
                          else DEFAULT_SPOOL_WEIGHT_G)
        vendor_id = self._find_or_create_vendor(moonraker, brand)
        if vendor_id is None:
            return None
        filaments = self._spoolman_request(
            moonraker, 'GET', '/v1/filament?vendor_id=%s' % vendor_id)
        for filament in self._spool_list(filaments):
            existing_vendor_id = filament.get('vendor_id')
            if existing_vendor_id is None and isinstance(filament.get('vendor'), dict):
                existing_vendor_id = filament['vendor'].get('id')
            if (existing_vendor_id == vendor_id
                    and str(filament.get('material', '')).casefold() == material.casefold()
                    and (not color or str(filament.get('color_hex', '')).upper() == color)):
                filament_id = filament.get('id')
                try:
                    filament_weight = float(filament.get('weight') or 0)
                except (TypeError, ValueError):
                    filament_weight = 0
                if not math.isfinite(filament_weight) or filament_weight <= 0:
                    updated = self._spoolman_request(
                        moonraker, 'PATCH', '/v1/filament/%d' % filament_id,
                        {'weight': default_weight})
                    if not isinstance(updated, dict):
                        logger.warning(
                            'Could not set a positive weight on Spoolman filament %s',
                            filament_id)
                        return None
                    filament_weight = float(
                        updated.get('weight') or default_weight)
                return filament_id, filament_weight
        body = {
            'name': '%s %s' % (brand, material),
            'vendor_id': int(vendor_id), 'material': material,
            'density': float(metadata.get('density', 1.24) or 1.24),
            'diameter': float(metadata.get('diameter_mm', 1.75) or 1.75),
        }
        if color:
            body['color_hex'] = color
        body['weight'] = default_weight
        for key, value in self._tag_temperatures(metadata).items():
            body['settings_' + key] = value
        created = self._spoolman_request(moonraker, 'POST', '/v1/filament', body)
        if not isinstance(created, dict) or created.get('id') is None:
            return None
        return created['id'], float(created.get('weight') or default_weight)

    def _create_spool_worker(self, moonraker, uid, metadata):
        filament = self._find_or_create_filament(moonraker, metadata)
        if filament is None:
            logger.info('UID %s has no usable filament metadata for auto-create', uid)
            return None
        filament_id, filament_weight = filament
        weight = self._tag_number(metadata, 'weight_g') or filament_weight
        if not math.isfinite(weight) or weight <= 0:
            weight = filament_weight or DEFAULT_SPOOL_WEIGHT_G
        body = {'filament_id': int(filament_id)}
        body['initial_weight'] = weight
        body['remaining_weight'] = weight
        spool = self._spoolman_request(moonraker, 'POST', '/v1/spool', body)
        if not isinstance(spool, dict) or spool.get('id') is None:
            return None
        linked = self._spoolman_request(
            moonraker, 'POST', '/v1/spool/%d/tag' % spool['id'],
            {'uid': uid, 'format': metadata.get('tag_format', 'pn532')})
        if not isinstance(linked, dict):
            logger.warning('Created Spoolman spool %s but could not link UID %s',
                           spool['id'], uid)
            return None
        logger.info('Created and linked Spoolman spool %s for UID %s',
                    spool['id'], uid)
        return spool

    def _queue_spool_result(self, lane, reader, uid, matches, generation,
                            previous_spool_id, parse_on_miss, moonraker):
        self.reactor.register_async_callback(
            lambda eventtime: self._apply_spool_result(
                lane, reader, uid, matches, generation, previous_spool_id,
                parse_on_miss, moonraker))

    def _apply_spool_result(self, lane, reader, uid, matches, generation=None,
                            previous_spool_id=None, parse_on_miss=False,
                            moonraker=None):
        if (generation is not None
                and self._lookup_generation.get(reader.lane) != generation):
            logger.info('[afc_pn532 %s] ignoring stale Spoolman lookup for UID %s',
                        reader.lane, uid)
            return
        if (generation is not None
                and _uid_normalize(getattr(reader, 'last_uid', None)) != uid):
            logger.info('[afc_pn532 %s] ignoring superseded UID %s', reader.lane, uid)
            return
        if (generation is not None
                and getattr(lane, 'spool_id', None) != previous_spool_id):
            logger.info('[afc_pn532 %s] lane spool changed during lookup', reader.lane)
            return
        if len(matches) != 1 and parse_on_miss:
            self._debug_report(reader, self.gcode,
                               'deep tag read started (Spoolman miss)')
            try:
                parsed_uid, metadata = reader.read_tag(parse_metadata=True)
            except Exception as exc:
                logger.warning('[afc_pn532 %s] rich-tag fallback failed: %s',
                               reader.lane, exc)
                parsed_uid, metadata = None, None
                self._debug_report(reader, self.gcode,
                                   'deep tag read result=error error=%s' % exc)
            else:
                if _uid_normalize(parsed_uid) != uid:
                    self._debug_report(
                        reader, self.gcode,
                        'deep tag read result=UID mismatch expected=%s actual=%s' %
                        (uid, _uid_normalize(parsed_uid) or '-'))
                else:
                    self._debug_report(
                        reader, self.gcode,
                        self._deep_read_result(parsed_uid, metadata))
            if _uid_normalize(parsed_uid) == uid:
                self._report_tag_metadata(self.gcode, reader, metadata)
                # A plain parse result is only reported when auto-create is
                # disabled. Embedded spool IDs and auto-create need another
                # background request, while the Klipper reactor stays free.
                needs_resolution = (metadata is not None and (
                    getattr(self, 'spoolman_auto_create', False)
                    or _metadata_spoolman_id(metadata) is not None))
                if moonraker is not None and needs_resolution:
                    generation = self._lookup_generation.get(reader.lane, generation)
                    previous_spool_id = getattr(lane, 'spool_id', None)
                    moonraker._write_queue.put_nowait((
                        self._resolve_after_parse_worker,
                        (moonraker, lane, reader, uid, metadata, generation,
                         previous_spool_id)))
                return
        if len(matches) != 1:
            logger.warning('[afc_pn532 %s] UID %s matched %d Spoolman spools; lane unchanged',
                           reader.lane, uid, len(matches))
            return
        spool_id = matches[0].get('id')
        try:
            self.afc.spool.set_spoolID(lane, int(spool_id), gcmd='callback')
            logger.info('[afc_pn532 %s] UID %s assigned Spoolman spool %s',
                        reader.lane, uid, spool_id)
        except Exception as exc:
            logger.warning('[afc_pn532 %s] could not assign spool %s: %s',
                           reader.lane, spool_id, exc)

    def _resolve_after_parse_worker(self, moonraker, lane, reader, uid,
                                    metadata, generation, previous_spool_id):
        matches = self._resolve_metadata_spool_worker(
            moonraker, uid, metadata, [])
        if not matches and getattr(self, 'spoolman_auto_create', False):
            created = self._create_spool_worker(moonraker, uid, metadata)
            if created is not None:
                matches = [created]
        self._queue_spool_result(lane, reader, uid, matches, generation,
                                 previous_spool_id, False, moonraker)


def load_config(config):
    return AFCPN532Manager(config)


def load_config_prefix(config):
    printer = config.get_printer()
    manager = printer.lookup_object('afc_pn532', None)
    if manager is None:
        manager = printer.load_object(config, 'afc_pn532')
    return AFCPN532Reader(config, manager)
