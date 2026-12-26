# Timed use of AFC's existing BoxTurtle spool motor outputs.
# Copyright (C) 2026 jacksky6
# This file may be distributed under the GNU GPLv3 license or any later version.

import math


DEFAULT_NEIGHBOR_CLEAR_TIME = 0.6
DEFAULT_NEIGHBOR_CLEAR_SPEED = 0.5
# AFC_assist.PIN_MIN_TIME, also used by AFCassistMotor._set_pin().
PIN_MIN_TIME = 0.100
SETTLE_TIME = 0.200


def validate_duration(value, allow_zero=False):
    if not math.isfinite(value) or value < 0.:
        raise ValueError('motor duration must be finite and nonnegative')
    if value == 0. and allow_zero:
        return value
    if value < PIN_MIN_TIME:
        raise ValueError('motor duration must be at least 0.1 seconds')
    return value


def validate_speed(value):
    if not math.isfinite(value) or not 0. < value <= 1.:
        raise ValueError('motor speed must be a finite PWM duty above 0 and at most 1')
    return value


def _output(lane, speed, reverse):
    espooler = getattr(lane, 'espooler', None)
    direction = 'reverse' if reverse else 'forward'
    motor = getattr(espooler, 'afc_motor_rwd' if reverse else 'afc_motor_fwd', None)
    move = getattr(espooler, 'move_reverse' if reverse else 'move_forwards', None)
    if motor is None or not callable(move):
        raise ValueError('%s has no %s N20 output' % (lane.name, direction))
    if not motor.is_pwm and speed != 1.:
        raise ValueError('%s %s N20 requires pwm: True for SPEED below 1' %
                         (lane.name, direction))
    return motor, move


def pulse_forward(lane, duration, reactor, printer,
                  speed=DEFAULT_NEIGHBOR_CLEAR_SPEED, *, require_reverse=False):
    """Check the rewind output before paying out slack during clearance."""
    if require_reverse:
        _output(lane, speed, reverse=True)
    return _pulse(lane, duration, reactor, printer, speed, reverse=False)


def pulse_reverse(lane, duration, reactor, printer,
                  speed=DEFAULT_NEIGHBOR_CLEAR_SPEED):
    return _pulse(lane, duration, reactor, printer, speed, reverse=True)


def _pulse(lane, duration, reactor, printer, speed, *, reverse):
    """Queue the selected output and its stop before yielding the reactor."""
    validate_duration(duration)
    validate_speed(speed)
    motor, move = _output(lane, speed, reverse)
    espooler = lane.espooler
    pins = [pin for pin in (
        espooler.afc_motor_fwd, espooler.afc_motor_rwd, espooler.afc_motor_enb)
        if pin is not None]
    now = espooler.mcu.estimated_print_time(reactor.monotonic())
    if any(pin.last_value != 0. or pin.last_print_time > now for pin in pins):
        raise ValueError('%s N20 is active or has queued output changes' % lane.name)
    if any(pin.shutdown_value != 0. for pin in pins):
        raise ValueError('%s N20 outputs must have shutdown_value zero' % lane.name)
    if printer.is_shutdown():
        raise ValueError('printer is shut down')
    start = max(espooler._get_print_time(),
                max(pin.last_print_time for pin in pins) + PIN_MIN_TIME)
    stop = start + duration
    try:
        # Do not call AFC assist()/kick-start. Its optional full-power start
        # would defeat the requested low speed, especially on short pulses.
        move(start, speed)
        # Honor AFC's optional MCU output watchdog. The AFC resend callback
        # sees the final queued zero, so refreshes must be queued here too.
        for pin, value in ((motor, speed), (espooler.afc_motor_enb, 1.)):
            if pin is None or not pin.resend_interval:
                continue
            refresh = start + pin.resend_interval
            # Leave AFC's minimum pin interval before the final zero. A
            # refresh closer to stop would make _set_pin postpone that stop.
            # AFC's watchdog refresh interval already reserves 0.4 seconds.
            while refresh < stop - PIN_MIN_TIME:
                pin._set_pin(refresh, value, is_resend=True)
                refresh += pin.resend_interval
        motor._set_pin(stop, 0.)
        espooler.set_enable_pin(stop, 0.)
    except Exception:
        # A partial queue cannot be safely recovered by a later host callback.
        # Klipper shutdown applies each output's configured shutdown value.
        printer.invoke_shutdown('PN532 N20 pulse scheduling failed')
        raise
    while True:
        if printer.is_shutdown():
            raise ValueError('printer shut down during N20 pulse')
        eventtime = reactor.monotonic()
        remaining = stop + SETTLE_TIME - espooler.mcu.estimated_print_time(eventtime)
        if remaining <= 0.:
            break
        reactor.pause(eventtime + min(.100, max(.001, remaining)))
    return start, stop
