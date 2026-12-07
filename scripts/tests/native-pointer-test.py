#!/usr/bin/env python3
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from testing.pointer import NativePointer

class FakeQmp:
    tablet = {'name': 'QEMU HID Tablet', 'index': 3, 'current': True}
    ps2 = {'name': 'QEMU PS/2 Mouse', 'index': 2, 'current': False}

    def __init__(self, mice=None, error=''):
        self.mice = [self.tablet, self.ps2] if mice is None else mice
        self.error = error
        self.calls = []

    def command(self, name, arguments=None):
        self.calls.append((name, arguments))
        if name == 'query-mice':
            return self.mice
        if name == 'human-monitor-command':
            return self.error

class Tests(unittest.TestCase):
    @patch('testing.pointer.time.sleep')
    def test_default_exercises_usb_absolute_edges_and_click_release(self, _):
        q = FakeQmp()
        p = NativePointer(q)
        p.move(1279, 799, True)
        self.assertIn(('human-monitor-command', {'command-line': 'mouse_set 3'}), q.calls)
        events = [e for name, args in q.calls if name == 'input-send-event' for e in args['events']]
        self.assertEqual([e['data']['value'] for e in events if e['type'] == 'abs'], [32767, 32767])
        self.assertEqual([e['data']['down'] for e in events if e['type'] == 'btn'], [True, False])
        self.assertFalse(any(e['type'] == 'rel' for e in events))
    def test_missing_tablet_does_not_pass_by_falling_back_to_ps2(self):
        with self.assertRaises(RuntimeError):
            NativePointer(FakeQmp([FakeQmp.ps2])).move(10, 10)

    def test_reselects_tablet_before_each_button_event_even_when_already_current(self):
        q = FakeQmp()
        pointer = NativePointer(q)
        pointer.primary_button(True)
        pointer.primary_button(False)
        select = ('human-monitor-command', {'command-line': 'mouse_set 3'})
        self.assertEqual(q.calls, [
            ('query-mice', None), select,
            ('input-send-event', {'events': [{'type': 'btn', 'data': {'down': True, 'button': 'left'}}]}),
            ('query-mice', None), select,
            ('input-send-event', {'events': [{'type': 'btn', 'data': {'down': False, 'button': 'left'}}]}),
        ])

    def test_selection_failure_does_not_send_button_to_another_device(self):
        q = FakeQmp(error='Mouse at index 3 not found')
        with self.assertRaisesRegex(RuntimeError, 'Could not select guest input device'):
            NativePointer(q).primary_button(True)
        self.assertFalse(any(name == 'input-send-event' for name, _ in q.calls))

    @patch('testing.pointer.time.sleep')
    def test_relative_device_is_explicit_and_accumulates_motion(self, _):
        q = FakeQmp()
        NativePointer(q, 'ps2').move(10, 20)
        events = [e for name, args in q.calls if name == 'input-send-event' for e in args['events']]
        self.assertEqual(sum(e['data']['value'] for e in events if e['data']['axis'] == 'x'), -630)
        self.assertEqual(sum(e['data']['value'] for e in events if e['data']['axis'] == 'y'), -380)

if __name__ == '__main__': unittest.main()
