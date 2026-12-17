"""Демонстрационная переговорная с экраном и панелью управления."""

from extronlib import event
from extronlib.device import ProcessorDevice, UIDevice
from extronlib.ui import Button
from display_demo import EthernetClass
from room_modes import meeting


controller = ProcessorDevice('Room processor')
panel = UIDevice('Room panel')
screen = EthernetClass('192.0.2.10', 23, Protocol='TCP', Model='Demo Display 100')
start_button = Button(panel, 1)
off_button = Button(panel, 2)


@event(start_button, 'Pressed')
def start_meeting(button, state):
    meeting(screen)
    panel.ShowPage('Встреча')


@event(off_button, 'Pressed')
def power_off(button, state):
    screen.Set('Power', 'Off')


from extronlib.system import Timer


@Timer(0.5)
def poll_power(timer, count):
    screen.Update('Power')
