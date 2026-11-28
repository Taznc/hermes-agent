"""Native Mattermost prompts: Ask cards and exec-approval buttons (fork-owned, T1).

``callbacks``  one process-wide verified HTTP listener for button and dialog callbacks.
``session``    per-turn route (``bind``/``route_for``) and the ``Card`` helper presenters use.
``approval``   the adapter's exec-approval hook (``mattermost-native-approval`` anchor).

The Ask renderer itself is the fork-ask plugin's ``mattermost_native.py``.
"""
