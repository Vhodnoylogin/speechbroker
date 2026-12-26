"""Speech Broker test contract. Production speech uses the separate AudioLab client."""
PLUGIN = {'id': 'speech', 'modules': ['speech_domain']}

from . import speech_domain

SELECTORS = {'observation': (speech_domain,)}
GETTERS = speech_domain.GETTERS
startup_notice = speech_domain.startup_notice
