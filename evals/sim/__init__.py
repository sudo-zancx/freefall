"""Offscreen simulated desktop for scoring the real brain loop without a real screen.

Nothing here captures the screen, posts input events or runs osascript: the
apps are Python objects drawn with PIL, and the agent's commands change them.
"""
