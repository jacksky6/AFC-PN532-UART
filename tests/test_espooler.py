import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'klippy'))

from extras.afc_pn532_impl.espooler import pulse_forward, pulse_reverse, validate_duration


def setup_motor():
    clock = SimpleNamespace(now=10.)
    events = []
    reactor = SimpleNamespace(monotonic=lambda: clock.now)

    def pause(deadline):
        # The stop must already be queued before the first cooperative wait.
        assert any(item[0] in ('fwd', 'rwd') and item[2] == 0. for item in events)
        clock.now = deadline
    reactor.pause = MagicMock(side_effect=pause)

    def pin(name):
        motor = SimpleNamespace(last_value=0., last_print_time=0.,
                                shutdown_value=0., resend_interval=0., is_pwm=True)

        def set_pin(when, value, is_resend=False):
            when = max(when, motor.last_print_time + .1)
            motor.last_value, motor.last_print_time = value, when
            events.append((name, when, value))
        motor._set_pin = MagicMock(side_effect=set_pin)
        return motor

    espooler = SimpleNamespace(
        afc_motor_fwd=pin('fwd'), afc_motor_rwd=pin('rwd'),
        afc_motor_enb=pin('enb'), stats=SimpleNamespace(),
        mcu=SimpleNamespace(estimated_print_time=lambda time: time + 100.))
    espooler._get_print_time = lambda: clock.now + 100.1

    def set_enable(when, value):
        if espooler.afc_motor_enb is not None:
            espooler.afc_motor_enb._set_pin(when, value)
    espooler.set_enable_pin = MagicMock(side_effect=set_enable)

    def move_forwards(when, value):
        espooler.set_enable_pin(when, 1.)
        espooler.afc_motor_fwd._set_pin(when, value)
    espooler.move_forwards = MagicMock(side_effect=move_forwards)

    def move_reverse(when, value):
        espooler.set_enable_pin(when, 1.)
        espooler.afc_motor_rwd._set_pin(when, value)
    espooler.move_reverse = MagicMock(side_effect=move_reverse)
    printer = MagicMock()
    printer.is_shutdown.return_value = False
    lane = SimpleNamespace(name='lane1', espooler=espooler, weight=1000.,
                           move=MagicMock())
    return lane, reactor, printer, clock, events


def test_pulse_queues_exact_duration_before_wait_without_weight_gate():
    lane, reactor, printer, clock, events = setup_motor()
    start, stop = pulse_forward(lane, 2., reactor, printer)
    assert stop - start == 2.
    assert events == [('enb', start, 1.), ('fwd', start, .5),
                      ('fwd', stop, 0.), ('enb', stop, 0.)]
    assert clock.now + 100. >= stop + .2
    lane.move.assert_not_called()
    lane.espooler.afc_motor_rwd._set_pin.assert_not_called()


@pytest.mark.parametrize('speed', [.1, .3, .6, 1.])
def test_short_pwm_pulse_uses_requested_duty_without_full_power_kick(speed):
    lane, reactor, printer, clock, events = setup_motor()
    lane.espooler.assist = MagicMock()
    lane.espooler._kick_start = MagicMock()
    start, stop = pulse_forward(lane, .4, reactor, printer, speed=speed)
    assert stop - start == pytest.approx(.4)
    assert events == [('enb', start, 1.), ('fwd', start, speed),
                      ('fwd', stop, 0.), ('enb', stop, 0.)]
    lane.espooler.assist.assert_not_called()
    lane.espooler._kick_start.assert_not_called()


@pytest.mark.parametrize('speed', [0., -.1, 1.01, float('nan'), float('inf')])
def test_invalid_speed_never_starts_motor(speed):
    lane, reactor, printer, clock, events = setup_motor()
    with pytest.raises(ValueError, match='motor speed'):
        pulse_forward(lane, .4, reactor, printer, speed=speed)
    assert not events


def test_low_speed_requires_pwm_and_digital_output_remains_explicit():
    lane, reactor, printer, clock, events = setup_motor()
    lane.espooler.afc_motor_fwd.is_pwm = False
    with pytest.raises(ValueError, match='pwm: True'):
        pulse_forward(lane, .4, reactor, printer, speed=.3)
    assert not events
    start, stop = pulse_forward(lane, .4, reactor, printer, speed=1.)
    assert ('fwd', start, 1.) in events
    assert ('fwd', stop, 0.) in events


@pytest.mark.parametrize('duration', [-1., 0., .05, float('nan'), float('inf')])
def test_invalid_duration_never_starts_motor(duration):
    lane, reactor, printer, clock, events = setup_motor()
    with pytest.raises(ValueError):
        pulse_forward(lane, duration, reactor, printer)
    assert not events


def test_zero_only_valid_for_disabling_automatic_clearance():
    assert validate_duration(0., allow_zero=True) == 0.
    assert validate_duration(.1) == .1


