# AFC-PN532-UART adapter for AFC BoxTurtle lanes.
#
# Copyright (C) 2026 jacksky6
# This file may be distributed under the terms of the GNU GPLv3 license, or
# (at your option) any later version.

from collections import OrderedDict
from urllib.parse import urlencode, urljoin
from urllib.request import Request

from afc_pn532_impl.pn532_uart import PN532UARTDriver
from afc_pn532_impl.transport import MCUUARTTransport
from afc_pn532_impl.log import logger


class AFCPN532Error(Exception):
    pass


def _uid_normalize(value):
    return ''.join(ch for ch in str(value or '').strip().upper()
                   if ch in '0123456789ABCDEF')


def _find_spool_matches(spools, uid, key='rfid'):
    """Return only exact extra-field UID matches, preserving ambiguity."""
    uid = _uid_normalize(uid)
    matches = []
    for spool in spools if isinstance(spools, list) else []:
        extra = spool.get('extra') or {}
        values = extra.get(key, '')
        if isinstance(values, (list, tuple)):
            values = ','.join(map(str, values))
        if any(_uid_normalize(value) == uid for value in str(values).split(',')):
            matches.append(spool)
    return matches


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
        self._probe_active = False

        self.uart_mcu = config.get('uart_mcu', '').strip()
        if not self.uart_mcu:
            raise config.error('[%s] uart_mcu is required' % self.name)
        self.uart_channel = config.getint('uart_channel', 0, minval=0, maxval=3)
        self.rx_gain = config.getint('rx_gain', 23)
        self.scan_timeout = config.getfloat('scan_timeout', .35, above=0.)
        self.scan_distance = config.getfloat('scan_distance', 0., minval=0.)
        self.scan_speed = config.getfloat('scan_speed', 5., above=0.)
        self.scan_accel = config.getfloat('scan_accel', 100., above=0.)
        self.debug = config.getint('debug', 1, minval=0, maxval=4)
        self.transport = MCUUARTTransport(config)
        self.driver = PN532UARTDriver(
            '', self.name, transceive_delay=self.scan_timeout,
            debug=self.debug, uart_transport=self.transport)
        self.endstop = AFCPN532Endstop(self)
        manager.add_reader(self)

    def initialize(self):
        try:
            self.driver.init()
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

    def status(self):
        return {
            'lane': self.lane, 'port': self.transport.port_name,
            'initialized': self.initialized, 'present': self.present,
            'uid': self.last_uid, 'rx_gain': self.rx_gain,
            'error': self.last_error, 'scan_distance': self.scan_distance,
        }


class AFCPN532Manager:
    def __init__(self, config):
        self.config = config
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object('gcode')
        self.readers = OrderedDict()
        self.afc = None
        self.spoolman_lookup = config.getboolean('spoolman_lookup', True)
        self.probe_poll_interval = config.getfloat('probe_poll_interval', .02,
                                                   above=0.)
        self.spoolman_rfid_key = config.get('spoolman_rfid_key', 'rfid')
        self._register_pin_chip()
        self.gcode.register_command('AFC_PN532_INIT', self.cmd_init,
                                    desc='Initialize AFC PN532 UART readers')
        self.gcode.register_command('AFC_PN532_READ', self.cmd_read,
                                    desc='Read one AFC PN532 UID and resolve Spoolman')
        self.gcode.register_command('AFC_PN532_STATUS', self.cmd_status,
                                    desc='Show AFC PN532 UART reader status')
        self.gcode.register_command('AFC_PN532_SCAN', self.cmd_scan,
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
        readers = [self.readers[lane]] if lane else list(self.readers.values())
        for reader in readers:
            if not reader.initialize():
                raise gcmd.error('%s initialization failed: %s' %
                                 (reader.lane, reader.last_error))
        gcmd.respond_info('AFC PN532 readers initialized')

    def cmd_read(self, gcmd):
        reader = self._reader_from_gcmd(gcmd)
        uid = reader.read_uid()
        if uid is None:
            gcmd.respond_info('[afc_pn532 %s] no tag' % reader.lane)
            return
        gcmd.respond_info('[afc_pn532 %s] UID=%s' % (reader.lane, uid))
        if self.spoolman_lookup:
            self.lookup_spool(reader, uid)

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
        if not reader.initialized:
            raise gcmd.error('reader %s is not initialized' % reader.lane)

        # AFC's lane move API owns selector and assist handling. The extra
        # endstop must be listed in homing_endstop_pins for this lane.
        drive = getattr(lane, 'drive_stepper', None) or lane
        endstop = 'afc_pn532:%s' % reader.lane
        moved = 0.
        homed = False
        error = False
        try:
            homed, moved, error = drive.home_to(
                endstop, reader.scan_distance, reader.scan_speed,
                reader.scan_accel, True, True, False)
            if error:
                raise gcmd.error('PN532 scan failed while moving lane %s' % reader.lane)
            uid = reader.read_uid()
        finally:
            # Return to the pre-scan position even when the tag read or homing
            # reports an error. AFC's one-dimensional lane API accepts a plain
            # reverse move for this bounded correction.
            if moved:
                try:
                    lane.move(-abs(moved), reader.scan_speed, reader.scan_accel,
                              assist_active=False)
                except Exception as exc:
                    logger.error('[afc_pn532 %s] could not restore scan position: %s',
                                 reader.lane, exc)
        if not homed:
            gcmd.respond_info('[afc_pn532 %s] no tag within %.1f mm' %
                              (reader.lane, reader.scan_distance))
            return
        if uid is None:
            gcmd.respond_info('[afc_pn532 %s] tag presence ended without a UID' %
                              reader.lane)
            return
        gcmd.respond_info('[afc_pn532 %s] UID=%s' % (reader.lane, uid))
        if self.spoolman_lookup:
            self.lookup_spool(reader, uid)

    def cmd_status(self, gcmd):
        for reader in self.readers.values():
            status = reader.status()
            gcmd.respond_info('[afc_pn532 %s] initialized=%s present=%s UID=%s gain=%s error=%s'
                              % (status['lane'], status['initialized'],
                                 status['present'], status['uid'] or '-',
                                 status['rx_gain'], status['error'] or '-'))

    def lookup_spool(self, reader, uid):
        afc = self.afc or self.printer.lookup_object('AFC', None)
        moonraker = getattr(afc, 'moonraker', None) if afc is not None else None
        lane = getattr(afc, 'lanes', {}).get(reader.lane) if afc else None
        if moonraker is None or lane is None:
            logger.info('[afc_pn532 %s] AFC/Spoolman is not ready', reader.lane)
            return
        moonraker._write_queue.put_nowait((self._lookup_spool_worker,
                                           (moonraker, lane, reader, uid)))

    def _lookup_spool_worker(self, moonraker, lane, reader, uid):
        request = Request(
            urljoin(moonraker.host, 'server/spoolman/proxy'),
            urlencode({'request_method': 'GET', 'path': '/v1/spool'}).encode())
        result = moonraker._get_results(request, print_error=False)
        uid = _uid_normalize(uid)
        matches = _find_spool_matches(result, uid, self.spoolman_rfid_key)
        self.reactor.register_async_callback(
            lambda eventtime: self._apply_spool_result(lane, reader, uid, matches))

    def _apply_spool_result(self, lane, reader, uid, matches):
        if len(matches) != 1:
            logger.warning('[afc_pn532 %s] UID %s matched %d Spoolman spools; lane unchanged',
                           reader.lane, uid, len(matches))
            return
        spool_id = matches[0].get('id')
        try:
            self.afc.spool.set_spoolID(lane, int(spool_id))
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

