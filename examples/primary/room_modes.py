"""Действия для перевода экрана в режим встречи."""


def meeting(display):
    display.Set('Power', 'On')
    display.Set('Input', 'HDMI 1')
