# AFC-PN532-UART adapter for AFC BoxTurtle lanes.
#
# Copyright (C) 2026 jacksky6
# This file may be distributed under the terms of the GNU GPLv3 license, or
# (at your option) any later version.

from collections import OrderedDict
import json
from urllib.parse import urlencode, urljoin
from urllib.request import Request

from .afc_pn532_impl.pn532_uart import PN532UARTDriver
from .afc_pn532_impl.transport import MCUUARTTransport
from .afc_pn532_impl.log import logger
from .afc_pn532_impl import tag_parser

MAX_SCAN_DISTANCE = 200.0
RX_GAIN_DB = (18, 23, 33, 38, 43, 48)
CMD_INIT = 'RFID_HUB_INIT'
CMD_READ = 'RFID_HUB_READ'
CMD_STATUS = 'RFID_HUB_STATUS'
CMD_SCAN = 'RFID_HUB_SCAN'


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
        if not self._trigger_time:
            raise self.printer.command_error(
                'No PN532 tag detected on lane %s' % self.reader.lane)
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
        self.scan_timeout = config.getfloat(
            'scan_timeout', manager.default_scan_timeout, above=0.)
        self.scan_distance = config.getfloat(
            'scan_distance', manager.default_scan_distance, minval=0.,
            maxval=MAX_SCAN_DISTANCE)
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
        uid = self.driver.read_tag(timeout=self.scan_timeout + .1)
        self.present = uid is not None
        self.last_uid = uid
        return uid

    def read_tag(self):
        """Read a UID first, then best-effort rich metadata from supported tags."""
        if not self.initialized:
            raise AFCPN532Error('reader is not initialized')
        target = self.driver.read_target(timeout=self.scan_timeout + .1)
        if target is None:
            self.present = False
            self.last_uid = None
            return None, None
        uid = target.get('uid')
        self.present = uid is not None
        self.last_uid = uid
        if not uid or not self.tag_parsing:
            self.driver._release_current_target(reason='afc_uid_read_complete')
            return uid, None
        metadata = None
        try:
            raw = self._read_tag_memory(target)
            if raw:
                metadata = tag_parser.parse_tag(raw, uid_hex=uid)
                if tag_parser.is_parse_error(metadata):
                    logger.info('[afc_pn532 %s] UID=%s rich-tag parse failed: %s',
                                self.lane, uid, metadata.get('error'))
                    metadata = None
                elif metadata:
                    logger.info('[afc_pn532 %s] UID=%s format=%s material=%s',
                                self.lane, uid, metadata.get('tag_format'),
                                metadata.get('material'))
        except Exception as exc:
            logger.warning('[afc_pn532 %s] UID=%s rich-tag read failed: %s',
                           self.lane, uid, exc)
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
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.readers = OrderedDict()
        self._lookup_generation = {}
        self.afc = None
        self.spoolman_lookup = config.getboolean('spoolman_lookup', True)
        self.probe_poll_interval = config.getfloat('probe_poll_interval', .02,
                                                   above=0.)
        self.spoolman_rfid_key = config.get('spoolman_rfid_key', 'rfid')
        self.default_rx_gain = _validate_rx_gain(
            config, config.getint('rx_gain', 38))
        self.default_scan_timeout = config.getfloat(
            'scan_timeout', .35, above=0.)
        self.default_scan_distance = config.getfloat(
            'scan_distance', 0., minval=0., maxval=MAX_SCAN_DISTANCE)
        self.default_scan_speed = config.getfloat('scan_speed', 5., above=0.)
        self.default_scan_accel = config.getfloat(
            'scan_accel', 100., above=0.)
        self.default_tag_parsing = config.getboolean('tag_parsing', True)
        self.default_debug = config.getint('debug', 1, minval=0, maxval=4)
        self._register_pin_chip()
        self.gcode.register_command(CMD_INIT, self.cmd_init,
                                    desc='Initialize AFC PN532 UART readers')
        self.gcode.register_command(CMD_READ, self.cmd_read,
                                    desc='Read one AFC PN532 UID and resolve Spoolman')
        self.gcode.register_command(CMD_STATUS, self.cmd_status,
                                    desc='Show AFC PN532 UART reader status')
        self.gcode.register_command(CMD_SCAN, self.cmd_scan,
                                    desc='Move one AFC lane through its PN532 reader')
        self.printer.register_event_handler('klippy:connect', self._handle_connect)
        self.printer.register_event_handler('klippy:ready', self._handle_ready)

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

    def _handle_ready(self):
        if self.afc is None:
            self.afc = self.printer.lookup_object('AFC', None)

    def initialize_all(self):
        for reader in self.readers.values():
            reader.initialize()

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
        uid, metadata = reader.read_tag()
        if uid is None:
            gcmd.respond_info('[afc_pn532 %s] no tag' % reader.lane)
            return
        gcmd.respond_info('[afc_pn532 %s] UID=%s' % (reader.lane, uid))
        self._report_tag_metadata(gcmd, reader, metadata)
        if self.spoolman_lookup:
            self.lookup_spool(reader, uid, metadata)

    def cmd_scan(self, gcmd):
        """Optionally move one idle AFC lane through its configured reader."""
        reader = self._reader_from_gcmd(gcmd)
        if reader.scan_distance <= 0.:
            raise gcmd.error('%s has scan_distance=0; enable bounded scanning in its config'
                             % reader.lane)
        afc = self.afc or self.printer.lookup_object('AFC', None)
        lane = getattr(afc, 'lanes', {}).get(reader.lane) if afc else None
        if lane is None:
            raise gcmd.error('AFC lane %s is not available' % reader.lane)
        if afc.function.is_printing(check_movement=True):
            raise gcmd.error('AFC PN532 scan requires an idle printer')
        if getattr(lane, 'loaded_to_hub', False):
            raise gcmd.error('lane %s is already loaded to the hub' % reader.lane)
        if not getattr(lane, 'raw_load_state', False):
            raise gcmd.error('lane %s must have filament present at its LOAD sensor'
                             % reader.lane)
        if not reader.initialized:
            raise gcmd.error('reader %s is not initialized' % reader.lane)

        # AFC's lane move API owns selector and assist handling. The extra
        # endstop must be listed in homing_endstop_pins for this lane.
        drive = getattr(lane, 'drive_stepper', None) or lane
        endstop = 'afc_pn532:%s' % reader.lane
        moved = 0.
        homed = False
        error = False
        restore_error = None
        try:
            homed, moved, error = drive.home_to(
                endstop, reader.scan_distance, reader.scan_speed,
                reader.scan_accel, True, True, False)
            if error:
                raise gcmd.error('PN532 scan failed while moving lane %s' % reader.lane)
            uid, metadata = reader.read_tag()
        finally:
            # Return to the pre-scan position even when the tag read or homing
            # reports an error. AFC's one-dimensional lane API accepts a plain
            # reverse move for this bounded correction.
            if moved:
                try:
                    lane.move(-abs(moved), reader.scan_speed, reader.scan_accel,
                              assist_active=False)
                except Exception as exc:
                    restore_error = exc
                    logger.error('[afc_pn532 %s] could not restore scan position: %s',
                                 reader.lane, exc)
        if restore_error is not None:
            raise gcmd.error('PN532 scan could not restore lane %s to its start position: %s'
                             % (reader.lane, restore_error))
        if not homed:
            gcmd.respond_info('[afc_pn532 %s] no tag within %.1f mm' %
                              (reader.lane, reader.scan_distance))
            return
        if uid is None:
            gcmd.respond_info('[afc_pn532 %s] tag presence ended without a UID' %
                              reader.lane)
            return
        gcmd.respond_info('[afc_pn532 %s] UID=%s' % (reader.lane, uid))
        self._report_tag_metadata(gcmd, reader, metadata)
        if self.spoolman_lookup:
            self.lookup_spool(reader, uid, metadata)

    def _report_tag_metadata(self, gcmd, reader, metadata):
        if not isinstance(metadata, dict):
            return
        fields = ('tag_format', 'brand', 'material', 'material_detail',
                  'color_hex', 'spoolman_id')
        summary = ['%s=%s' % (key, metadata[key])
                   for key in fields if metadata.get(key) is not None]
        if summary:
            gcmd.respond_info('[afc_pn532 %s] %s' %
                              (reader.lane, ' '.join(summary)))

    def cmd_status(self, gcmd):
        for reader in self.readers.values():
            status = reader.status()
            gcmd.respond_info('[afc_pn532 %s] initialized=%s present=%s UID=%s gain=%s firmware={%s} error=%s'
                              % (status['lane'], status['initialized'],
                                 status['present'], status['uid'] or '-',
                                 status['rx_gain'],
                                 _firmware_summary(status['firmware_version']),
                                 status['error'] or '-'))

    def lookup_spool(self, reader, uid, metadata=None):
        afc = self.afc or self.printer.lookup_object('AFC', None)
        moonraker = getattr(afc, 'moonraker', None) if afc is not None else None
        lane = getattr(afc, 'lanes', {}).get(reader.lane) if afc else None
        if moonraker is None or lane is None:
            logger.info('[afc_pn532 %s] AFC/Spoolman is not ready', reader.lane)
            return
        generation = self._lookup_generation.get(reader.lane, 0) + 1
        self._lookup_generation[reader.lane] = generation
        previous_spool_id = getattr(lane, 'spool_id', None)
        moonraker._write_queue.put_nowait((self._lookup_spool_worker,
                                           (moonraker, lane, reader, uid, metadata,
                                            generation, previous_spool_id)))

    def _lookup_spool_worker(self, moonraker, lane, reader, uid, metadata=None,
                             generation=None, previous_spool_id=None):
        request = Request(
            urljoin(moonraker.host, 'server/spoolman/proxy'),
            urlencode({'request_method': 'GET', 'path': '/v1/spool'}).encode())
        result = moonraker._get_results(request, print_error=False)
        uid = _uid_normalize(uid)
        matches = _find_spool_matches(result, uid, self.spoolman_rfid_key)
        spool_id = _metadata_spoolman_id(metadata)
        if matches and spool_id is not None:
            if len(matches) == 1 and matches[0].get('id') != spool_id:
                logger.warning(
                    '[afc_pn532 %s] UID %s maps to spool %s, but the tag names spool %s; lane unchanged',
                    reader.lane, uid, matches[0].get('id'), spool_id)
                matches = []
        elif not matches and spool_id is not None:
            detail_request = Request(
                urljoin(moonraker.host, 'server/spoolman/proxy'),
                urlencode({'request_method': 'GET',
                           'path': '/v1/spool/%d' % spool_id}).encode())
            detail = moonraker._get_results(detail_request, print_error=False)
            if isinstance(detail, dict) and detail.get('id') == spool_id:
                matches = [detail]
        self.reactor.register_async_callback(
            lambda eventtime: self._apply_spool_result(
                lane, reader, uid, matches, generation, previous_spool_id))

    def _apply_spool_result(self, lane, reader, uid, matches, generation=None,
                            previous_spool_id=None):
        if (generation is not None
                and self._lookup_generation.get(reader.lane) != generation):
            logger.info('[afc_pn532 %s] ignoring stale Spoolman lookup for UID %s',
                        reader.lane, uid)
            return
        if (generation is not None
                and _uid_normalize(getattr(reader, 'last_uid', None)) != uid):
            logger.info('[afc_pn532 %s] ignoring Spoolman result for superseded UID %s',
                        reader.lane, uid)
            return
        if (generation is not None
                and getattr(lane, 'spool_id', None) != previous_spool_id):
            logger.info('[afc_pn532 %s] lane spool changed during lookup; preserving the current assignment',
                        reader.lane)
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


def load_config(config):
    return AFCPN532Manager(config)


def load_config_prefix(config):
    printer = config.get_printer()
    manager = printer.lookup_object('afc_pn532', None)
    if manager is None:
        manager = printer.load_object(config, 'afc_pn532')
    return AFCPN532Reader(config, manager)

