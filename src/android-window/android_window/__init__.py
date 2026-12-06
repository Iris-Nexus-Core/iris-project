"""Android perception window (starter, not deployed).

A channel from a controller host (Drayden's PC today, possibly the box or
another host later) to an Android device over ADB. The phone runs nothing of
ours: hooks are commands the channel carries, and results come back.

Nothing in this package is wired into the live voice loop, and nothing here
has ever been run against a real device. See DESIGN.md and BUILD_PLAN.md.
"""
__version__ = "0.1.0"
