"""Unit tests for AudioService and BaseCompositorAdapter."""

from __future__ import annotations

import unittest
from unittest.mock import patch

from poly_shell.adapters.compositor_base import BaseCompositorAdapter
from poly_shell.services.audio_service import AudioService


class _IncompleteCompositor(BaseCompositorAdapter):
    pass


class _StubCompositor(BaseCompositorAdapter):
    @classmethod
    def is_available(cls) -> bool:
        return bool(super().is_available())

    @classmethod
    def get_monitors(cls):
        return super().get_monitors()

    @classmethod
    def get_workspaces(cls):
        return super().get_workspaces()

    @classmethod
    def get_clients(cls):
        return super().get_clients()

    @classmethod
    def dispatch(cls, command: str) -> bool:
        return bool(super().dispatch(command))


class AudioAndCompositorBaseTests(unittest.TestCase):
    def test_compositor_base_is_abstract_and_raises_not_implemented(self):
        with self.assertRaises(TypeError):
            _IncompleteCompositor()

        for fn in (
            _StubCompositor.is_available,
            _StubCompositor.get_monitors,
            _StubCompositor.get_workspaces,
            _StubCompositor.get_clients,
            lambda: _StubCompositor.dispatch("workspace 1"),
        ):
            with self.assertRaises(NotImplementedError):
                fn()

    def test_audio_service_available_and_unavailable_states(self):
        service = AudioService()
        with (
            patch.object(service._adapter, "is_available", return_value=True),
            patch.object(service._adapter, "get_volume", return_value=0.65),
            patch.object(service._adapter, "is_muted", return_value=False),
        ):
            self.assertTrue(service.health_check())
            state = service.get_state()
            self.assertTrue(state.available)
            self.assertEqual(state.volume, 0.65)
            self.assertFalse(state.muted)
            self.assertIsNotNone(state.output_device)
            self.assertEqual(state.output_device.id, "@DEFAULT_AUDIO_SINK@")

        with patch.object(service._adapter, "is_available", return_value=False):
            state_off = service.get_state()
            self.assertFalse(state_off.available)
            self.assertEqual(state_off.volume, 0.0)
            self.assertIsNone(state_off.output_device)

    def test_audio_service_delegates_controls_and_profiles(self):
        service = AudioService()
        with (
            patch.object(service._adapter, "set_volume", return_value=True) as set_vol,
            patch.object(service._adapter, "toggle_mute", return_value=True) as mute,
            patch.object(service._adapter, "player_control", return_value=True) as player,
            patch.object(service._adapter, "list_card_profiles", return_value=[{"name": "card0"}]) as cards,
            patch.object(service._adapter, "set_card_profile", return_value=True) as set_prof,
        ):
            self.assertTrue(service.set_volume(75))
            self.assertTrue(service.toggle_mute())
            self.assertTrue(service.player_control("play-pause"))
            self.assertEqual(service.list_card_profiles(), [{"name": "card0"}])
            self.assertTrue(service.set_card_profile("card0", "a2dp-sink"))
            set_vol.assert_called_once_with(75)
            mute.assert_called_once_with()
            player.assert_called_once_with("play-pause")
            cards.assert_called_once_with()
            set_prof.assert_called_once_with("card0", "a2dp-sink")


if __name__ == "__main__":
    unittest.main()