@pytest.mark.parametrize('pin_name', ['fwd', 'rwd', 'enb'])
@pytest.mark.parametrize('state', ['active', 'queued', 'unsafe_shutdown'])
def test_busy_or_unsafe_outputs_are_rejected(pin_name, state):
    lane, reactor, printer, clock, events = setup_motor()
    pin = getattr(lane.espooler, 'afc_motor_' + pin_name)
    if state == 'active':
        pin.last_value = 1.
    elif state == 'queued':
        pin.last_print_time = 111.
    else:
        pin.shutdown_value = 1.
    with pytest.raises(ValueError):
        pulse_forward(lane, 2., reactor, printer)
    assert not events


def test_missing_forward_output_is_rejected():
    lane, reactor, printer, clock, events = setup_motor()
    lane.espooler.afc_motor_fwd = None
    with pytest.raises(ValueError, match='no forward N20'):
        pulse_forward(lane, 2., reactor, printer)
    assert not events


def test_optional_reverse_and_enable_outputs_can_be_absent():
    lane, reactor, printer, clock, events = setup_motor()
    lane.espooler.afc_motor_rwd = lane.espooler.afc_motor_enb = None
    start, stop = pulse_forward(lane, .1, reactor, printer)
    assert events == [('fwd', start, .5), ('fwd', stop, 0.)]


def test_matching_reverse_pulse_refreshes_only_reverse_and_enable():
    lane, reactor, printer, clock, events = setup_motor()
    lane.espooler.afc_motor_rwd.resend_interval = .25
    start, stop = pulse_reverse(lane, .6, reactor, printer, speed=.7)
    assert stop - start == pytest.approx(.6)
    assert events[:2] == [('enb', start, 1.), ('rwd', start, .7)]
    assert ('rwd', start + .25, .7) in events
    assert events[-2:] == [('rwd', stop, 0.), ('enb', stop, 0.)]
    assert clock.now + 100. >= stop + .2
    lane.espooler.afc_motor_fwd._set_pin.assert_not_called()
    lane.move.assert_not_called()


@pytest.mark.parametrize('problem', ['missing', 'no_pwm', 'no_method'])
def test_paired_clearance_checks_rewind_before_forward(problem):
    lane, reactor, printer, clock, events = setup_motor()
    if problem == 'missing':
        lane.espooler.afc_motor_rwd = None
    elif problem == 'no_pwm':
        lane.espooler.afc_motor_rwd.is_pwm = False
    else:
        del lane.espooler.move_reverse
    with pytest.raises(ValueError, match='reverse N20'):
        pulse_forward(lane, .6, reactor, printer, require_reverse=True)
    assert not events
    printer.invoke_shutdown.assert_not_called()


def test_rewind_rechecks_motor_after_forward_pulse():
    lane, reactor, printer, clock, events = setup_motor()
    pulse_forward(lane, .6, reactor, printer, require_reverse=True)
    lane.espooler.afc_motor_fwd.last_value = 1.
    with pytest.raises(ValueError, match='active'):
        pulse_reverse(lane, .6, reactor, printer)
    lane.espooler.move_reverse.assert_not_called()


def test_output_watchdog_refreshes_are_scheduled_before_stop():
    lane, reactor, printer, clock, events = setup_motor()
    lane.espooler.afc_motor_fwd.resend_interval = .6
    lane.espooler.afc_motor_enb.resend_interval = .7
    start, stop = pulse_forward(lane, 2., reactor, printer)
    for name, interval in [('fwd', .6), ('enb', .7)]:
        output = [item for item in events if item[0] == name]
        assert output[-1] == (name, stop, 0.)
        assert all(item[2] == (.5 if name == 'fwd' else 1.)
                   for item in output[:-1])
        assert all(b[1] - a[1] <= interval + 1e-9
                   for a, b in zip(output, output[1:]))


@pytest.mark.parametrize('interval', [.1, .65, .99])
def test_watchdog_refresh_cannot_postpone_the_requested_stop(interval):
    lane, reactor, printer, clock, events = setup_motor()
    lane.espooler.afc_motor_fwd.resend_interval = interval
    lane.espooler.afc_motor_enb.resend_interval = interval
    start, stop = pulse_forward(lane, 2., reactor, printer)
    for name in ('fwd', 'enb'):
        output = [item for item in events if item[0] == name]
        assert output[-1] == (name, stop, 0.)
        assert all(b[1] - a[1] >= .1 - 1e-9
                   for a, b in zip(output, output[1:]))
        assert all(b[1] - a[1] <= interval + .1 + 1e-9
                   for a, b in zip(output, output[1:]))


def test_partial_scheduling_failure_requests_shutdown():
    lane, reactor, printer, clock, events = setup_motor()
    lane.espooler.afc_motor_fwd._set_pin.side_effect = RuntimeError('MCU error')
    with pytest.raises(RuntimeError, match='MCU error'):
        pulse_forward(lane, 2., reactor, printer)
    printer.invoke_shutdown.assert_called_once()
    reactor.pause.assert_not_called()


@pytest.mark.parametrize('during_wait', [False, True])
def test_shutdown_cancels_pulse(during_wait):
    lane, reactor, printer, clock, events = setup_motor()
    printer.is_shutdown.side_effect = (
        [False, True] if during_wait else [True])
    with pytest.raises(ValueError, match='shut down'):
        pulse_forward(lane, 2., reactor, printer)
    if during_wait:
        assert events[-1][2] == 0.
    else:
        assert not events
