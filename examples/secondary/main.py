"""Демонстрационный учебный зал с управлением звуком."""

from extronlib import event
from extronlib.device import UIDevice
from extronlib.ui import Button
from extronlib.system import Timer
from training_display import EthernetClass
from training_modes import quiet_mode


panel = UIDevice('Training panel')
projector = EthernetClass('192.0.2.20', 23, Protocol='TCP', Model='Demo Display 200')
quiet_button = Button(panel, 8)
start_button = Button(panel, 9)


@event(quiet_button, 'Pressed')
def audio_off(button, state):
    quiet_mode(projector)
    panel.ShowPopup('Звук выключен')


@event(start_button, 'Pressed')
def start_meeting(button, state):
    """При старте запрашиваем уровень и состояние звука."""
    if state == 'Pressed':
        for command in ('Volume', 'AudioMute'):
            projector.Update(command)


@Timer(30)
def refresh_indicator(timer, count):
    """Отображаем последнее известное состояние питания на кнопке."""
    if projector.ReadStatus('Power') == 'On':
        start_button.SetState(1)
    else:
        start_button.SetState(0)


def show_mute(command, value, qualifier):
    """Обновляем окно панели при изменении статуса звука."""
    if value == 'On':
        panel.ShowPopup('Звук выключен')
    elif value == 'Off':
        panel.HidePopup('Звук выключен')


projector.SubscribeStatus('AudioMute', None, show_mute)
