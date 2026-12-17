"""Действия для учебного зала."""

QUIET_VOLUME = 12


def quiet_mode(display):
    display.Set('Volume', QUIET_VOLUME)
    display.Set('AudioMute', 'On')
