"""Демонстрационный учебный зал с управлением звуком."""

from extronlib import event
from extronlib.device import UIDevice
from extronlib.ui import Button
from training_display import EthernetClass
from training_modes import quiet_mode


panel = UIDevice('Training panel')
projector = EthernetClass('192.0.2.20', 23, Protocol='TCP', Model='Demo Display 200')
quiet_button = Button(panel, 8)


@event(quiet_button, 'Pressed')
def audio_off(button, state):
    quiet_mode(projector)
    panel.ShowPopup('Звук выключен')
